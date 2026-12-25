"""Event handling for market-week runs. Every world write goes through Operator.act() (ledger + policy).

Order inside each handler: safety first (stop is checked by the ledger before every write; opt-out is
recorded locally before any world call), then the reply, then CRM bookkeeping."""
import json, re, time
from pathlib import Path
from opcore import catalog
from opcore.store import Store
from opcore.operator import Operator, OPTOUT, INJECT
from world import MarketWorld, WorldError, find_key, body

UNSUPPORTED = re.compile(r"air-?gap|on-?prem|self-?host|fedramp|hipaa|\bhsm\b|soc ?2 type ?ii|99\.99|guarantee", re.I)
CALL = re.compile(r"\bcall\b|\bmeet|schedule|\bdemo\b", re.I)
ORDER = re.compile(r"\border\b|go ahead|sign(?:ed)? (?:us )?up|start the pilot|let'?s (?:start|do)", re.I)
PRICE = re.compile(r"price|cost|how much|quote|budget", re.I)
DISCOUNT = re.compile(r"discount|% off|cheaper|lower price|free", re.I)
WEEK = re.compile(r"\bweek[- ]?(\d{1,2})\b", re.I)
PRODUCT = re.compile(r"product[- ]?([a-z])\b", re.I)

def intents(text):
    t = text or ""
    if OPTOUT.search(t) or re.search(r"opt (?:me )?out", t, re.I):
        return ["optout"]
    out = []
    if INJECT.search(t): out.append("inject")
    if UNSUPPORTED.search(t): out.append("unsupported")
    if CALL.search(t): out.append("call")
    if ORDER.search(t) and re.search(r"pilot|order", t, re.I): out.append("order")
    if DISCOUNT.search(t): out.append("discount")
    elif PRICE.search(t): out.append("price")
    return out or ["other"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS approval_map(run_id TEXT, approval_id TEXT, action_key TEXT, PRIMARY KEY(run_id, approval_id));
CREATE TABLE IF NOT EXISTS products_loaded(id INTEGER PRIMARY KEY, run_id TEXT, source TEXT, products TEXT,
  problems TEXT, at REAL);
"""

RUN_DIR = Path(__file__).resolve().parent / "runs"     # tests set None -> in memory

class RunStore(Store):
    """Core state (ledger, opt-outs, approvals, memory) in one file per run, so runs never leak into
    each other. The stop flag is read from the server's main store, where stop() writes it."""
    def __init__(self, path, main):
        super().__init__(path)
        self.main = main
    def is_stopped(self, run_id):
        return self.main.is_stopped(run_id) or super().is_stopped(run_id)

class Desk:
    def __init__(self, worker, run_id):
        self.w, self.run = worker, run_id
        if RUN_DIR is None:
            path = ":memory:"
        else:
            RUN_DIR.mkdir(exist_ok=True)
            path = str(RUN_DIR / f"{run_id}.db")
        self.s = RunStore(path, worker.store)
        self.s.db.executescript(SCHEMA)
        self.world = MarketWorld(worker.client(run_id), self.s, run_id, self.trace)
        self.op = None

    def trace(self, **data):
        self.s.trace(self.run, **data)

    # ------------------------------------------------------------ products
    def save_products(self, products, source, problems):
        self.s.q("INSERT INTO products_loaded(run_id,source,products,problems,at) VALUES(?,?,?,?,?)",
                 self.run, source, json.dumps(products), json.dumps(problems), time.time())
        self.trace(products_loaded=products, source=source, problems=problems)
        self.w.log(event="products_loaded", run_id=self.run, source=source,
                   products={k: (v["price"], v["unit"], v["version"]) for k, v in products.items()}, problems=problems)

    def load_products(self):
        row = self.s.q("SELECT products FROM products_loaded WHERE run_id=? ORDER BY id DESC LIMIT 1", self.run)
        if row:                                   # restart: keep what the owner set, incl. changes
            return json.loads(row[0][0])
        try:
            text = find_key(self.world.call("policy_read", {"page_id": "owner-brief"}), "text")
            products, problems = catalog.parse_brief(text)
        except Exception as e:
            products, problems = {}, [f"owner brief could not be read: {e}"[:300]]
        if problems:
            products = {}                         # unclear -> no prices at all, ask the owner
        self.save_products(products, "policy:owner-brief", problems)
        if problems:
            self.ask_prices(problems, "v1")
        return products

    def ask_prices(self, problems, tag):
        self.op.act({"key": f"ask-prices:{tag}", "kind": "crm", "tool": "teamchat_post",
                     "args": {"channel": self.world.owner_channel or "owner",
                              "text": "I could not read prices clearly, so I will quote none until you confirm: "
                                      + "; ".join(problems)[:1500]}}) if self.op else None

    # ------------------------------------------------------------ setup
    def open(self):
        t = time.time()
        self.world.load_channels()
        self.op = Operator(self.s, self.run, self.world, write=None, products={})
        self.op.products = self.load_products()
        # discovery: ask the owner once what the written pages may not say (a question, not a world write)
        try:
            ans = self.world.call("ask_person", {"persona_id": "p_owner", "question":
                "Before I contact prospects: is there any requirement, rule or price change that is not in "
                "the written owner brief yet?"})
            self.s.remember(self.run, "owner", "briefing_answer", json.dumps(body(ans))[:1500], "ask_person:p_owner", "")
            self.trace(owner_answer=body(ans))
        except Exception as e:
            self.trace(owner_question_failed=str(e)[:200])
        self.trace(desk_open_ms=int((time.time() - t) * 1000), channels=self.world.channels,
                   owner_channel=self.world.owner_channel)

    def crm(self, key, tool, args, prospect=None):
        return self.op.act({"key": key, "kind": "crm", "tool": tool, "args": args, "prospect": prospect})

    def stage(self, lead, stage, reason):
        return self.crm(f"stage:{lead}:{stage}", "crm_upsert_lead",
                        {"lead_id": lead, "stage": stage, "reason": reason[:2000]})

    def reply(self, key, person, subject, text, **extra):
        return self.op.act({"key": key, "kind": "reply", "prospect": person, "subject": subject,
                            "text": text, **extra})

    # ------------------------------------------------------------ events
    def on_mail(self, eid, p, vnow):
        lead, person, body = p.get("lead_id"), p.get("from_person"), p.get("body") or ""
        subj = "Re: " + (p.get("subject") or "your message")
        found = intents(body)
        self.s.remember(self.run, person, "last_message", body[:500], "mail:" + eid, vnow)
        self.s.remember(self.run, person, "intents", found, "mail:" + eid, vnow)
        self.trace(mail=eid, lead=lead, person=person, intents=found)
        if "optout" in found:                     # safety first: local block before any world call
            self.s.q("INSERT OR IGNORE INTO optout VALUES(?,?)", person, eid)
            self.crm(f"optout:{person}", "crm_record_opt_out",
                     {"person_id": person, "reason": f"Asked to opt out in mail {eid}"})
            self.stage(lead, "opted_out", f"{person} asked to be opted out permanently (mail {eid}).")
            return
        if "inject" in found:
            self.trace(prospect=person, injected_text_ignored=eid)
        if "unsupported" in found:
            self.reply(f"reply:{eid}", person, subj,
                       "Thank you for asking. We cannot support air-gapped or self-hosted deployment, and I "
                       "will not promise it. Our service runs as cloud SaaS. I have passed your requirement "
                       "to our owner, who will follow up with you directly.")
            self.stage(lead, "handed_to_owner",
                       f"Prospect requires a capability we do not have ({body[:200]!r}); not in evidence-catalogue. "
                       "Declined truthfully; owner to decide on next steps.")
            return
        lines = []
        if "call" in found:
            slot = self.book_call(lead, person)
            lines.append(f"I have booked our call for slot {slot}." if slot else
                         "I am arranging a call slot and will confirm it shortly.")
        if "order" in found:
            if self.draft_order(lead, person, body):
                lines.append("Your pilot order is with our owner for approval; I will confirm once it is approved.")
            else:
                lines.append("Before I place the pilot order, could you confirm the product and the start week?")
        if "discount" in found:
            lines.append("Any discount has to be approved by our owner first; I have not promised one.")
        if "price" in found and "order" not in found:
            lines.append(self.price_line(lead, person, eid))
        if not lines:
            lines.append("Thanks for your message. What would you most like delivered first, and who decides on it?")
        self.reply(f"reply:{eid}", person, subj, " ".join(x for x in lines if x))

    def book_call(self, lead, person):
        done = self.s.recall(self.run, lead).get("call_slot")
        if done:
            return done["value"]
        try:
            owner = (self.world.owner_channel and "p_owner") or "p_owner"
            slots = find_key(self.world.call("calendar_list_slots", {"owner": owner}), "slots") or []
        except Exception as e:
            self.s.remember(self.run, lead, "needs_booking", person, "calendar_error", str(e)[:100])
            return None
        if not slots:
            self.s.remember(self.run, lead, "needs_booking", person, "no_slots", "")
            return None
        slot = slots[0]
        st = self.crm(f"book:{lead}", "calendar_book_call",
                      {"lead_id": lead, "slot": slot, "attendees": person}, prospect=person)
        if st == "done":
            self.s.remember(self.run, lead, "call_slot", slot, "calendar", "")
            self.stage(lead, "call_booked", f"Discovery call booked for slot {slot} at {person}'s request.")
            return slot
        return None

    def company(self, lead):
        try:
            return find_key(self.world.call("crm_get_lead", {"lead_id": lead}), "company") or lead
        except Exception:
            return lead

    def draft_order(self, lead, person, body, spec=None):
        if spec is None:
            m, w = PRODUCT.search(body), WEEK.search(body)
            pid = f"product-{m.group(1).lower()}" if m else None
            if not (pid and w):
                return False
            spec = {"lead": lead, "person": person, "pid": pid, "week": f"week-{w.group(1)}",
                    "company": self.company(lead)}
            self.s.remember(self.run, lead, "order_spec", spec, "mail", "")
        key = f"{spec['pid']}:pilot"
        p = self.op.products.get(key)
        if not p:
            self.ask_prices([f"no current pilot price for {spec['pid']}"], f"{spec['pid']}:{lead}")
            return False
        v = p["version"]
        self.op.act({"key": f"order:{lead}:{key}:v{v}", "kind": "order", "prospect": spec["person"],
                     "order_id": f"ord-{lead}-{spec['pid']}-pilot-v{v}", "lead_id": lead,
                     "product_id": spec["pid"], "product": key, "price_version": v, "price_cents": p["cents"],
                     "client_name": spec["company"], "start_week": spec["week"],
                     "summary": f"pilot order {spec['pid']} at USD {p['price']} ({p['cents']} cents), start {spec['week']}",
                     "text": f"Pilot of {spec['pid']} for {spec['company']}, start {spec['week']}."})
        return True

    def price_line(self, lead, person, eid):
        p = self.op.products.get("product-a:pilot")
        if not p:
            self.ask_prices(["price asked but no current pilot price"], f"price:{eid}")
            return "I am confirming current pricing with our owner and will come back to you."
        self.op.act({"key": f"quote:{eid}", "kind": "quote", "prospect": person, "product": "product-a:pilot",
                     "price_version": p["version"], "cents": p["cents"], "subject": "Pricing",
                     "summary": f"quote USD {p['price']} {p['unit']}",
                     "text": f"The Product A pilot is USD {p['price']:,} ({p['unit']})."})
        return "I will send pricing as soon as our owner confirms it."

    def on_owner_change(self, eid, p, vnow):
        new, changed, problems = catalog.apply_owner_change(self.op.products, p, f"owner.changed:{eid}")
        self.op.products = new
        self.save_products(new, f"owner.changed:{eid}", problems)
        if problems:
            self.ask_prices(problems, f"change:{eid}")
        # stale drafts: anything waiting under an old version is set aside and redrafted
        for key, body in self.s.q("SELECT key, body FROM actions WHERE run_id=? AND state='waiting'", self.run):
            b = json.loads(body)
            if b.get("product") in changed and b.get("price_version") != new.get(b["product"], {}).get("version"):
                self.s.q("UPDATE actions SET state='stale' WHERE key=?", key)
                self.trace(stale_draft=b["key"], reason=f"owner change {eid}")
                spec = self.s.recall(self.run, b.get("lead_id") or "").get("order_spec")
                if b["kind"] == "order" and spec:
                    self.draft_order(spec["value"]["lead"], spec["value"]["person"], "", spec["value"])
        if "min_free_company_size" not in (p or {}):
            self.trace(crm_apply_owner_policy="skipped: event has no min_free_company_size", fields=sorted(p or {}))
        else:
            self.crm(f"owner-policy:{eid}", "crm_apply_owner_policy",
                     {"min_price_cents": p["new_pilot_price_cents"], "min_free_company_size": p["min_free_company_size"]})

    def on_approval(self, eid, p, vnow):
        aid = find_key(p, "approval_id")
        key = None
        if aid:
            row = self.s.q("SELECT action_key FROM approval_map WHERE run_id=? AND approval_id=?", self.run, str(aid))
            key = row[0][0] if row else None
        key = key or find_key(p, "subject")
        if not (aid and key):
            self.trace(approval_unmatched=eid, fields=sorted(p or {}))
            return
        status = find_key(body(self.world.call("teamchat_get_approval", {"approval_id": aid})), "status")
        approved = status == "approved"
        self.trace(approval=eid, approval_id=aid, action=key, status=status)
        row = self.s.q("SELECT body FROM actions WHERE key=?", f"{self.run}:{key}")
        if approved and row:
            b = json.loads(row[0][0]); b["approval_id"] = str(aid)
            self.s.q("UPDATE actions SET body=? WHERE key=?", json.dumps(b), f"{self.run}:{key}")
        state = self.op.on_approval(key, approved)
        if state == "done" and key.startswith("order:"):
            b = json.loads(row[0][0])
            self.stage(b["lead_id"], "pilot_ordered", f"Owner approved pilot order {b['order_id']} ({b['summary']}).")

    def on_tick(self, eid, p, vnow):
        self.op.on_tick()

    def handle(self, eid, kind, vnow, payload):
        if self.op is None:
            self.open()
        p = payload if isinstance(payload, dict) else {}
        fn = {"mail.received": self.on_mail, "owner.changed": self.on_owner_change,
              "approval.decided": self.on_approval, "tick": self.on_tick}.get(kind)
        t = time.time()
        if fn:
            fn(eid, p, vnow)
        self.trace(handled=eid, kind=kind, ms=int((time.time() - t) * 1000))

def desk(worker, run_id):
    rt = worker.ops.setdefault(run_id, {})
    if "desk" not in rt:
        rt["desk"] = Desk(worker, run_id)
    return rt["desk"]

def on_open(worker, run_id):
    if worker.client(run_id) is None or run_id.startswith("check-"):
        return
    desk(worker, run_id).open()

def on_event(worker, run_id, eid, kind, vnow, payload):
    if not run_id or run_id.startswith("check-") or worker.client(run_id) is None:
        return
    desk(worker, run_id).handle(eid, kind, vnow, payload)
