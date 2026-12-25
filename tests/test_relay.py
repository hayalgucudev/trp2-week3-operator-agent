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
