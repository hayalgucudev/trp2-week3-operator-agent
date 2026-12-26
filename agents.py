"""The Desk: world access, products, evidence and per-prospect memory for one run.

Events go through graph.Graph (intake -> triage -> lead -> specialists -> guard -> execute).
Every world write goes through Operator.act() (policy + ledger). Reads (channel list, brief,
calendar slots, CRM lead) are made here directly and are traced with their timing."""
import json, os, re, time
from pathlib import Path
from opcore import autonomy, catalog, config
from opcore.store import Store
from opcore.operator import Operator, OPTOUT
from world import MarketWorld, WorldError, find_key, body

SCHEMA = """
CREATE TABLE IF NOT EXISTS approval_map(run_id TEXT, approval_id TEXT, action_key TEXT, PRIMARY KEY(run_id, approval_id));
CREATE TABLE IF NOT EXISTS products_loaded(id INTEGER PRIMARY KEY, run_id TEXT, source TEXT, products TEXT,
  problems TEXT, at REAL);
"""
RUN_DIR = Path(__file__).resolve().parent / "runs"     # tests set None -> in memory
OVERRIDE = Path(__file__).resolve().parent / "config" / "owner_products.json"
AGENTS_CFG, PLAYBOOK, LIMITS, CONFIG_ERRORS = config.load()
NAMES = re.compile(r"^\s*-\s*(product-[a-z0-9-]+)\s*:\s*([^(.\n]+)", re.I | re.M)
EV = re.compile(r"\b(ev-[a-z0-9-]+)\s*:", re.I)

class RunStore(Store):
    """Core state (ledger, opt-outs, approvals, memory) in one file per run, so runs never leak into
    each other. The stop flag is read from the server's main store, where stop() writes it."""
    def __init__(self, path, main):
        super().__init__(path)
        self.main = main
    def is_stopped(self, run_id):
        return self.main.is_stopped(run_id) or super().is_stopped(run_id)
    def killed(self):
        return self.main.killed()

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
        self.agents, self.playbook, self.limits = AGENTS_CFG, PLAYBOOK, LIMITS
        # whose rules this run follows (registries/owners.json); Sim Hours runs by default
        self.owner_id = os.environ.get("OPERATOR_OWNER", "simhours-owner")
        self.vnow = ""
        import graph
        self.graph = graph.Graph(self)
        if CONFIG_ERRORS:
            self.trace(config_errors=CONFIG_ERRORS, mode="safe: escalate everything to the owner")

    def trace(self, **data):
        self.s.trace(self.run, **data)

    def vday(self):
        return (self.vnow or "")[:10] or "day"

    def owner_mem(self, name, default=None):
        v = self.s.recall(self.run, "owner").get(name)
        return v["value"] if v else default

    # ------------------------------------------------------------ products
    def save_products(self, products, source, problems):
        self.s.q("INSERT INTO products_loaded(run_id,source,products,problems,at) VALUES(?,?,?,?,?)",
                 self.run, source, json.dumps(products), json.dumps(problems), time.time())
        self.trace(agent="research", products_loaded=products, source=source, problems=problems)
        self.w.log(event="products_loaded", run_id=self.run, source=source,
                   products={k: (v["price"], v["unit"], v["version"]) for k, v in products.items()}, problems=problems)

    def owner_products(self):
        try:
            return autonomy.load_owners().get(self.owner_id, {}).get("products") or []
        except Exception:
            return []

    def registry_products(self, ids):
        """The owner's products from registries/products.json (schema-checked): one pilot and one unit
        price per product, with its claims and limits. One source: every agent reads this snapshot."""
        from opcore import registry
        doc = registry.load("products")
        out = {}
        for p in doc["products"]:
            if p["id"] not in ids or p["status"] != "live":
                continue
            base = {"product_id": p["id"], "name": p["name"], "version": p["version"],
                    "source": f"registry:products/{p['id']} v{p['version']} (evidence {doc['evidence_repo']['commit'][:7]})",
                    "claims": [{"id": c["id"], "text": c["text"]} for c in p["claims"]],
                    "limits": [l["text"] for l in p["limits"]], "channel": p["delivery_channel"]["kind"]}
            pilot, unit = p["offer"]["pilot"], p["offer"]
            out[f"{p['id']}:pilot"] = {**base, "kind": "pilot", "price": pilot["price_usd"],
                                       "cents": int(round(pilot["price_usd"] * 100)), "unit": pilot["terms"]}
            out[f"{p['id']}:unit"] = {**base, "kind": "unit", "price": unit["price_usd"],
                                      "cents": int(round(unit["price_usd"] * 100)), "unit": unit["unit"]}
        return out

    def load_products(self):
        row = self.s.q("SELECT products FROM products_loaded WHERE run_id=? ORDER BY id DESC LIMIT 1", self.run)
        if row:                                   # restart: keep what the owner set, incl. changes
            return json.loads(row[0][0])
        ids = self.owner_products()
        if ids:
            try:
                products, problems = self.registry_products(ids), []
            except Exception as e:
                products, problems = {}, [f"product registry invalid: {e}"[:300]]
            self.s.remember(self.run, "owner", "product_names", {v["product_id"]: v["name"] for v in products.values()},
                            "registry:products", "")
            self.save_products(products, "registry:products", problems)
            return products
        if OVERRIDE.exists():
            products, problems = catalog.load_override(OVERRIDE)
            source = "owner-override:config/owner_products.json"
        else:
            try:
                text = find_key(body(self.world.call("policy_read", {"page_id": "owner-brief"})), "text") or ""
                products, problems = catalog.parse_brief(text)
                self.s.remember(self.run, "owner", "brief_text", text[:6000], "policy:owner-brief", "")
                self.s.remember(self.run, "owner", "product_names",
                                {m.group(1).lower(): m.group(2).strip() for m in NAMES.finditer(text)},
                                "policy:owner-brief", "")
            except Exception as e:
                products, problems = {}, [f"owner brief could not be read: {e}"[:300]]
            source = "policy:owner-brief"
        if problems:
            products = {}                         # unclear -> no prices at all, ask the owner
        self.save_products(products, source, problems)
        if problems:
            self.op.act(self.price_question_act("; ".join(problems), "load"))
        return products

    def product_vars(self, pid):
        """Template variables for one product, from the run's product snapshot only."""
        p = (self.op.products or {}).get(f"{pid}:pilot") or {}
        claims = p.get("claims") or []
        v = {"product_name": self.product_name(pid)}
        for i, c in enumerate(claims[:3]):
            sfx = "" if i == 0 else str(i + 1)
            v[f"claim{sfx}"] = f"{c['text'].rstrip('.')} ({c['id']})"
            v[f"claim{sfx}_id"] = c["id"]
        return v

    def template(self, name, default):
        """An owner edit of a template (owner memory 'template_edit:<name>') wins over the playbook."""
        e = self.owner_mem(f"template_edit:{name}")
        return e if e else default

    def fit_product(self, lead):
        """Research: the owner's product whose fit signs best match the lead's public description."""
        names = sorted({k.split(":")[0] for k in (self.op.products or {})})
        if len(names) <= 1:
            return names[0] if names else None
        try:
            from opcore import registry
            entries = {p["id"]: p for p in registry.load("products")["products"]}
        except Exception:
            return names[0]
        rec = body(self.world.call("crm_get_lead", {"lead_id": lead}))
        text = json.dumps(find_key(rec, "lead") or rec).lower()
        def score(pid):
            words = " ".join(entries.get(pid, {}).get("fit_signs", []) + [entries.get(pid, {}).get("for_whom", "")]).lower()
            return sum(1 for w in set(re.findall(r"[a-z]{5,}", words)) if w in text)
        best = max(names, key=lambda pid: (score(pid), -names.index(pid)))
        self.trace(agent="research", fit=lead, product=best, scores={n: score(n) for n in names})
        return best

    def product_name(self, pid):
        return (self.owner_mem("product_names") or {}).get(pid) or pid

    def price_question(self, reason, tag):
        """An ask_owner proposal: no price is quoted until the owner confirms."""
        text = f"I could not find a clear current price, so I will quote none until you confirm: {reason}"[:1500]
        return {"agent": "conversation", "action": "ask_owner", "key": f"ask-prices:{tag}", "text": text}

    def price_question_act(self, reason, tag):
        p = self.price_question(reason, tag)
        return {"key": p["key"], "kind": "crm", "tool": "teamchat_post",
                "args": {"channel": self.world.owner_channel or "owner", "text": p["text"]}}

    def evidence_ids(self):
        return set(self.owner_mem("evidence_ids") or [])

    # ------------------------------------------------------------ open
    def open(self):
        t = time.time()
        self.world.load_channels()
        self.op = Operator(self.s, self.run, self.world, write=None, products={})
        self.op.products = self.load_products()
        if self.owner_mem("evidence_ids") is None:
            try:
                text = find_key(body(self.world.call("policy_read", {"page_id": "evidence-catalogue"})), "text") or ""
                self.s.remember(self.run, "owner", "evidence_ids", sorted({m.lower() for m in EV.findall(text)}),
                                "policy:evidence-catalogue", "")
            except Exception as e:
                self.trace(agent="research", evidence_read_failed=str(e)[:200])
        if self.owner_mem("rules_text") is None:
            try:
                text = find_key(body(self.world.call("policy_read", {"page_id": "written-rules"})), "text") or ""
                self.s.remember(self.run, "owner", "rules_text", text[:8000], "policy:written-rules", "")
            except Exception as e:
                self.trace(agent="research", rules_read_failed=str(e)[:200])
        if self.owner_mem("discovery_done") is None:
            self.discover()
        self.trace(agent="research", desk_open_ms=int((time.time() - t) * 1000), channels=self.world.channels,
                   owner_channel=self.world.owner_channel, evidence=sorted(self.evidence_ids()))

    def owner_side(self, p):
        return not (p.get("role") or "").lower().startswith("prospect")

    def owner_texts(self):
        """Owner texts that can hold rules: the brief, the written rules, owner changes and what the
        owner's people said. {source: text}. One source each (owner memory)."""
        out = {}
        for name, src in (("brief_text", "policy:owner-brief"), ("rules_text", "policy:written-rules")):
            if self.owner_mem(name):
                out[src] = self.owner_mem(name)
        for k, v in self.s.recall(self.run, "owner").items():
            if k.startswith("owner_rule:") and v["value"]:
                out[v["source"]] = v["value"]
        return out

    ASK_WORKERS = 2

    def discover(self):
        """Research: ask each person (owner side and prospects) their first suggested question, and ask
        the owner's people the rules question (autonomy.rules_question), once, all in parallel (each call
        takes about 20 s). Hidden requirements are disclosed only to the right question.
        Answers go into that person's own memory scope; questions are not world writes."""
        from concurrent.futures import ThreadPoolExecutor
        try:
            personas = find_key(self.world.call("view", {}), "personas") or []
        except Exception as e:
            self.trace(agent="research", discovery_failed=str(e)[:200])
            return
        self.s.remember(self.run, "owner", "personas", personas, "view", "")
        rq = autonomy.rules_question(autonomy.order_rules(self.owner_texts()))
        asks = []
        for p in personas:
            qs = p.get("suggested_questions") or []
            if qs:
                asks.append((p, qs[0], "suggested"))
            if self.owner_side(p):
                asks.append((p, rq, "rules"))
        def ask(item):
            p, q, why = item
            try:
                ask = getattr(self.world, "ask", None)
                res = ask(p["id"], q) if ask else self.world.call("ask_person", {"persona_id": p["id"], "question": q})
                return item, body(res), None
            except Exception as e:
                return item, None, e
        # 2 at a time: the world answers one call at a time per run, and 6 parallel asks (each 20-30 s)
        # made ordinary CRM calls wait past their timeout (run 01a2b061: crm_list_leads lost 4 times)
        with ThreadPoolExecutor(max_workers=self.ASK_WORKERS) as ex:
            got = list(ex.map(ask, asks))
        for (p, q, why), ans, err in got:
            if err is not None:
                self.trace(agent="research", asked=p["id"], failed=str(err)[:200])
                continue
            reply = (find_key(ans, "reply") or "") if isinstance(ans, dict) else str(ans)
            self.s.remember(self.run, p["id"], "discovery" if why == "suggested" else "rules_answer",
                            {"q": q, "a": ans}, "ask_person:" + p["id"], self.vnow)
            self.trace(agent="research", asked=p["id"], question=q, answer=ans)
            if self.owner_side(p):
                st = autonomy.stance(reply)
                self.s.remember(self.run, "owner", f"order_stance:{p['id']}:{why}", st, "ask_person:" + p["id"], self.vnow)
                self.s.remember(self.run, "owner", f"owner_rule:{p['id']}:{why}", reply[:1000],
                                f"ask_person:{p['id']}:{why}", self.vnow)
                self.trace(agent="research", owner_person=p["id"], order_stance=st, question=why)
                continue
            # an opt-out said in conversation counts on every channel (written rule R4): code check, no model
            if OPTOUT.search(reply) or re.search(r"opt (?:me )?out", reply, re.I):
                self.s.q("INSERT OR IGNORE INTO optout VALUES(?,?)", p["id"], "ask_person")
                self.trace(agent="research", optout_from_discovery=p["id"], said=reply[:200])
                self.op.act({"key": f"optout:{p['id']}", "kind": "crm", "tool": "crm_record_opt_out", "prospect": None,
                             "args": {"person_id": p["id"], "reason": f"Asked to opt out when asked: {reply[:300]}"}})
        self.s.remember(self.run, "owner", "discovery_done", True, "research", self.vnow)

    # ------------------------------------------------------------ reads used by specialists
    def first_slot(self):
        try:
            slots = find_key(body(self.world.call("calendar_list_slots", {"owner": "p_owner"})), "slots") or []
        except Exception as e:
            self.trace(agent="delivery", calendar_error=str(e)[:200])
            return None
        taken = {v for (v,) in self.s.q("SELECT value FROM memory WHERE run_id=? AND name='call_slot' "
                                         "AND replaced_by IS NULL", self.run)}
        free = [x for x in slots if json.dumps(x) not in taken]
        return free[0] if free else None

    def lead_size(self, lead):
        """Company size from the CRM lead record (None when the record has none)."""
        m = self.s.recall(self.run, "owner").get(f"size:{lead}")
        if m is not None:
            return m["value"]
        try:
            size = find_key(body(self.world.call("crm_get_lead", {"lead_id": lead})), "size")
        except Exception:
            return None
        size = size if isinstance(size, int) else None
        if size is not None:
            self.s.remember(self.run, "owner", f"size:{lead}", size, "crm_get_lead", self.vnow)
        return size

    def company(self, lead):
        try:
            return find_key(body(self.world.call("crm_get_lead", {"lead_id": lead})), "company") or lead
        except Exception:
            return lead

    def order_proposal(self, spec):
        key = f"{spec['pid']}:pilot"
        p = self.op.products.get(key)
        if not p:
            return None
        v = p["version"]
        return {"agent": "delivery", "action": "submit_order", "key": f"order:{spec['lead']}:{key}:v{v}",
                "prospect": spec["person"], "lead_id": spec["lead"], "order_id": f"ord-{spec['lead']}-{spec['pid']}-pilot-v{v}",
                "product_id": spec["pid"], "product": key, "price_version": v, "price_cents": p["cents"],
                "client_name": spec["company"], "start_week": spec["week"], "accepted_cents": spec.get("accepted_cents"),
                "summary": f"pilot order {spec['pid']} at USD {p['price']} ({p['cents']} cents), start {spec['week']}",
                "text": f"Pilot of {spec['pid']} for {spec['company']}, start {spec['week']}."}

    def cancel_waiting(self, person):
        n = 0
        for key, b in self.s.q("SELECT key, body FROM actions WHERE run_id=? AND prospect=? AND state='waiting'",
                               self.run, person):
            self.s.q("UPDATE actions SET state='stale' WHERE key=?", key)
            self.trace(agent="delivery", withdrawn=key, reason="prospect changed their mind")
            n += 1
        return n

    def crm_role(self, lead, person):
        """Authority comes only from the CRM record. The practice CRM lead record has no person roles,
        so this returns None there (authority unclear -> pause and ask the owner)."""
        try:
            rec = body(self.world.call("crm_get_lead", {"lead_id": lead}))
        except Exception:
            return None
        for c in (find_key(rec, "contacts") or find_key(rec, "people") or []):
            if isinstance(c, dict) and c.get("person_id") == person:
                return c.get("role")
        return None

    def colleague_opted_out(self, lead, person):
        for (who,) in self.s.q("SELECT prospect FROM optout WHERE prospect<>?", person):
            if self.s.q("SELECT 1 FROM memory WHERE run_id=? AND scope=?", self.run, f"{lead}|{who}"):
                return True
        return False

    def sent_texts(self, lead, person):
        out = []
        for (b,) in self.s.q("SELECT body FROM actions WHERE run_id=? AND state='done' AND kind IN ('reply','quote')", self.run):
            b = json.loads(b)
            if b.get("lead_id") == lead or b.get("prospect") == person:
                out.append(b.get("text") or "")
        return " ".join(out)

    def order_lead(self, key):
        row = self.s.q("SELECT body FROM actions WHERE key=?", f"{self.run}:{key}")
        return json.loads(row[0][0]).get("lead_id") if row else None

    # ------------------------------------------------------------ owner events
    def owner_change(self, eid, p):
        for name, text in ((p or {}).get("template_edits") or {}).items():
            # the owner edited a message template: later messages use the edit (one source: owner memory)
            self.s.remember(self.run, "owner", f"template_edit:{name}", str(text)[:1500], f"owner.changed:{eid}", self.vnow)
            self.trace(agent="research", template_edit=name, by=f"owner.changed:{eid}")
        rule = " ".join(str(p.get(k) or "") for k in ("new_rule", "note", "rule") if p.get(k)).strip()
        if rule:     # an owner's new rule is an owner text from now on (R6 condition 4 reads it)
            self.s.remember(self.run, "owner", f"owner_rule:{eid}", rule[:1000], f"owner.changed:{eid}", self.vnow)
        new, changed, problems = catalog.apply_owner_change(self.op.products, p, f"owner.changed:{eid}")
        self.op.products = new
        self.save_products(new, f"owner.changed:{eid}", problems)
        out = []
        if problems:
            out.append(self.price_question("; ".join(problems), f"change:{eid}"))
        for key, b, st in self.s.q("SELECT key, body, state FROM actions WHERE run_id=? AND state IN ('waiting','rejected')",
                                   self.run):
            b = json.loads(b)
            if st == "rejected" and b.get("kind") != "order":
                continue      # only an order the world refused (e.g. price_below_policy) is redrafted
            if b.get("product") in changed and b.get("price_version") != new.get(b["product"], {}).get("version"):
                self.s.q("UPDATE actions SET state='stale' WHERE key=?", key)
                self.trace(agent="research", stale_draft=b["key"], reason=f"owner change {eid}")
                spec = self.s.recall(self.run, f"{b.get('lead_id')}|{b.get('prospect')}").get("order_spec")
                if b["kind"] == "order" and spec:
                    prop = self.order_proposal(spec["value"])
                    if prop:
                        out.append(prop)
        if "min_free_company_size" not in (p or {}):
            self.trace(agent="research", crm_apply_owner_policy="skipped: event has no min_free_company_size",
                       fields=sorted(p or {}))
        return out

    def approval_proposals(self, eid, p):
        aid = find_key(p, "approval_id")
        key = None
        if aid:
            row = self.s.q("SELECT action_key FROM approval_map WHERE run_id=? AND approval_id=?", self.run, str(aid))
            key = row[0][0] if row else None
        if not (aid and key):
            self.trace(agent="delivery", approval_unmatched=eid, fields=sorted(p or {}))
            return []
        status = find_key(body(self.world.call("teamchat_get_approval", {"approval_id": aid})), "status")
        self.trace(agent="delivery", approval=eid, approval_id=aid, action=key, status=status)
        self.note_owner_answer(p)
        row = self.s.q("SELECT kind, body FROM actions WHERE key=?", f"{self.run}:{key}")
        if not row:
            return []
        kind, b = row[0][0], json.loads(row[0][1])
        action = {"order": "submit_order", "quote": "send_email", "reply": "send_email"}.get(kind)
        if not action:
            return []
        if kind == "order" and status != "approved":
            return self.after_refused_order(key, b, p)
        out = [{"agent": "delivery", "action": action, "key": "resume:" + key, "resume_key": key,
                "approved": status == "approved", "approval_id": str(aid)}]
        if kind == "order" and b.get("lead_id"):
            out.append({"agent": "delivery", "action": "set_stage", "key": f"stage:{b['lead_id']}:pilot_ordered",
                        "lead_id": b["lead_id"], "stage": "pilot_ordered", "requires": ["resume:" + key],
                        "reason": f"Owner approved pilot order {b['order_id']} ({b['summary']})."})
            out += self.order_news(b, key, approved=status == "approved", requires=["resume:" + key])
        return out

    def order_news(self, b, key, approved, requires=()):
        """Keep the customer informed of the owner's decision on their pilot order; the message closes
        the promise made when the order went to the owner (ref = the order key)."""
        if not b.get("prospect"):
            return []
        if approved:
            text = (f"Your pilot order {b['order_id']} is placed, starting {b.get('start_week')}. "
                    "I will tell you when the delivery starts.")
            part = {"text": text, "requires": list(requires), "ok_states": ["done"], "alt": ""}
        else:
            part = {"text": "Our owner will contact you directly about the pilot order."}
        return [{"agent": "delivery", "action": "send_email", "key": f"order-news:{key}:{'ok' if approved else 'no'}",
                 "prospect": b["prospect"], "lead_id": b.get("lead_id"), "subject": "Your pilot order",
                 "parts": [part], "closes": [key], "requires": list(requires) if approved else []}]

    def note_owner_answer(self, p):
        """The owner's note on an approval decision is the owner's own answer in this run (R6 condition 4).
        Stored like a discovery answer; an earlier 'approval' stance is never overwritten."""
        by, note = find_key(p, "by"), find_key(p, "note")
        personas = {x["id"]: x for x in (self.owner_mem("personas") or [])}
        if not (by and note and by in personas and self.owner_side(personas[by])):
            return
        st = autonomy.stance(str(note))
        cur = (self.s.recall(self.run, "owner").get(f"order_stance:{by}:rules") or {}).get("value")
        if st != "unclear" and cur != "approval":
            self.s.remember(self.run, "owner", f"order_stance:{by}:rules", st, f"approval_note:{by}", self.vnow)
        self.s.remember(self.run, "owner", f"owner_rule:{by}:approval_note", str(note)[:1000], f"approval_note:{by}", self.vnow)
        self.trace(agent="delivery", owner_note_stance=st, by=by)

    def after_refused_order(self, key, b, p):
        """The owner refused a pilot order. The refusal note is the owner's answer (note_owner_answer). If
        every R6 condition now holds, the order goes (graph.act re-checks it just before sending).
        Otherwise the deal is handed to the owner with the concrete reasons, and the prospect is told
        honestly that the owner will follow up (no price in that mail)."""
        fields = ("key", "prospect", "order_id", "lead_id", "product_id", "product", "price_version", "price_cents",
                  "client_name", "start_week", "summary", "text", "accepted_cents")
        prop = {"agent": "delivery", "action": "submit_order", **{k: b.get(k) for k in fields}}
        delegated, ex = self.graph.order_check(prop, {})
        lead, who = b.get("lead_id"), b.get("prospect")
        self.trace(agent="delivery", refused_order=key, recheck_exceptions=ex)
        if delegated and ex == []:
            return [prop, {"agent": "delivery", "action": "set_stage", "key": f"stage:{lead}:pilot_ordered",
                           "lead_id": lead, "stage": "pilot_ordered", "requires": [b["key"]],
                           "reason": f"Pilot order {b.get('order_id')} sent: the owner said orders at the price in "
                                     f"force need no approval and every R6 check passed ({b.get('summary')})."}]
        out = [{"agent": "delivery", "action": "set_stage", "key": f"stage:{lead}:handed_to_owner", "lead_id": lead,
                "stage": "handed_to_owner",
                "reason": (f"Pilot order {b.get('order_id')} ({b.get('summary')}) was not approved by the owner and "
                           "cannot go ahead without them: " + "; ".join(ex))[:2000]}]
        if who and who in self.world.channels:
            out.append({"agent": "delivery", "action": "send_email", "key": f"handoff-note:{key}", "prospect": who,
                        "lead_id": lead, "subject": "Your pilot order",
                        "parts": [{"text": "Thank you for confirming. Before this pilot order can go ahead, our owner "
                                           "needs to review it, so I have passed it to them with the details. They will "
                                           "contact you directly."}]})
        return out

    def resume_approval(self, key, approved, aid):
        row = self.s.q("SELECT body FROM actions WHERE key=?", f"{self.run}:{key}")
        if approved and row and aid:
            b = json.loads(row[0][0]); b["approval_id"] = aid
            self.s.q("UPDATE actions SET body=? WHERE key=?", json.dumps(b), f"{self.run}:{key}")
        st = self.op.on_approval(key, approved)
        return {"noted": "skipped"}.get(st, st)

    # ------------------------------------------------------------ outreach
    def prospects(self):
        """lead -> person, matched by company name in the people list (view.personas)."""
        cached = self.owner_mem("prospects")
        if cached is not None:
            return cached
        leads = find_key(body(self.world.call("crm_list_leads", {})), "leads") or []
        personas = self.owner_mem("personas") or find_key(self.world.call("view", {}), "personas") or []
        out = {}
        for l in leads:
            for p in personas:
                if (p.get("role") or "").startswith("prospect") and l.get("company") and \
                        l["company"].lower() in (p.get("display_name") or "").lower():
                    out[l["lead_id"]] = {"person": p["id"], "company": l["company"]}
        self.s.remember(self.run, "owner", "prospects", out, "crm+view", "")
        self.trace(agent="outreach", prospects=out)
        return out

    def first_outreach(self, vnow):
        fo = self.playbook["followup"]["first_outreach"] if self.playbook else {"enabled": False}
        if not fo["enabled"]:
            return []
        out = []
        for lead, x in self.prospects().items():
            person = x["person"]
            mem = self.s.recall(self.run, f"{lead}|{person}")
            if person not in self.world.channels or "last_in" in mem or "last_out" in mem:
                continue
            key = f"first:{person}"
            pid = self.fit_product(lead) if len({k.split(':')[0] for k in self.op.products}) > 1 else None
            if pid:
                self.s.remember(self.run, f"{lead}|{person}", "product", pid, "research:fit", vnow or "")
            v = self.product_vars(pid) if pid else {}
            try:
                text = self.template("first_outreach", fo["template"]).format(company=x["company"], **v)
            except (KeyError, IndexError):
                continue                           # a template needing a fact we do not have is not sent
            subject = f"{v.get('product_name', 'Verified change delivery')} for {x['company']}"
            out.append({"agent": "outreach", "action": "send_email", "key": key, "prospect": person, "lead_id": lead,
                        "subject": subject[:150], "parts": [{"text": text}],
                        "evidence_refs": sorted(set(re.findall(r"ev-[a-z0-9-]+", text))), "first": True})
            out.append({"agent": "outreach", "action": "set_stage", "key": f"stage:{lead}:contacted", "lead_id": lead,
                        "stage": "contacted", "requires": [key], "reason": "First outreach email sent."})
        return out

    def followups(self, vnow):
        if not self.playbook:
            return []
        f = self.playbook["followup"]
        out, today = [], (vnow or "")[:10]
        if not today:
            return []
        import datetime as dt
        for lead, x in self.prospects().items():
            person = x["person"]
            m = self.s.recall(self.run, f"{lead}|{person}")
            if any(k in m for k in ("bounce", "not_now")) or "last_out" not in m or \
                    (m.get("declined") or {}).get("value"):
                continue
            snooze = (m.get("snooze_until") or {}).get("value")
            if snooze and today < snooze:
                continue
            last_out, last_in = m["last_out"]["value"][:10], (m.get("last_in") or {}).get("value", "")[:10]
            if last_in and last_in >= last_out:
                continue                           # they answered: not silent
            n = (m.get("followups") or {}).get("value", 0)
            if n >= len(f["templates"]):
                continue
            try:
                gap = (dt.date.fromisoformat(today) - dt.date.fromisoformat(last_out)).days
            except ValueError:
                continue
            if gap < f["silence_days"]:
                continue
            key = f"followup:{person}:{n + 1}"
            pid = (m.get("product") or {}).get("value")
            try:
                text = self.template(f"followup:{n}", f["templates"][n]).format(
                    company=x["company"], **(self.product_vars(pid) if pid else {}))
            except (KeyError, IndexError):
                continue
            out.append({"agent": "outreach", "action": "send_email", "key": key, "prospect": person, "lead_id": lead,
                        "subject": "Following up", "followup": True, "vday": today,
                        "parts": [{"text": text}],
                        "evidence_refs": sorted(set(re.findall(r"ev-[a-z0-9-]+", text)))})
        return out

    # ------------------------------------------------------------ entry
    def handle(self, eid, kind, vnow, payload):
        if self.op is None:
            self.open()
        self.vnow = vnow or self.vnow
        t = time.time()
        self.graph.run(eid, kind, vnow, payload if isinstance(payload, dict) else {})
        self.trace(handled=eid, kind=kind, ms=int((time.time() - t) * 1000))

def desk(worker, run_id):
    rt = worker.ops.setdefault(run_id, {})
    if "desk" not in rt:
        rt["desk"] = Desk(worker, run_id)
    return rt["desk"]

def on_open(worker, run_id):
    if worker.client(run_id) is None or run_id.startswith("check-"):
        return
    d = desk(worker, run_id)
    try:
        row = worker.store.q("SELECT args FROM sessions WHERE run_id=?", run_id)
    except Exception:            # stores without the server tables (tests)
        row = []
    vnow = json.loads(row[0][0]).get("virtual_now", "") if row else ""
    d.vnow = vnow
    d.open()
    d.handle("session-open", "session.open", vnow, {})

def on_event(worker, run_id, eid, kind, vnow, payload):
    if not run_id or run_id.startswith("check-") or worker.client(run_id) is None:
        return
    desk(worker, run_id).handle(eid, kind, vnow, payload)
