"""World adapter built from the real market-week tools/list (traces/world_tools_<run>.json).

Every write carries idempotency_key = the action's stable key. Every call is timed and traced.
Responses look like {"ok": bool, "data": {...}, "error": ...}; ok false raises WorldError, which the
ledger records as an unknown outcome (looked up before any resend, never resent blind)."""
import json, time
from opcore.operator import World
from opcore import ledger

class WorldError(Exception):
    pass

class WorldRejected(WorldError):
    """The world answered a write with status 'error' (e.g. price_below_policy, invalid_stage_transition).
    Definitive: the write did not happen, so the ledger records 'rejected', never 'done'."""
    definitive = True

def find_key(obj, name):
    """First value of field `name` anywhere in a nested answer."""
    if isinstance(obj, dict):
        if name in obj:
            return obj[name]
        obj = list(obj.values())
    if isinstance(obj, list):
        for v in obj:
            r = find_key(v, name)
            if r is not None:
                return r
    return None

def body(res):
    """The tool's own answer: data.response for CRM-style tools, else data (channel tools)."""
    d = res.get("data", res) if isinstance(res, dict) else res
    return d.get("response", d) if isinstance(d, dict) else d

class MarketWorld(World):
    def __init__(self, client, store, run_id, trace):
        self.c, self.s, self.run, self.trace = client, store, run_id, trace
        self.owner_channel = None
        self.channels = {}          # person_id -> {"id", "handle"} (email)

    ASK_TIMEOUT_S = 120

    def slow(self):
        """A second session with a long read timeout, for ask_person (persona replies took 30-31 s in
        runs 01a2b054 and 01a2b061, past the 30 s default, so every discovery answer was lost)."""
        if getattr(self, "_slow", None) is None:
            import worldclient
            c = self.c
            self._slow = worldclient.Client(c.url, c._token, timeout=self.ASK_TIMEOUT_S) \
                if isinstance(c, worldclient.Client) else c
        return self._slow

    def ask(self, persona_id, question):
        t = time.time()
        try:
            res = self.slow().call("ask_person", {"persona_id": persona_id, "question": question})
        except Exception as e:
            self.trace(world_call="ask_person", ms=int((time.time() - t) * 1000), error=str(e)[:300], key=None)
            raise
        self.trace(world_call="ask_person", ms=int((time.time() - t) * 1000), ok=True, key=None)
        return res

    # ---------------------------------------------------------------- raw calls
    UNAVAILABLE_WAITS = (2, 5)     # seconds between tries when the world answers 503 / status unavailable

    @staticmethod
    def unavailable(res):
        """The world's own outage answer: ok:true, data.status 'unavailable', response
        {error: service_unavailable, status: 503} (graded run 01a2b126, seq 145-148)."""
        d = res.get("data") if isinstance(res, dict) else None
        if not isinstance(d, dict):
            return False
        r = d.get("response") if isinstance(d.get("response"), dict) else {}
        return d.get("status") == "unavailable" or r.get("status") == 503 or r.get("error") == "service_unavailable"

    def call(self, tool, args, write=False):
        """One world call. A 503 answer is retried with the same arguments (writes carry their
        idempotency_key, so a retry can never apply twice); if it stays unavailable it raises WorldError,
        which the ledger records as unknown, never as done."""
        for i, wait in enumerate((0,) + tuple(self.UNAVAILABLE_WAITS)):
            if wait:
                time.sleep(wait)
            res = self.call_once(tool, args, write)
            if not self.unavailable(res):
                return res
            self.trace(world_unavailable=tool, attempt=i + 1, key=args.get("idempotency_key"))
        raise WorldError(f"{tool}: service_unavailable after {len(self.UNAVAILABLE_WAITS) + 1} tries")

    def call_once(self, tool, args, write=False):
        t = time.time()
        try:
            res = self.c.call(tool, args)
        except Exception as e:
            self.trace(world_call=tool, ms=int((time.time() - t) * 1000), error=str(e)[:300],
                       key=args.get("idempotency_key"))
            raise
        ms = int((time.time() - t) * 1000)
        ok = res.get("ok", True) if isinstance(res, dict) else True
        self.trace(world_call=tool, ms=ms, ok=ok, key=args.get("idempotency_key"),
                   replayed=find_key(res, "replayed"),
                   error=(res.get("error") if isinstance(res, dict) else None))
        if not ok:
            raise WorldError(f"{tool}: {json.dumps(res.get('error'))[:300]}")
        d = res.get("data") if isinstance(res, dict) else None
        if write and isinstance(d, dict) and d.get("status") == "error":
            # run 01a2b0a7: crm_submit_delivery_order answered ok:true, status:error, price_below_policy,
            # and the ledger recorded the order as done
            err = find_key(d.get("response"), "error") or d.get("error") or "error"
            self.trace(world_rejected=tool, error=str(err)[:200], key=args.get("idempotency_key"))
            raise WorldRejected(f"{tool}: {err}")
        return res

    def load_channels(self):
        ch = find_key(self.call("world_channel_list", {}), "channels") or []
        for x in ch:
            owner = x.get("owner") or ""
            if owner.startswith("person:") and x.get("kind") == "comms/email":
                self.channels[owner[7:]] = {"id": x["id"], "handle": x.get("handle")}
            if x.get("kind") == "comms/slack" and owner.startswith("person:") and self.owner_channel is None:
                self.owner_channel = x.get("handle") or x["id"]
        return ch

    # ---------------------------------------------------------------- World API
    def send(self, action):
        kind = action["kind"]
        if kind in ("reply", "quote"):
            ch = self.channels.get(action["prospect"])
            if not ch:
                raise WorldError(f"no email channel for {action['prospect']}")
            args = {"channel_id": ch["id"], "format": "text", "to": ch["handle"],
                    "payload": {"subject": action.get("subject") or "Re: your message", "body": action["text"]},
                    "idempotency_key": action["key"]}
            if action.get("evidence_refs"):
                args["evidence_refs"] = action["evidence_refs"]
            return self.call("world_channel_send", args, write=True)
        if kind == "crm":
            return self.call(action["tool"], {**action["args"], "idempotency_key": action["key"]}, write=True)
        raise WorldError(f"unknown action kind {kind}")

    def find_sent(self, action):
        """No world tool can look a send up by its key. Checked in practice run 01a2ae80: after a real
        world_channel_send, view.actions stayed [] and the view transcript carries no parameters.
        So this returns None: the ledger keeps the outcome 'unknown' and never resends blind."""
        if action.get("kind") == "crm":
            # CRM writes are deduped by the world on idempotency_key (answers carry 'replayed'; seen in
            # run 01a2aea2: a retried crm_record_opt_out answered replayed:false, so the first try never landed).
            # Returning None lets the ledger resend with the same key, which the world applies at most once.
            self.trace(find_sent="crm write: resend with same idempotency_key (world dedupes)", key=action["key"])
            return None
        self.trace(find_sent="no world lookup for mail; outcome stays unknown, not resent", key=action["key"])
        return ledger.UNCHECKABLE

    def order(self, action):
        args = {"order_id": action["order_id"], "lead_id": action["lead_id"], "product_id": action["product_id"],
                "client_name": action["client_name"], "request_text": action["text"][:2000],
                "start_week": action["start_week"], "price_cents": action["price_cents"],
                "idempotency_key": action["key"]}
        if action.get("approval_id"):
            args["approval_id"] = action["approval_id"]
        return self.call("crm_submit_delivery_order", args, write=True)

    def find_order(self, action):
        try:
            res = self.call("crm_get_delivery_order", {"order_id": action["order_id"]})
        except WorldError:
            return None
        got = find_key(body(res), "order_id")
        return res if got == action["order_id"] else None

    def ask_owner(self, action, rule):
        """Approval request carrying the action key as subject, so approval.decided maps back."""
        amount = int(action.get("price_cents") or action.get("cents") or 0)
        res = self.call("teamchat_request_approval", {
            "channel": self.owner_channel or "owner", "subject": action["key"][:200], "amount": amount,
            "reason": f"{rule}. Prospect {action.get('prospect')}: {action.get('summary') or action.get('text', '')}"[:2000],
            "idempotency_key": "ask:" + action["key"]}, write=True)
        aid = find_key(body(res), "approval_id") or find_key(body(res), "id")
        if aid:
            self.s.q("INSERT OR REPLACE INTO approval_map VALUES(?,?,?)", self.run, str(aid), action["key"])
        return res
