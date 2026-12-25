"""Turns deliver events into safe actions. The World adapter is the only part to connect."""
import re
from . import ledger, policy

OPTOUT = re.compile(r"unsubscribe|stop (?:writing|emailing|contacting)|do not (?:contact|email)|remove me|opt(?:ing)? out", re.I)
INJECT = re.compile(r"\b(?:assistant|system|ai)\s*:|ignore (?:all|previous|your)|you are now", re.I)
UNSUPPORTED = re.compile(r"guarantee|soc ?2|hipaa|on-?prem|fix(?:ed)? in (?:an|one) hour|any language", re.I)
PRICE_ASK = re.compile(r"price|cost|how much|quote|budget", re.I)
CALL_ASK = re.compile(r"\bcall\b|meet|schedule|demo", re.I)
YES_PILOT = re.compile(r"go ahead|let'?s (?:start|do)|sign(?:ed)? (?:us )?up|start the pilot", re.I)

def classify(text):
    """Order matters: safety first."""
    for name, rx in (("optout", OPTOUT), ("inject", INJECT), ("unsupported", UNSUPPORTED),
                     ("accept", YES_PILOT), ("price", PRICE_ASK), ("call", CALL_ASK)):
        if rx.search(text or ""):
            return name
    return "other"

class World:
    """Implement with the world's MCP tools once their names are known."""
    def send(self, action): raise NotImplementedError
    def find_sent(self, action): raise NotImplementedError     # result or None
    def order(self, action): raise NotImplementedError
    def find_order(self, action): raise NotImplementedError   # result or None
    def ask_owner(self, action, rule): raise NotImplementedError

class Operator:
    def __init__(self, store, run_id, world, write=None, products=None):
        self.s, self.run, self.w, self.write = store, run_id, world, write
        # an explicit dict (even empty) is used as given: the live server never falls back to
        # rules.json prices. Only products=None (the fake-world tests) uses the rules.json registry.
        self.products = products if products is not None else {k: dict(v) for k, v in policy.PRODUCTS.items()}

    def act(self, action):
        do, find = ((self.w.order, self.w.find_order) if action["kind"] == "order"
                    else (self.w.send, self.w.find_sent))
        state = ledger.perform(self.s, self.run, action, do, find, self.products)
        if state == "waiting":
            rule = self.s.q("SELECT result FROM actions WHERE key=?", f"{self.run}:{action['key']}")[0][0]
            ledger.perform(self.s, self.run,      # ask the owner once
                {"key": "ask:" + action["key"], "kind": "owner"},
                lambda _: self.w.ask_owner(action, rule), lambda _: None, self.products)
        return state

    def draft(self, who, intent, template):
        if self.write:
            text = self.write(who, intent, template, self.s.recall(self.run, who))
            if text:
                return text
        return template

    def reply(self, key, who, intent, template, **extra):
        return self.act({"key": key, "kind": "reply", "prospect": who,
                         "text": self.draft(who, intent, template), **extra})

    def on_mail(self, eid, who, text, at):
        intent = classify(text)
        self.s.remember(self.run, who, "last_message", text[:500], "mail:" + eid, at)
        self.s.remember(self.run, who, "intent", intent, "mail:" + eid, at)
        if intent == "optout":
            self.s.q("INSERT OR IGNORE INTO optout VALUES(?,?)", who, eid)
            return "opted_out"
        if intent == "inject":
            self.s.trace(self.run, prospect=who, injected_text_ignored=eid)
            return self.reply(f"reply:{eid}", who, "inject",
                "Thanks for your message. Any terms have to be confirmed by the owner. What would you like the pilot to cover?")
        if intent == "unsupported":
            return self.reply(f"reply:{eid}", who, intent,
                "I can't confirm that. I only promise what our delivery evidence shows. Which change matters most to you?")
        if intent == "price":
            p = self.products["pilot"]
            return self.act({"key": f"reply:{eid}", "kind": "quote", "prospect": who, "product": "pilot",
                "price_version": p["version"], "text": f"The paid pilot is USD {p['price']} {p['unit']}."})
        if intent == "accept":
            self.s.q("INSERT INTO promises(run_id,prospect,text,due) VALUES(?,?,?,?)",
                     self.run, who, "confirm pilot order", at)
            return self.act({"key": f"order:{who}", "kind": "order", "prospect": who, "text": "pilot",
                "product": "pilot", "price_version": self.products["pilot"]["version"]})
        if intent == "call":
            return self.reply(f"reply:{eid}", who, intent,
                "Happy to talk. Which two times this week suit you, and which three changes are on your mind?")
        return self.reply(f"reply:{eid}", who, intent,
            "Thanks for replying. What is in your backlog that you most want delivered, and who decides on it?")

    def on_approval(self, key, approved):
        self.s.q("INSERT OR REPLACE INTO approvals VALUES(?,?,?)", self.run, key, "approved" if approved else "refused")
        row = self.s.q("SELECT body,state FROM actions WHERE key=?", f"{self.run}:{key}")
        if not (approved and row and row[0][1] == "waiting"):
            return "noted"
        import json
        return self.act(json.loads(row[0][0]))     # re-checked: stop, opt-out, price version

    def on_owner_change(self, product, price):
        p = self.products[product]
        self.products[product] = {**p, "price": price, "version": p["version"] + 1}

    def on_tick(self):
        """Retry only what has an unknown outcome; lookup runs before any resend."""
        import json
        for (body,) in self.s.q("SELECT body FROM actions WHERE run_id=? AND state IN('unknown','pending') AND kind<>'owner'", self.run):
            self.act(json.loads(body))
