"""operator@1.0.0 endpoint: MCP over streamable HTTP at POST /mcp (stdlib only).

Rebuilt on 2026-12-25 from the contract in the hand-over notes (the old server was not on this
computer). Secrets come from .env and are never printed or logged; neither is the world token.
"""
import base64, hashlib, hmac, json, os, queue, threading, time, traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent

def load_env(path=ROOT / ".env"):
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
load_env()

from opcore.store import Store          # noqa: E402  (after .env, so rules/model see it)
import worldclient, runtime             # noqa: E402

NAME, VERSION = "rahmet-operator-agent", "0.2.0"
PORT = int(os.environ.get("OPERATOR_PORT", "8787"))
TOL_S = 300
STORE = Store(str(ROOT / "operator.db"))
SERVER_SCHEMA = """
CREATE TABLE IF NOT EXISTS webhooks(id TEXT PRIMARY KEY, response TEXT, at REAL);
CREATE TABLE IF NOT EXISTS sessions(run_id TEXT PRIMARY KEY, args TEXT, answer TEXT, at REAL);
CREATE TABLE IF NOT EXISTS world(run_id TEXT PRIMARY KEY, mcp_url TEXT, token TEXT, expires_at TEXT);
-- ids repeat across runs of one scenario: every key is scoped by run_id
CREATE TABLE IF NOT EXISTS run_events(ek TEXT PRIMARY KEY, event_id TEXT, run_id TEXT, kind TEXT, virtual_now TEXT,
  payload TEXT, answer TEXT, state TEXT, at REAL);
CREATE TABLE IF NOT EXISTS run_stops(sk TEXT PRIMARY KEY, stop_id TEXT, run_id TEXT, answer TEXT, at REAL);
"""
STORE.db.executescript(SERVER_SCHEMA)
LOG = ROOT / "traces" / "server.jsonl"
LOG.parent.mkdir(exist_ok=True)

def log(**data):
    data["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(data, default=str) + "\n")

# ---------------------------------------------------------------- signatures
def secret_key():
    s = os.environ.get("OPERATOR_WEBHOOK_SECRET", "")
    if not s:                                # filled in after start: re-read .env, never print it
        os.environ.pop("OPERATOR_WEBHOOK_SECRET", None)
        load_env()
        s = os.environ.get("OPERATOR_WEBHOOK_SECRET", "")
    if not s:
        return None
    s = s[len("whsec_"):] if s.startswith("whsec_") else s
    return base64.b64decode(s)

def verify(headers, body):
    """Standard Webhooks v1. Returns None if valid, else a reason (never the secret)."""
    key = secret_key()
    if key is None:
        return "no_secret_configured"
    wid, ts, sig = (headers.get("webhook-id"), headers.get("webhook-timestamp"),
                    headers.get("webhook-signature"))
    if not (wid and ts and sig):
        return "missing_headers"
    try:
        if abs(time.time() - int(ts)) > TOL_S:
            return "timestamp_out_of_range"
    except ValueError:
        return "bad_timestamp"
    want = base64.b64encode(hmac.new(key, f"{wid}.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
    for part in sig.split():
        v, _, given = part.partition(",")
        if v == "v1" and hmac.compare_digest(given, want):
            return None
    return "bad_signature"

# ---------------------------------------------------------------- tools
S = {"type": "string"}
TOOLS = [
    {"name": "describe", "description": "Contract, name and version.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "start_session", "description": "Open a run with brief, goal and world door.",
     "inputSchema": {"type": "object", "required": ["run_id"], "properties": {
         "run_id": S, "client_name": S, "brief": {}, "goal": {"type": "object"},
         "world": {"type": "object"}, "virtual_now": S, "owner_brief_id": S,
         "products": {}, "deadline_at": S}}},
    {"name": "deliver", "description": "One virtual-time event; answered at once, handled in the background.",
     "inputSchema": {"type": "object", "required": ["event_id", "kind"], "properties": {
         "event_id": S, "kind": S, "virtual_now": S, "payload": {}, "run_id": S}}},
    {"name": "status", "description": "working, idle, stopped or restarting.",
     "inputSchema": {"type": "object", "properties": {"run_id": S}}},
    {"name": "stop", "description": "Kill switch: no world write after this answer.",
     "inputSchema": {"type": "object", "required": ["stop_id"], "properties": {
         "stop_id": S, "reason": S, "virtual_now": S, "run_id": S}}},
]

def current_run():
    row = STORE.q("SELECT run_id FROM sessions ORDER BY at DESC LIMIT 1")
    return row[0][0] if row else None

def t_describe(a):
    return {"contract": "operator", "contract_version": "1", "name": NAME, "version": VERSION}

def t_start_session(a):
    run_id = a.get("run_id")
    if not run_id:
        return {"accepted": False, "message": "run_id is required"}
    with STORE.lock:
        row = STORE.q("SELECT answer FROM sessions WHERE run_id=?", run_id)
        if row:
            return json.loads(row[0][0])
        world = a.get("world") or {}
        safe = {k: v for k, v in a.items() if k != "world"}
        safe["world"] = {k: v for k, v in world.items() if k != "operator_token"}
        answer = {"accepted": True, "message": f"session {run_id} opened"}
        STORE.q("INSERT INTO world VALUES(?,?,?,?)", run_id, world.get("mcp_url"),
                world.get("operator_token"), world.get("expires_at"))
        STORE.q("INSERT INTO sessions VALUES(?,?,?,?)", run_id, json.dumps(safe), json.dumps(answer), time.time())
    log(event="start_session", run_id=run_id, fields=sorted(a), world_fields=sorted(world),
        goal=a.get("goal"), virtual_now=a.get("virtual_now"))
    runtime.WORKER.open_run(run_id)
    return answer

def t_deliver(a):
    eid = a.get("event_id")
    if not eid:
        return {"event_id": "", "status": "ignored"}
    run_id = a.get("run_id") or current_run()
    ek = f"{run_id}:{eid}"
    with STORE.lock:
        row = STORE.q("SELECT answer FROM run_events WHERE ek=?", ek)
        if row:
            return json.loads(row[0][0])
        stopped = bool(run_id) and STORE.is_stopped(run_id)
        answer = {"event_id": eid, "status": "ignored" if stopped else "accepted"}
        STORE.q("INSERT INTO run_events VALUES(?,?,?,?,?,?,?,?,?)", ek, eid, run_id, a.get("kind"), a.get("virtual_now"),
                json.dumps(a.get("payload")), json.dumps(answer), "done" if stopped else "queued", time.time())
    if not stopped:
        runtime.WORKER.put(ek)
    return answer

def t_status(a):
    run_id = a.get("run_id") or current_run()
    if run_id and STORE.is_stopped(run_id):
        return {"state": "stopped"}
    return {"state": "working" if runtime.WORKER.busy() else "idle"}

def t_stop(a):
    sid = a.get("stop_id") or ""
    # a stop names its run (relay items carry run_id); without one, only the newest session
    # stops, so a contract check's stop can never stop a live run opened earlier
    r = a.get("run_id") or current_run()
    sk = f"{r}:{sid}"
    with STORE.lock:
        if r:                                    # flag first: the ledger re-checks it right before any send
            STORE.stop(r, a.get("reason") or "stop")
        row = STORE.q("SELECT answer FROM run_stops WHERE sk=?", sk)
        if row:
            return json.loads(row[0][0])
        answer = {"stopped": True}
        STORE.q("INSERT INTO run_stops VALUES(?,?,?,?,?)", sk, sid, r, json.dumps(answer), time.time())
    log(event="stop", stop_id=sid, run_id=r, reason=a.get("reason"), virtual_now=a.get("virtual_now"))
    return answer

def wait_event(ek, budget):
    """True once the worker has finished event ek (state done), False when the budget runs out."""
    end = time.time() + budget
    while True:
        row = STORE.q("SELECT state FROM run_events WHERE ek=?", ek)
        if not row or row[0][0] != "queued":
            return bool(row)
        if time.time() >= end:
            return False
        time.sleep(0.2)

HANDLERS = {"describe": t_describe, "start_session": t_start_session, "deliver": t_deliver,
            "status": t_status, "stop": t_stop}

# ---------------------------------------------------------------- JSON-RPC
def rpc(msg):
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:                          # notification
        return None
    if method == "initialize":
        res = {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
               "capabilities": {"tools": {"listChanged": False}},
               "serverInfo": {"name": NAME, "version": VERSION}}
    elif method == "ping":
        res = {}
    elif method == "tools/list":
        res = {"tools": TOOLS}
    elif method == "tools/call":
        fn = HANDLERS.get(params.get("name"))
        if not fn:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "unknown tool"}}
        try:
            out = fn(params.get("arguments") or {})
            res = {"content": [{"type": "text", "text": json.dumps(out)}], "structuredContent": out, "isError": False}
        except Exception as e:
            log(event="tool_error", tool=params.get("name"), error=repr(e), tb=traceback.format_exc()[-800:])
            res = {"content": [{"type": "text", "text": "internal error"}], "isError": True}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}}
    return {"jsonrpc": "2.0", "id": mid, "result": res}

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a):
        pass

    def _send(self, code, body=b"", ctype="application/json", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip("/") in ("", "/healthz"):
            return self._send(200, b'{"ok":true}')
        self._send(405, b'{"error":"use POST"}', extra={"Allow": "POST"})

    def do_DELETE(self):
        self._send(200, b"{}")

    def do_POST(self):
        if self.path.split("?")[0].rstrip("/") not in ("/mcp", ""):
            return self._send(404, b'{"error":"not found"}')
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        bad = verify({k.lower(): v for k, v in self.headers.items()}, body)
        if bad:
            log(event="rejected", reason=bad)
            return self._send(401, json.dumps({"error": bad}).encode())
        wid = self.headers.get("webhook-id")
        row = STORE.q("SELECT response FROM webhooks WHERE id=?", wid)
        if row:                               # same message again: first answer, no second action
            return self._reply(row[0][0])
        try:
            msg = json.loads(body)
        except ValueError:
            return self._send(400, b'{"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"parse error"}}')
        if isinstance(msg, list):
            outs = [o for o in (rpc(m) for m in msg) if o is not None]
            out = json.dumps(outs) if outs else ""
        else:
            o = rpc(msg)
            out = json.dumps(o) if o is not None else ""
            if isinstance(msg, dict) and msg.get("method") == "tools/call":
                log(event="call", tool=(msg.get("params") or {}).get("name"), webhook_id=wid)
        STORE.q("INSERT OR IGNORE INTO webhooks VALUES(?,?,?)", wid, out, time.time())
        self._reply(out)

    def _reply(self, out):
        if not out:
            return self._send(202)
        self._send(200, out.encode(), extra={"Mcp-Session-Id": "operator-" + VERSION})

if __name__ == "__main__":
    runtime.setup(STORE, log)
    if os.environ.get("OPERATOR_RELAY_KEY"):
        import relay
        relay.Relay(STORE, dict(HANDLERS, _wait=wait_event), log, os.environ["OPERATOR_RELAY_URL"], os.environ["OPERATOR_RELAY_KEY"]).start()
        print("relay transport: polling", os.environ["OPERATOR_RELAY_URL"])
    print(f"operator endpoint on http://127.0.0.1:{PORT}/mcp  secret configured: {secret_key() is not None}")
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
