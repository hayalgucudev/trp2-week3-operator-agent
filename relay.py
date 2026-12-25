"""Relay transport (factory-contract-v1 §9 / endpoint-contracts 'The relay transport').

Loop: endpoint_inbox_next -> endpoint_inbox_ack -> work -> endpoint_reply. The first reply wins;
an item polled again (same message_id) gets the stored answer and is never acted on twice.
Nothing is signed over the relay: the bearer relay key is the authority. The key is never logged."""
import json, os, threading, time, traceback
import worldclient

SCHEMA = "CREATE TABLE IF NOT EXISTS relay_items(message_id TEXT PRIMARY KEY, kind TEXT, tool TEXT, output TEXT, at REAL);"

class Relay:
    def __init__(self, store, handlers, log, url, key, pollers=3):
        self.store, self.handlers, self.log = store, handlers, log
        self.url, self._key, self.pollers = url, key, pollers
        store.db.executescript(SCHEMA)
        self.last_ok = None

    def _client(self):
        return worldclient.Client(self.url, self._key, timeout=40)

    def start(self):
        for i in range(self.pollers):
            threading.Thread(target=self._loop, daemon=True, name=f"relay-{i}").start()

    def answer(self, item):
        """The reply output for one item (pure: no relay I/O)."""
        kind = item.get("kind")
        if kind == "health":
            return self.handlers[item.get("tool") or "describe"](item.get("args") or {})
        if kind == "call":
            args = dict(item.get("args") or {})
            if item.get("run_id") and item.get("tool") in ("deliver", "status", "stop"):
                args.setdefault("run_id", item["run_id"])
            fn = self.handlers.get(item.get("tool"))
            if fn is None:
                return {"error": "unknown_tool"}
            return fn(args)
        if kind == "webhook":
            self.log(event="relay_webhook", message_id=item.get("message_id"), type=item.get("type"),
                     webhook_id=item.get("webhook_id"))
            return {}
        if kind == "probe":
            return {"status": 404, "body": {"error": "no http surface"}}
        return {}

    def handle(self, c, item):
        mid = item["message_id"]      # reply first, ack after: one round trip inside the deadline
        with self.store.lock:
            row = self.store.q("SELECT output FROM relay_items WHERE message_id=?", mid)
        if row:
            out = json.loads(row[0][0])
        else:
            try:
                out = self.answer(item)
            except Exception as e:
                self.log(event="relay_handler_error", message_id=mid, tool=item.get("tool"), error=repr(e)[:300])
                c.call("endpoint_reply", {"message_id": mid, "error": {"code": "internal_error"}})
                return c.call("endpoint_inbox_ack", {"message_id": mid})
            self.store.q("INSERT OR IGNORE INTO relay_items VALUES(?,?,?,?,?)", mid, item.get("kind"),
                         item.get("tool"), json.dumps(out), time.time())
            out = json.loads(self.store.q("SELECT output FROM relay_items WHERE message_id=?", mid)[0][0])
        res = c.call("endpoint_reply", {"message_id": mid, "output": out})
        c.call("endpoint_inbox_ack", {"message_id": mid})
        self.log(event="relay_item", message_id=mid, kind=item.get("kind"), tool=item.get("tool"),
                 run_id=item.get("run_id"), delivery=item.get("delivery"), reply=res)

    def _loop(self):
        c, backoff = self._client(), 1
        while True:
            try:
                res = c.call("endpoint_inbox_next", {"wait_s": 20}) or {}
                self.last_ok, backoff = time.time(), 1
                item = res.get("item") if isinstance(res, dict) else None
                if item:
                    self.log(event="relay_got", message_id=item.get("message_id"), kind=item.get("kind"),
                             tool=item.get("tool"), deadline=item.get("deadline"), sent_at=item.get("sent_at"))
                    try:
                        self.handle(c, item)
                    except Exception as e:
                        self.log(event="relay_item_error", message_id=item.get("message_id"),
                                 error=repr(e)[:500], tb=traceback.format_exc()[-1200:])
            except Exception as e:
                self.log(event="relay_poll_error", error=repr(e)[:300])
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)
                c = self._client()
