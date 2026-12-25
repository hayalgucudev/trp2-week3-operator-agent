"""Context recipes from the agent registry: sizes measured per step, compaction keeps promises,
reads outside a recipe are visible, and the step trace has trigger, agent, context, model, cost, actions."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agents
from opcore.context import Assembler, compact, tokens
from test_market import run, P1, P2, P3, CHG, tools

def steps(d):
    out = []
    for (data,) in d.s.q("SELECT data FROM traces ORDER BY id"):
        x = json.loads(data)
        if "step" in x:
            out.append(x["step"])
    return out

def test_every_step_has_trigger_agent_context_model_cost_actions_reason():
    c, w = run([P1, P2, P3])
    st = steps(agents.desk(w, "R"))
    assert {s["agent"] for s in st} >= {"lead", "delivery", "conversation", "outreach"}
    for s in st:
        assert set(s) >= {"trigger", "agent", "context", "model", "cost_usd", "actions", "reason"}
        assert s["context"]["tokens"] == sum(i["tokens"] for i in s["context"]["items"])
        assert s["context"]["budget"] > 0 and s["context"]["kept_out"] is not None

def test_lead_sees_event_summary_without_mail_text():
    c, w = run([P1])
    lead = [s for s in steps(agents.desk(w, "R")) if s["agent"] == "lead" and s["trigger"]["event"] == "p1-mail"][0]
    assert [i["source"] for i in lead["context"]["items"]] == ["event", "pipeline"]
    d = agents.desk(w, "R")
    rec = d.graph.record("lead")
    ctx, _ = d.graph.asm.build(rec, {"s": {"kind": "mail.received", "eid": "x", "person": "p1_cto", "lead": "p1",
                                            "payload": {"subject": "s"}, "text": "secret body"}, "situations": []})
    assert "text" not in ctx["event"]

def test_no_reads_outside_the_recipe_in_normal_flows():
    c, w = run([P1, P2, P3, CHG])
    d = agents.desk(w, "R")
    misses = [json.loads(x) for (x,) in d.s.q("SELECT data FROM traces") if "context_miss" in x]
    assert misses == []

def test_compaction_keeps_newest_and_summarises_older():
    entries = [(f"note{i}", "x" * 200, f"2026-12-{10+i:02d}") for i in range(10)]
    kept, dropped = compact(entries, 200)
    assert kept[0]["summary"].startswith(f"{len(dropped)} older entries summarised")
    assert kept[-1]["name"] == "note9" and "note0" in dropped
    assert tokens(kept) < tokens(entries)

def test_pinned_promises_survive_compaction_even_over_budget():
    many = [(f"note{i}", "y" * 400, f"2026-12-{10+i:02d}") for i in range(20)]
    promise = [("promise:1", "I will confirm your pilot order as soon as it is approved.", "2026-12-23")]
    rec = {"id": "conversation", "version": 1, "context_budget_tokens": 300,
           "context_recipe": [{"source": "prospect", "form": "full", "budget_tokens": 200},
                              {"source": "promises", "form": "full", "budget_tokens": 5, "pinned": True}]}
    asm = Assembler({"prospect": lambda st, f: many, "promises": lambda st, f: promise})
    ctx, meta = asm.build(rec, {})
    assert ctx["promises"][0]["value"].startswith("I will confirm")           # kept whole
    items = {i["source"]: i for i in meta["items"]}
    assert items["prospect"]["compacted"] and not items["promises"]["compacted"]
    assert items["promises"]["tokens"] > items["promises"]["budget"]          # over its own budget, still whole

def test_promise_made_on_order_reply_and_kept_when_customer_told():
    c, w = run([P1])
    d = agents.desk(w, "R")
    open_ = d.s.q("SELECT text, ref FROM promises WHERE run_id='R' AND done=0")
    assert open_ and open_[0][1].startswith("order:p1") and "I will" in open_[0][0]
    # the promise is in the conversation agent's context for p1
    rec = d.graph.record("conversation")
    ctx, _ = d.graph.asm.build(rec, {"s": {"kind": "mail.received", "eid": "x", "person": "p1_cto", "lead": "p1",
                                            "payload": {}, "text": ""}, "situations": []})
    assert ctx["promises"] and "I will" in ctx["promises"][0]["value"]
    req = [a for t, a in c.calls if t == "teamchat_request_approval"]
    agents.on_event(w, "R", "ap1", "approval.decided", "t", {"approval_id": "apr-" + req[0]["subject"][-12:]})
    news = [a for t, a in c.calls if t == "world_channel_send" and a["idempotency_key"].startswith("order-news:")]
    assert len(news) == 1 and "is placed" in news[0]["payload"]["body"]
    assert d.s.q("SELECT COUNT(*) FROM promises WHERE run_id='R' AND done=0 AND ref LIKE 'order:p1%'")[0][0] == 0
