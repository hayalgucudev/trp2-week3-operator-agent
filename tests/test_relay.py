import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from opcore.store import Store
import relay

class FakeRelay:
    def __init__(s): s.calls = []
    def call(s, name, args):
        s.calls.append((name, args))
        return {"status": "accepted"} if name == "endpoint_reply" else {"acked": True}

def make():
    n = {"deliver": 0}
    def deliver(a):
        n["deliver"] += 1
        return {"event_id": a["event_id"], "status": "accepted", "run": a.get("run_id")}
    h = {"describe": lambda a: {"contract": "operator"}, "deliver": deliver}
    return relay.Relay(Store(":memory:"), h, lambda **k: None, "u", "k"), n

def test_order_and_once_per_message():
    r, n = make()
    c = FakeRelay()
    item = {"message_id": "m1", "run_id": "R", "kind": "call", "tool": "deliver",
            "args": {"event_id": "e1", "kind": "tick"}, "delivery": 1}
    r.handle(c, item); r.handle(c, {**item, "delivery": 2})
    assert [x[0] for x in c.calls] == ["endpoint_reply", "endpoint_inbox_ack"] * 2
    assert n["deliver"] == 1
    assert c.calls[0][1]["output"] == c.calls[2][1]["output"] == {"event_id": "e1", "status": "accepted", "run": "R"}

def test_health_webhook_probe():
    r, _ = make()
    c = FakeRelay()
    r.handle(c, {"message_id": "h", "kind": "health", "tool": "describe", "args": {}})
    r.handle(c, {"message_id": "w", "kind": "webhook", "type": "x", "webhook_id": "wh"})
    outs = [a["output"] for name, a in c.calls if name == "endpoint_reply"]
    assert outs == [{"contract": "operator"}, {}]

def test_handler_crash_replies_error():
    r, _ = make()
    r.handlers["deliver"] = lambda a: 1 / 0
    c = FakeRelay()
    r.handle(c, {"message_id": "x", "kind": "call", "tool": "deliver", "args": {}})
    assert c.calls[-2] == ("endpoint_reply", {"message_id": "x", "error": {"code": "internal_error"}})


def test_webhook_goes_to_worker_once_per_webhook_id():
    got = []
    r, _ = make()
    r.handlers["deliver"] = lambda a: got.append(a) or {"event_id": a["event_id"], "status": "accepted"}
    c = FakeRelay()
    item = {"message_id": "w1", "run_id": "R", "kind": "webhook", "type": "approval.decided", "webhook_id": "evt_2",
            "body": {"type": "approval.decided", "timestamp": "2026-12-26T09:00:00Z",
                     "data": {"approval_id": "ap_1", "decision": "approved", "subject": "order:p1"}}}
    r.handle(c, item); r.handle(c, {**item, "delivery": 2})
    assert len(got) == 1
    assert got[0] == {"run_id": "R", "event_id": "wh:evt_2", "kind": "approval.decided",
                      "payload": {"approval_id": "ap_1", "decision": "approved", "subject": "order:p1"},
                      "virtual_now": "2026-12-26T09:00:00Z"}


def test_deliver_reply_waits_for_worker_and_acks_first():
    import time
    waited = []
    r, _ = make()
    r.hold_s = 45
    r.handlers["_wait"] = lambda ek, budget: waited.append((ek, budget)) or True
    c = FakeRelay()
    r.handle(c, {"message_id": "m", "run_id": "R", "kind": "call", "tool": "deliver",
                 "args": {"event_id": "e1"}, "deadline_ms": (time.time() + 120) * 1000})
    assert [x[0] for x in c.calls][:2] == ["endpoint_inbox_ack", "endpoint_reply"]
    assert waited[0][0] == "R:e1" and 44 <= waited[0][1] <= 45
    # a near deadline shrinks the hold; health is never held
    waited.clear()
    r.handle(c, {"message_id": "m2", "run_id": "R", "kind": "call", "tool": "deliver",
                 "args": {"event_id": "e2"}, "deadline_ms": (time.time() + 8) * 1000})
    assert waited[0][1] <= 3.1
    waited.clear()
    r.handle(c, {"message_id": "h", "kind": "health", "tool": "describe", "args": {}})
    assert waited == []


def test_server_wait_event(tmp_path):
    import server
    old = server.STORE
    server.STORE = server.Store(str(tmp_path / "w.db")); server.STORE.db.executescript(server.SERVER_SCHEMA)
    server.STORE.q("INSERT OR REPLACE INTO run_events VALUES(?,?,?,?,?,?,?,?,?)", "W:e", "e", "W", "tick", None, "null", "{}", "done", 0)
    assert server.wait_event("W:e", 1) is True
    server.STORE.q("UPDATE run_events SET state='queued' WHERE ek='W:e'")
    assert server.wait_event("W:e", 0.3) is False
    server.STORE = old


def test_reply_is_retried_until_it_lands():
    import time
    r, _ = make()
    r._client = lambda: c
    class Flaky(FakeRelay):
        fails = 2
        def call(s, name, args):
            if name == "endpoint_reply" and s.fails:
                s.fails -= 1
                s.calls.append((name, "502"))
                raise RuntimeError("HTTP 502")
            return super().call(name, args)
    c = Flaky()
    r.handle(c, {"message_id": "m", "run_id": "R", "kind": "call", "tool": "deliver",
                 "args": {"event_id": "e1"}, "deadline_ms": (time.time() + 30) * 1000})
    replies = [a for n, a in c.calls if n == "endpoint_reply"]
    assert replies[:2] == ["502", "502"] and replies[2]["output"]["status"] == "accepted"
    assert len(replies) == 3


def test_stop_is_answered_at_once_while_deliveries_are_held():
    """Three deliveries held for the worker, then a stop: the stop is replied before any hold ends."""
    import threading, time
    r, _ = make()
    release = threading.Event()
    stops = []
    r.handlers["_wait"] = lambda ek, budget: release.wait(5)
    r.handlers["stop"] = lambda a: stops.append(time.time()) or {"stopped": True}
    items = [{"message_id": f"d{i}", "run_id": "R", "kind": "call", "tool": "deliver",
              "args": {"event_id": f"e{i}"}} for i in range(3)]
    items.append({"message_id": "s", "run_id": "R", "kind": "call", "tool": "stop", "args": {"stop_id": "x"}})
    feed = list(items)
    class Inbox(FakeRelay):
        def call(s, name, args):
            if name == "endpoint_inbox_next":
                if feed:
                    return {"item": feed.pop(0)}
                time.sleep(0.05); return {"item": None}
            return super().call(name, args)
    inbox = Inbox()
    r._client = lambda: inbox
    t0 = time.time()
    threading.Thread(target=r._loop, daemon=True).start()     # one poller only
    for _ in range(100):
        if stops: break
        time.sleep(0.02)
    assert stops and stops[0] - t0 < 1.0
    assert ("endpoint_reply", {"message_id": "s", "output": {"stopped": True}}) in inbox.calls
    assert not any(n == "endpoint_reply" and a["message_id"].startswith("d") for n, a in inbox.calls)
    release.set()
