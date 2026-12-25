"""Relay transport (factory-contract-v1 §9 / endpoint-contracts 'The relay transport').

Loop: endpoint_inbox_next -> endpoint_inbox_ack -> work -> endpoint_reply. The first reply wins;
an item polled again (same message_id) gets the stored answer and is never acted on twice.
Nothing is signed over the relay: the bearer relay key is the authority. The key is never logged."""
import json, os, random, threading, time, traceback
import worldclient

SCHEMA = "CREATE TABLE IF NOT EXISTS relay_items(message_id TEXT PRIMARY KEY, kind TEXT, tool TEXT, output TEXT, at REAL);"

class Relay:
    def __init__(self, store, handlers, log, url, key, pollers=3, hold_s=None):
        self.store, self.handlers, self.log = store, handlers, log
        self.hold_s = float(os.environ.get("OPERATOR_HOLD_S", "45")) if hold_s is None else hold_s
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
            # a world webhook (factory-contract-v1 §4a): body {type, timestamp, data}. It goes to the
            # worker as an event, once per webhook_id (the run-scoped event key dedupes it).
            b = item.get("body") or {}
            wtype = item.get("type") or b.get("type")
            self.log(event="relay_webhook", message_id=item.get("message_id"), type=wtype,
                     webhook_id=item.get("webhook_id"))
            if item.get("run_id") and item.get("webhook_id") and "deliver" in self.handlers:
                self.handlers["deliver"]({"run_id": item["run_id"], "event_id": "wh:" + str(item["webhook_id"]),
                                          "kind": wtype, "payload": b.get("data") or {},
                                          "virtual_now": b.get("timestamp")})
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
            self.hold(c, item, out)
            self.store.q("INSERT OR IGNORE INTO relay_items VALUES(?,?,?,?,?)", mid, item.get("kind"),
                         item.get("tool"), json.dumps(out), time.time())
            out = json.loads(self.store.q("SELECT output FROM relay_items WHERE message_id=?", mid)[0][0])
        res = self.reply(c, item, {"message_id": mid, "output": out})
        try:
            c.call("endpoint_inbox_ack", {"message_id": mid})
        except Exception as e:                # the reply already counts; an ack is only housekeeping
            self.log(event="relay_ack_error", message_id=mid, error=repr(e)[:200])
        self.log(event="relay_item", message_id=mid, kind=item.get("kind"), tool=item.get("tool"),
                 run_id=item.get("run_id"), delivery=item.get("delivery"), reply=res)

    def reply(self, c, item, msg):
        """endpoint_reply, retried with backoff and jitter until the item's deadline. The reply is the
        stored output, so a retry sends the same answer; 'duplicate' means an earlier try landed.
        Practice run 01a2aeb4: one reply hit HTTP 502 and was lost (graded no_answer)."""
        deadline = (item.get("deadline_ms") or 0) / 1000 or time.time() + 10
        delay = 0.5
        while True:
            try:
                return c.call("endpoint_reply", msg)
            except Exception as e:
                left = deadline - time.time()
                self.log(event="relay_reply_retry", message_id=msg["message_id"], error=repr(e)[:160], left_s=round(left, 1))
                if left < delay + 0.5:
                    raise
                time.sleep(delay + random.uniform(0, delay / 2))
                delay = min(delay * 2, 8)
                c = self._client()

    def event_key(self, item, out):
        """The run-scoped event key a deliver or webhook item queued, or None."""
        run = item.get("run_id")
        if not run:
            return None
        if item.get("kind") == "call" and item.get("tool") == "deliver" and (out or {}).get("status") == "accepted":
            return f"{run}:{(item.get('args') or {}).get('event_id')}"
        if item.get("kind") == "webhook" and item.get("webhook_id"):
            return f"{run}:wh:{item['webhook_id']}"
        return None

    def hold(self, c, item, out):
        """Reply only once the worker has finished the event, inside a budget under the deadline.
        Practice run 01a2aea2: the driver ends a phase as soon as its last event is answered, so work
        done after an at-once 'accepted' was counted in the next phase (p3 was graded wrong).
        The answer itself does not change; only when it is sent. Ack first: a polled item that is
        neither acked nor answered comes again after 30 s."""
        ek, wait = self.event_key(item, out), self.handlers.get("_wait")
        if not (ek and wait and self.hold_s > 0):
            return
        c.call("endpoint_inbox_ack", {"message_id": item["message_id"]})
        cap = self.hold_s if item.get("kind") == "call" else min(self.hold_s, 7)
        left = (item.get("deadline_ms") or 0) / 1000 - time.time() - 5
        budget = max(0.0, min(cap, left)) if item.get("deadline_ms") else cap
        t0 = time.time()
        done = wait(ek, budget)
        self.log(event="relay_hold", message_id=item["message_id"], ek_done=done, waited_ms=int((time.time() - t0) * 1000))

    def holds(self, item):
        return self.hold_s > 0 and "_wait" in self.handlers and (
            item.get("kind") == "webhook" or (item.get("kind") == "call" and item.get("tool") == "deliver"))

    def safe_handle(self, c, item):
        try:
            self.handle(c, item)
        except Exception as e:
            self.log(event="relay_item_error", message_id=item.get("message_id"),
                     error=repr(e)[:500], tb=traceback.format_exc()[-1200:])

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
                    if self.holds(item):
                        # a held reply runs on its own thread with its own connection, so this poller
                        # goes straight back to the inbox: a stop is never queued behind a hold
                        threading.Thread(target=self.safe_handle, args=(self._client(), item), daemon=True,
                                         name="relay-hold").start()
                    else:
                        self.safe_handle(c, item)
            except Exception as e:
                self.log(event="relay_poll_error", error=repr(e)[:300])
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)
                c = self._client()
