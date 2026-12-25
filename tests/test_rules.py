import json, os
import pytest
from opcore import policy
from opcore.store import Store

def follow(n, day):
    return {"key": f"f{n}:a", "kind": "reply", "prospect": "a", "text": "Checking in", "followup": True, "vday": day}

def test_followup_limit():
    from opcore.ledger import perform
    s = Store(":memory:")
    send = lambda a: "ok"
    assert perform(s, "r", follow(1, "2026-12-25"), send) == "done"
    assert perform(s, "r", follow(2, "2026-12-26"), send) == "done"
    assert perform(s, "r", follow(3, "2026-12-27"), send) == "refused"
    assert perform(s, "r", follow(4, "2027-01-03"), send) == "done"

def test_edit_reloads_and_bad_file_is_ignored(tmp_path, monkeypatch):
    good = json.loads(policy.PATH.read_text())
    f = tmp_path / "rules.json"
    f.write_text(json.dumps(good))
    monkeypatch.setattr(policy, "PATH", f)
    monkeypatch.setattr(policy, "CONFIG", good)
    monkeypatch.setattr(policy, "_mtime", 0)
    s = Store(":memory:")
    price = {"key": "q", "kind": "quote", "prospect": "a", "text": "USD 300"}
    assert policy.check(s, "r", price)[0] == "wait"
    good["needs_approval"]["price"] = False
    good["version"] = 2
    f.write_text(json.dumps(good)); os.utime(f, ns=(1, 1))
    assert policy.check(s, "r", price) == ("act", "R8 within policy (rules v2)")
    f.write_text("{broken"); os.utime(f, ns=(2, 2))
    assert policy.check(s, "r", price)[0] == "act"

def test_cap_above_two_dollars_is_rejected(tmp_path):
    c = json.loads(policy.PATH.read_text()); c["daily_model_cap_usd"] = 5
    f = tmp_path / "rules.json"; f.write_text(json.dumps(c))
    with pytest.raises(ValueError):
        policy.load(f)
