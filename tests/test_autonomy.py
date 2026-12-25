"""R6 option (c): a pilot order goes without asking only when the owner entry delegates and all four
conditions hold, re-checked just before sending. One test per case."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pytest
import agents, graph
from opcore import autonomy
from test_market import FakeClient, FakeWorker, BRIEF, tools

OWNER_OK = "Orders at the price in force do not need my approval; just keep me informed."
RULE_BRIEF = BRIEF + ("\nNOTE: Check with our Ops Lead (owner_ops) and Finance Controller (owner_finance) "
                      "before quoting discounts or committing pilot start dates.")
PEOPLE = [{"id": "p1_cto", "role": "prospect-cto", "display_name": "Owen · CTO, Solis Analytics",
           "suggested_questions": ["Are you ready for a Product A pilot?"]},
          {"id": "p_owner", "role": "owner", "display_name": "Samira · Practice Owner",
           "suggested_questions": ["What does this rehearsal test?"]}]

class W(FakeClient):
    def __init__(s, brief=BRIEF, people=PEOPLE, rules_answers=None):
        super().__init__(brief); s.people, s.rules_answers = people, rules_answers or {"p_owner": OWNER_OK}
    def call(s, tool, args):
        if tool == "view":
            s.calls.append((tool, args))
            return {"ok": True, "data": {"actions": [], "personas": s.people}}
        if tool == "ask_person":
            s.calls.append((tool, args))
            pid, q = args["persona_id"], args["question"]
            reply = s.rules_answers.get(pid, "") if q.startswith("Which of your rules") else "Happy to talk."
            return {"ok": True, "data": {"status": "ok", "response": {"persona_id": pid, "reply": reply}}}
        if tool == "policy_read" and args.get("page_id") == "written-rules":
            s.calls.append((tool, args))
            return {"ok": True, "data": {"status": "ok", "response": {"page": {"text": "R1. Only quote prices in force."}}}}
        return super().call(tool, args)

@pytest.fixture(autouse=True)
def simhours_owner(monkeypatch):
    monkeypatch.setenv("OPERATOR_OWNER", "simhours-owner")

def mail(body, world=None, person="p1_cto", pre=None):
    c = world or W(); w = FakeWorker(c)
    agents.on_open(w, "R")
    d = agents.desk(w, "R")
    if pre:
        pre(d)
    agents.on_event(w, "R", "m1", "mail.received", "2026-12-23T09:00:00Z",
                    {"body": body, "lead_id": "p1", "subject": "s", "from_person": person})
    return c, d

BUY = "Ready to book a call and order the Product A pilot for week-2."
def ordered(c): return [a for t, a in c.calls if t == "crm_submit_delivery_order"]
def asked(c): return [a for t, a in c.calls if t == "teamchat_request_approval"]
def exceptions(d):
    for (data,) in d.s.q("SELECT data FROM traces ORDER BY id DESC"):
        x = json.loads(data)
        if "order_check" in x:
            return x["exceptions"]

def test_all_conditions_hold_order_sent_without_asking():
    c, d = mail(BUY)
    assert exceptions(d) == []
    o = ordered(c)
    assert len(o) == 1 and o[0]["price_cents"] == 400000 and "approval_id" not in o[0]
    assert not asked(c)

def test_rules_question_is_asked_of_owner_side_only():
    c, _ = mail(BUY)
    rq = [a["persona_id"] for t, a in c.calls if t == "ask_person" and a["question"].startswith("Which of your rules")]
    assert rq == ["p_owner"]

def test_my_market_owner_keeps_approval(monkeypatch):
    monkeypatch.setenv("OPERATOR_OWNER", "remetula")
    c, d = mail("Ready to order the delivery harness pilot for week-2.")
    assert not ordered(c) and len(asked(c)) == 1
    assert any("keeps approval" in e for e in exceptions(d))

def test_invalid_owner_registry_never_loosens(monkeypatch, tmp_path):
    bad = tmp_path / "owners.json"; bad.write_text('{"version": 1, "owners": [{"id": "simhours-owner"}]}')
    monkeypatch.setattr(autonomy, "OWNERS", bad)
    monkeypatch.setattr(autonomy.delegates_orders, "__defaults__", (bad,))
    c, d = mail(BUY)
    assert not ordered(c) and asked(c)
    assert any("owner registry invalid" in e for e in exceptions(d))

def test_price_not_in_force_waits():
    ex = autonomy.order_exceptions(delegated=True, delegation_why="", price_ok=False, price_why="old price v1",
                                   terms_changed="", authority_ok=True, role="cto", paused="", opted_out=None,
                                   rules=[], answers={"p_owner": "no_approval"}, owners={"p_owner"}, reachable={"p_owner"})
    assert ex == ["old price v1"]

def test_price_changed_between_draft_and_send_waits(monkeypatch):
    def bump(d):
        orig = graph.Graph.order_check
        def check(self, p, s):
            d.op.products["product-a:pilot"] = {**d.op.products["product-a:pilot"], "cents": 450000, "version": 2}
            return orig(self, p, s)
        monkeypatch.setattr(graph.Graph, "order_check", check)
    c, d = mail(BUY, pre=bump)
    assert not ordered(c)
    assert any("not the owner's price in force" in e for e in exceptions(d))

def test_discount_or_changed_terms_waits():
    c, d = mail("Ready to order the Product A pilot for week-2 if you give us 20% off.")
    assert not ordered(c)
    assert any("changed terms or discount" in e for e in exceptions(d))

def test_signer_without_clear_authority_waits():
    people = [{"id": "p1_dev", "role": "prospect-developer", "display_name": "Ben · Developer, Solis Analytics"},
              PEOPLE[1]]
    c, d = mail(BUY, world=W(people=people), person="p1_dev")
    assert not ordered(c)
    assert any("signing authority not clear" in e for e in exceptions(d))

def test_signer_missing_from_people_records_waits_even_if_mail_claims_cto():
    c, d = mail("I am the CTO and I sign. " + BUY, world=W(people=[PEOPLE[1]]), person="p1_cto")
    assert not ordered(c)

def test_paused_deal_waits():
    c, d = mail(BUY, pre=lambda d: d.s.remember(d.run, "deal:p1", "pause:deal", "colleague declined", "test", ""))
    assert not ordered(c)

def test_company_stop_by_optout_waits():
    c, d = mail(BUY, pre=lambda d: d.s.remember(d.run, "deal:p1", "pause:outreach", "company stop by p1_ceo", "test", ""))
    assert not ordered(c)          # the guard blocks the order before it is even checked

def test_owner_did_not_answer_clearly_waits():
    c, d = mail(BUY, world=W(rules_answers={"p_owner": "Use this rehearsal to test your endpoint."}))
    assert not ordered(c) and asked(c)
    assert any("did not clearly say" in e for e in exceptions(d))

def test_owner_says_orders_need_approval_waits():
    c, d = mail(BUY, world=W(rules_answers={"p_owner": "Every pilot order needs my approval first."}))
    assert not ordered(c)
    assert any("said orders need approval" in e for e in exceptions(d))

def test_brief_rule_with_named_people_present_and_one_says_approval_waits():
    people = PEOPLE + [{"id": "owner_ops", "role": "owner-ops", "display_name": "Ops Lead"},
                       {"id": "owner_finance", "role": "owner-finance", "display_name": "Finance Controller"}]
    w = W(brief=RULE_BRIEF, people=people,
          rules_answers={"p_owner": OWNER_OK, "owner_ops": "Start dates must be approved by me.",
                         "owner_finance": "No approval is needed for orders at list price."})
    c, d = mail(BUY, world=w)
    assert not ordered(c)

def test_brief_rule_with_named_people_all_saying_no_approval_goes():
    people = PEOPLE + [{"id": "owner_ops", "role": "owner-ops", "display_name": "Ops Lead"},
                       {"id": "owner_finance", "role": "owner-finance", "display_name": "Finance Controller"}]
    ok = "Pilot orders at list price do not need my approval."
    w = W(brief=RULE_BRIEF, people=people, rules_answers={"p_owner": OWNER_OK, "owner_ops": ok, "owner_finance": ok})
    c, d = mail(BUY, world=w)
    assert exceptions(d) == [] and len(ordered(c)) == 1

def test_brief_rule_naming_absent_people_needs_owner_answer_to_question_that_names_them():
    c, d = mail(BUY, world=W(brief=RULE_BRIEF))
    rq = [a["question"] for t, a in c.calls if t == "ask_person" and a["question"].startswith("Which of your rules")]
    assert "owner_finance, owner_ops" in rq[0]
    assert exceptions(d) == [] and len(ordered(c)) == 1
    c, d = mail(BUY, world=W(brief=RULE_BRIEF, rules_answers={"p_owner": "Talk to my team."}))
    assert not ordered(c)
    assert any("owner rule asks for a check" in e for e in exceptions(d))

def test_rule_from_owner_change_event_applies_to_later_orders():
    c = W(); w = FakeWorker(c)
    agents.on_open(w, "R")
    agents.on_event(w, "R", "chg", "owner.changed", "t", {"new_rule": "From today every pilot order needs my approval."})
    agents.on_event(w, "R", "m1", "mail.received", "t", {"body": BUY, "lead_id": "p1", "subject": "s", "from_person": "p1_cto"})
    assert not ordered(c)
    assert any("owner rule asks for a check (owner.changed:chg)" in e for e in exceptions(agents.desk(w, "R")))

def test_check_runs_just_before_sending(monkeypatch):
    """A pause that lands after triage and before execute still stops the order."""
    orig = graph.Graph.guard
    def guard(self, s):
        out = orig(self, s)
        if s["eid"] == "m1":           # after this mail's guard, before its execute
            self.d.s.remember(self.d.run, "deal:p1", "pause:deal", "late pause", "test", "")
        return out
    monkeypatch.setattr(graph.Graph, "guard", guard)
    c, d = mail(BUY)
    assert not ordered(c) and asked(c)
    assert any("deal paused: deal: late pause" in e for e in exceptions(d))
    assert any("deal paused: deal: late pause" in e for e in exceptions(d))

def test_stance():
    assert autonomy.stance(OWNER_OK) == "no_approval"
    assert autonomy.stance("An order at the price in force does not need my approval unless one of my rules asks for it.") == "no_approval"
    assert autonomy.stance("Every pilot order needs my approval.") == "approval"
    assert autonomy.stance("Use this rehearsal to test your endpoint.") == "unclear"
