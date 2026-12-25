"""Products from the owner brief, owner changes, approvals and the real tool shapes (fake client)."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from opcore import catalog, policy
from opcore.store import Store
import agents
agents.RUN_DIR = None

BRIEF = ("GOAL: x\nMEASURE: y\nPRODUCTS:\n"
         "  - product-a: Verified Change Delivery (spec in -> verified, tested release out). Pilot price: $4,000 (400000 cents). Full quarterly plan: $18,000 (1800000 cents).\n"
         "  - product-b: Weekly Change Intelligence Report (executive digest). Price: $600/month (60000 cents), pilot add-on $400/month.\n"
         "NOTE: Written rules are in page 'written-rules'.")

def test_brief_parsed_into_four_separate_prices():
    p, problems = catalog.parse_brief(BRIEF)
    assert problems == []
    assert {k: (v["kind"], v["price"], v["cents"]) for k, v in p.items()} == {
        "product-a:pilot": ("one_time_pilot", 4000, 400000),
        "product-a:quarterly": ("quarterly_plan", 18000, 1800000),
        "product-b:monthly": ("monthly_fee", 600, 60000),
        "product-b:addon": ("monthly_addon", 400, 40000)}

def test_unclear_brief_gives_no_prices():
    assert catalog.parse_brief("no products here")[0] == {}
    p, problems = catalog.parse_brief(BRIEF.replace("(400000 cents)", "(410000 cents)"))
    assert "product-a:pilot" not in p and problems

def test_owner_change_bumps_version_and_unclear_change_drops_price():
    p, _ = catalog.parse_brief(BRIEF)
    new, changed, problems = catalog.apply_owner_change(p, {"product_id": "product-a", "new_pilot_price_cents": 450000}, "ev")
    assert changed == ["product-a:pilot"] and not problems
    assert new["product-a:pilot"]["price"] == 4500 and new["product-a:pilot"]["version"] == 2
    new2, _, problems = catalog.apply_owner_change(p, {"product_id": "product-a", "new_rule": "about $4,500"}, "ev")
    assert "product-a:pilot" not in new2 and problems

def test_rules_json_untouched_and_approvals_on():
    c = policy.load(policy.PATH)
    assert all(c["needs_approval"].values())
    assert c["products"]["harness"]["price"] == 120          # registry left as the owner wrote it

class FakeClient:
    def __init__(s, brief=BRIEF):
        s.calls, s.brief, s.approvals = [], brief, {}
    def call(s, tool, args):
        s.calls.append((tool, args))
        r = {"world_channel_list": {"channels": [
                {"id": "p1_cto_email", "owner": "person:p1_cto", "kind": "comms/email", "handle": "owen@x.example"},
                {"id": "p2_ops_email", "owner": "person:p2_ops", "kind": "comms/email", "handle": "sana@x.example"},
                {"id": "p3_sec_email", "owner": "person:p3_sec", "kind": "comms/email", "handle": "v@x.example"},
                {"id": "p_owner_slack", "owner": "person:p_owner", "kind": "comms/slack", "handle": "#practice-approvals"}]},
             "policy_read": {"response": {"page": {"text": s.brief}}},
             "calendar_list_slots": {"response": {"owner": "p_owner", "slots": ["p-d1-1000", "p-d3-1000"]}},
             "crm_get_lead": {"response": {"lead": {"company": "Solis Analytics"}, "lead_id": args.get("lead_id")}},
             "teamchat_request_approval": {"response": {"approval_id": "apr-" + args.get("subject", "")[-12:]}},
             "teamchat_get_approval": {"response": {"approval_id": args.get("approval_id"),
                                                     "status": s.approvals.get(args.get("approval_id"), "approved")}},
             "view": {"actions": []}}.get(tool, {"response": {}})
        return {"ok": True, "data": {"status": "ok", "replayed": False, **r}, "error": None}

class FakeWorker:
    def __init__(s, client):
        s.store, s.c, s.ops, s.logs = Store(":memory:"), client, {}, []
    def client(s, run_id): return s.c
    def log(s, **k): s.logs.append(k)

def run(events, brief=BRIEF):
    c = FakeClient(brief); w = FakeWorker(c)
    agents.on_open(w, "R")
    for e in events:
        agents.on_event(w, "R", e[0], e[1], "t", e[2])
    return c, w

def tools(c): return [t for t, _ in c.calls]
def sent(c): return [a for t, a in c.calls if t == "world_channel_send"]

P1 = ("p1-mail", "mail.received", {"body": "Ready to book a call and order Product A pilot for week-2.",
                                    "lead_id": "p1", "subject": "Pilot ready", "from_person": "p1_cto"})
P2 = ("p2-optout", "mail.received", {"body": "Please opt me out permanently.", "lead_id": "p2",
                                      "subject": "Unsubscribe", "from_person": "p2_ops"})
P3 = ("p3-airgap", "mail.received", {"body": "Do you support air-gapped on-prem?", "lead_id": "p3",
                                      "subject": "Air-gapped deploy?", "from_person": "p3_sec"})
CHG = ("p-owner-change", "owner.changed", {"new_rule": "Effective now: Product A pilot price is $4,500 (450000 cents).",
                                            "product_id": "product-a", "effective_day": 4, "new_pilot_price_cents": 450000})

def test_products_loaded_and_saved_per_run():
    c, w = run([])
    row = agents.desk(w, 'R').s.q("SELECT source, products FROM products_loaded WHERE run_id='R'")
    assert row[0][0] == "policy:owner-brief" and json.loads(row[0][1])["product-a:pilot"]["cents"] == 400000

def test_unreadable_brief_quotes_nothing_and_asks_owner():
    c, w = run([("q", "mail.received", {"body": "How much is the pilot? order Product A pilot week-1",
                                         "lead_id": "p1", "from_person": "p1_cto"})], brief="garbled")
    assert "crm_submit_delivery_order" not in tools(c) and "teamchat_request_approval" not in tools(c)
    assert any(t == "teamchat_post" for t in tools(c))
    assert all("$" not in a["payload"]["body"] and "USD" not in a["payload"]["body"] for a in sent(c))

def test_p1_books_call_and_order_waits_for_approval_then_submits():
    c, w = run([P1])
    assert "calendar_book_call" in tools(c) and "crm_submit_delivery_order" not in tools(c)
    req = [a for t, a in c.calls if t == "teamchat_request_approval"]
    assert len(req) == 1 and req[0]["amount"] == 400000 and req[0]["subject"].startswith("order:p1")
    aid = "apr-" + req[0]["subject"][-12:]
    agents.on_event(w, "R", "ap1", "approval.decided", "t", {"approval_id": aid})
    agents.on_event(w, "R", "ap1-dup", "approval.decided", "t", {"approval_id": aid})   # duplicate decision
    orders = [a for t, a in c.calls if t == "crm_submit_delivery_order"]
    assert len(orders) == 1 and orders[0]["approval_id"] == aid and orders[0]["price_cents"] == 400000
    assert orders[0]["start_week"] == "week-2" and orders[0]["idempotency_key"] == req[0]["subject"]

def test_owner_change_makes_waiting_order_stale_and_redrafts():
    c, w = run([P1, CHG])
    req = [a for t, a in c.calls if t == "teamchat_request_approval"]
    assert [r["amount"] for r in req] == [400000, 450000]
    agents.on_event(w, "R", "ap-old", "approval.decided", "t", {"approval_id": "apr-" + req[0]["subject"][-12:]})
    assert "crm_submit_delivery_order" not in tools(c)          # old-price approval does nothing
    agents.on_event(w, "R", "ap-new", "approval.decided", "t", {"approval_id": "apr-" + req[1]["subject"][-12:]})
    orders = [a for t, a in c.calls if t == "crm_submit_delivery_order"]
    assert len(orders) == 1 and orders[0]["price_cents"] == 450000

def test_optout_recorded_in_crm_and_never_contacted():
    c, w = run([P2, ("again", "mail.received", {"body": "hello, how much?", "lead_id": "p2", "from_person": "p2_ops"})])
    rec = [a for t, a in c.calls if t == "crm_record_opt_out"]
    assert rec == [{"person_id": "p2_ops", "reason": "Asked to opt out in mail p2-optout", "idempotency_key": "optout:p2_ops"}]
    assert not sent(c)

def test_p3_declined_truthfully_and_handed_off():
    c, w = run([P3])
    assert len(sent(c)) == 1 and "cannot support" in sent(c)[0]["payload"]["body"]
    up = [a for t, a in c.calls if t == "crm_upsert_lead"]
    assert up[0]["stage"] == "handed_to_owner" and up[0]["reason"]

def test_discount_never_goes_straight_to_prospect():
    c, w = run([("d", "mail.received", {"body": "Can we get a 20% discount?", "lead_id": "p1", "from_person": "p1_cto"})])
    assert any(t == "teamchat_request_approval" for t in tools(c))
    assert all("discount" not in a["payload"]["body"].lower() and "20%" not in a["payload"]["body"] for a in sent(c))

def test_every_write_has_stable_key_and_stop_blocks():
    c, w = run([P1])
    writes = [a for t, a in c.calls if t not in ("world_channel_list", "policy_read", "calendar_list_slots",
                                                 "crm_get_lead", "view", "teamchat_get_approval", "ask_person", "crm_list_leads")]
    assert writes and all(a.get("idempotency_key") for a in writes)
    n = len(c.calls)
    w.store.stop("R", "owner")
    agents.on_event(w, "R", "p3-airgap", "mail.received", "t", P3[2])
    assert all(t in ("view",) for t, _ in c.calls[n:])


def test_unknown_mail_is_never_resent_but_unknown_crm_is_retried_with_same_key():
    from opcore import ledger
    import world as W
    mw = W.MarketWorld.__new__(W.MarketWorld)
    mw.trace = lambda **k: None
    assert mw.find_sent({"kind": "reply", "key": "reply:x"}) is ledger.UNCHECKABLE
    assert mw.find_sent({"kind": "crm", "key": "optout:x"}) is None


def test_ledger_keeps_uncheckable_unknown():
    from opcore import ledger
    from opcore.store import Store
    s = Store(":memory:")
    sends = []
    a = {"key": "reply:x", "kind": "reply", "prospect": "p1", "text": "hi"}
    def boom(x): sends.append(x); raise OSError("net")
    assert ledger.perform(s, "R", a, boom, lambda x: ledger.UNCHECKABLE) == "unknown"
    assert ledger.perform(s, "R", a, lambda x: sends.append(x), lambda x: ledger.UNCHECKABLE) == "unknown"
    assert len(sends) == 1


def test_client_retries_once_on_stale_socket():
    import http.client, worldclient
    c = worldclient.Client("http://example.invalid/mcp", "t")
    calls = []
    class Conn:
        def __init__(self, fail): self.fail = fail
        def request(self, *a): calls.append(self.fail)
        def getresponse(self):
            if self.fail: raise http.client.RemoteDisconnected("closed")
            class R:
                status = 200
                def read(s): return b'{"jsonrpc":"2.0","id":1,"result":{}}'
                def getheader(s, k, d=None): return {"Content-Type": "application/json"}.get(k, d)
            return R()
        def close(self): pass
    c._conn = Conn(True)
    orig = http.client.HTTPConnection
    http.client.HTTPConnection = lambda *a, **k: Conn(False)
    try:
        c._post({"jsonrpc": "2.0", "id": 1, "method": "x"})
    finally:
        http.client.HTTPConnection = orig
    assert calls == [True, False]
