"""Exactly once: write 'pending' before acting; after a failure, check before retrying."""
import json, time
from . import policy

UNCHECKABLE = object()   # lookup(action) returns this when the world cannot say whether it was sent

def approved_keys(store, run_id):
    return {k for (k,) in store.q("SELECT key FROM approvals WHERE run_id=? AND decision='approved'", run_id)}

def perform(store, run_id, action, do, lookup=None, products=policy.PRODUCTS):
    """do(action) sends it. lookup(action) returns the existing result, None if absent.
    Returns the state: done, waiting, refused or unknown."""
    key = f"{run_id}:{action['key']}"
    with store.lock:
        row = store.q("SELECT state FROM actions WHERE key=?", key)
        if row and row[0][0] == "done":
            return "done"
        if key in store.inflight:         # another thread is sending it right now
            return "unknown"
        tier, rule = policy.check(store, run_id, action, products, approved_keys(store, run_id))
        store.trace(run_id, action=action["key"], tier=tier, rule=rule)
        if tier != "act":
            state = "waiting" if tier == "wait" else "refused"
            if not row:
                store.q("INSERT INTO actions VALUES(?,?,?,?,?,?,?,?)", key, run_id, action["kind"],
                        action.get("prospect"), json.dumps(action), state, rule, time.time())
            return state
        if row and row[0][0] in ("pending", "unknown"):
            if lookup is None:
                return "unknown"          # never resend blind
            found = lookup(action)
            if found is UNCHECKABLE:
                return "unknown"          # cannot check, so never resend: a duplicate is worse
            if found is not None:
                _set(store, key, "done", found)
                return "done"
        store.q("INSERT OR REPLACE INTO actions VALUES(?,?,?,?,?,?,?,?)", key, run_id, action["kind"],
                action.get("prospect"), json.dumps(action), "pending", None, time.time())
        store.inflight.add(key)
    try:
        return _send(store, run_id, key, action, do)
    finally:
        store.inflight.discard(key)

def _send(store, run_id, key, action, do):
    if store.is_stopped(run_id):          # stop may arrive between check and send
        _set(store, key, "refused", "stopped")
        return "refused"
    try:
        result = do(action)
    except Exception as e:                # outcome unknown, not failed
        if getattr(e, "definitive", False):   # the world said no: it did not happen
            _set(store, key, "rejected", repr(e))
            return "rejected"
        _set(store, key, "unknown", repr(e))
        return "unknown"
    _set(store, key, "done", result)
    return "done"

def _set(store, key, state, result):
    store.q("UPDATE actions SET state=?, result=? WHERE key=?", state, json.dumps(result, default=str), key)
