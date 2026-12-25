"""Small control gaps: forget one entry, the act-and-tell tier, registry tiers, and a kill switch only
an owner can release."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agents, graph
from opcore.store import Store
from opcore import autonomy
from test_market import run, P1, tools
import importlib.util
_spec = importlib.util.spec_from_file_location("killswitch", Path(__file__).resolve().parent.parent / "tools" / "killswitch.py")
ks = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(ks)

def posts(c): return [a["text"] for t, a in c.calls if t == "teamchat_post"]

def test_forget_one_entry_keeps_the_rest_and_blanks_every_version():
    s = Store(":memory:")
    s.remember("R", "p1|p1_cto", "budget", "USD 4000", "mail:m1", "d1")
    s.remember("R", "p1|p1_cto", "budget", "USD 5000", "mail:m2", "d2")      # replaces the first
    s.remember("R", "p1|p1_cto", "need", "clear the backlog", "mail:m1", "d1")
    s.forget("R", "p1|p1_cto", "budget", why="prospect asked")
    assert set(s.recall("R", "p1|p1_cto")) == {"need"}
    assert s.q("SELECT COUNT(*) FROM memory WHERE name='budget' AND value<>'null'")[0][0] == 0
    assert s.q("SELECT COUNT(*) FROM memory WHERE name='budget' AND forgotten=1")[0][0] == 2   # tombstones
    assert any("forgotten" in d for (d,) in s.q("SELECT data FROM traces"))

def test_replaced_entry_keeps_history_with_replaced_by():
    s = Store(":memory:")
    s.remember("R", "owner", "price", 4000, "brief", "d1")
    s.remember("R", "owner", "price", 4500, "owner.changed:c1", "d4")
    rows = s.q("SELECT value, source, replaced_by FROM memory WHERE name='price' ORDER BY id")
    assert rows[0][2] == 2 and rows[1][2] is None and s.recall("R", "owner")["price"]["value"] == 4500

def test_act_and_tell_books_the_call_and_tells_the_owner_once():
    c, w = run([P1, P1])                       # the duplicate event must not tell twice
    told = [t for t in posts(c) if t.startswith("Done without asking")]
    assert len(told) == 1 and "booked call" in told[0]

def test_registry_tier_wait_holds_an_action_the_policy_would_allow(monkeypatch):
    rec = agents.AGENTS_CFG["agents"]["conversation"]["record"]
    tools_ = [dict(t, tier="wait") if t["action"] == "send_email" else t for t in rec["tools"]]
    monkeypatch.setitem(rec, "tools", tools_)
    c, w = run([("q", "mail.received", {"body": "Do you support air-gapped on-prem?", "lead_id": "p3",
                                         "from_person": "p3_sec", "subject": "x"})])
    assert not [a for t, a in c.calls if t == "world_channel_send" and a["idempotency_key"] == "reply:q"]
    assert any(t == "teamchat_request_approval" for t in tools(c))

def test_registry_without_the_tool_refuses(monkeypatch):
    rec = agents.AGENTS_CFG["agents"]["delivery"]["record"]
    monkeypatch.setitem(rec, "tools", [t for t in rec["tools"] if t["action"] != "book_call"])
    c, w = run([P1])
    assert "calendar_book_call" not in tools(c)

def test_kill_switch_stops_every_run_and_only_an_owner_releases_it():
    s = Store(":memory:")
    owners = autonomy.load_owners()
    s.kill("remetula", "pause everything")
    assert s.is_stopped("run-a") and s.is_stopped("run-b")
    assert s.release("outreach", owners) is False and s.killed()          # an agent id is not an owner
    assert s.release("remetula", owners) is True and not s.killed()
    assert not s.is_stopped("run-a")

def test_kill_switch_blocks_sends_in_a_live_run():
    c, w = run([])
    w.store.kill("remetula", "test")
    agents.on_event(w, "R", "m1", "mail.received", "t", {"body": "Do you support air-gapped on-prem?",
                                                          "lead_id": "p3", "from_person": "p3_sec", "subject": "x"})
    assert not [a for t, a in c.calls if t == "world_channel_send" and a["idempotency_key"] == "reply:m1"]

def test_killswitch_cli_refuses_non_owner(tmp_path):
    db = str(tmp_path / "k.db")
    assert ks.main(["on", "--by", "remetula", "--db", db]) == 0
    assert ks.main(["off", "--by", "someone", "--db", db]) == 1 and Store(db).killed()
    assert ks.main(["off", "--by", "remetula", "--db", db]) == 0 and not Store(db).killed()
