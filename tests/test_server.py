"""End-to-end over HTTP: signed calls, replay, idempotency, stop; a fake world door for tools/list."""
import base64, hashlib, hmac, json, os, sys, tempfile, threading, time, urllib.request, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import pytest

KEY = os.urandom(32)

class FakeWorld(BaseHTTPRequestHandler):
    seen_auth = []
    def log_message(self, *a): pass
    def do_POST(self):
        m = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeWorld.seen_auth.append(self.headers.get("Authorization"))
        if "id" not in m:
            self.send_response(202); self.send_header("Content-Length", "0"); self.end_headers(); return
        res = {"initialize": {"protocolVersion": "2025-06-18", "serverInfo": {"name": "fake"}},
               "tools/list": {"tools": [{"name": "mail_send", "inputSchema": {"properties": {"to": {}, "body": {}}}}]}
               }.get(m["method"], {})
        b = ("event: message\ndata: " + json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": res}) + "\n\n").encode()
        self.send_response(200); self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

@pytest.fixture(scope="module")
def srv(tmp_path_factory):
    d = tmp_path_factory.mktemp("srv")
    os.environ["OPERATOR_WEBHOOK_SECRET"] = "whsec_" + base64.b64encode(KEY).decode()
    root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(root))
    import server
    server.STORE = server.Store(str(d / "t.db"))
    server.LOG = d / "server.jsonl"
    server.STORE.db.executescript(server.SERVER_SCHEMA)
    import runtime
    runtime.TRACES = d
    server.runtime.setup(server.STORE, lambda **k: None)
    h = ThreadingHTTPServer(("127.0.0.1", 0), server.H); threading.Thread(target=h.serve_forever, daemon=True).start()
    w = ThreadingHTTPServer(("127.0.0.1", 0), FakeWorld); threading.Thread(target=w.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{h.server_port}/mcp", f"http://127.0.0.1:{w.server_port}/mcp", server, d

def post(url, msg, key=KEY, wid=None, ts=None):
    body = json.dumps(msg).encode()
    wid, ts = wid or "msg_" + uuid.uuid4().hex, str(ts or int(time.time()))
    sig = base64.b64encode(hmac.new(key, f"{wid}.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
    req = urllib.request.Request(url, body, {"Content-Type": "application/json", "webhook-id": wid,
                                             "webhook-timestamp": ts, "webhook-signature": "v1," + sig})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, None

def call(url, name, args, **kw):
    code, out = post(url, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}, **kw)
    return out["result"]["structuredContent"] if code == 200 else code

def test_signature_rules(srv):
    url = srv[0]
    assert call(url, "describe", {}, key=os.urandom(32)) == 401
    assert call(url, "describe", {}, ts=int(time.time()) - 400) == 401
    assert call(url, "describe", {}) == {"contract": "operator", "contract_version": "1",
                                         "name": "rahmet-operator-agent", "version": "0.2.0"}

def test_initialize_and_list(srv):
    code, out = post(srv[0], {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
    assert code == 200 and out["result"]["serverInfo"]["name"]
    code, out = post(srv[0], {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert {t["name"] for t in out["result"]["tools"]} == {"describe", "start_session", "deliver", "status", "stop"}

def test_session_events_stop(srv):
    url, world, server, d = srv
    args = {"run_id": "run1", "client_name": "c", "brief": "b", "goal": {"text": "t", "measure": "m"},
            "world": {"mcp_url": world, "operator_token": "TOKEN123", "expires_at": "x"}, "virtual_now": "2027-01-04T09:00:00Z"}
    assert call(url, "start_session", args)["accepted"] is True
    assert call(url, "start_session", args)["accepted"] is True          # repeat: first answer
    assert server.STORE.q("SELECT COUNT(*) FROM sessions")[0][0] == 1
    for _ in range(50):
        if (d / "world_tools_run1.json").exists(): break
        time.sleep(0.1)
    assert json.loads((d / "world_tools_run1.json").read_text())[0]["name"] == "mail_send"
    assert FakeWorld.seen_auth[0] == "Bearer TOKEN123"
    ev = {"event_id": "e1", "kind": "tick", "virtual_now": "2027-01-04T10:00:00Z", "payload": {"n": 1}}
    assert call(url, "deliver", ev) == {"event_id": "e1", "status": "accepted"}
    assert call(url, "deliver", ev) == {"event_id": "e1", "status": "accepted"}
    assert server.STORE.q("SELECT COUNT(*) FROM run_events")[0][0] == 1
    # same webhook-id twice gives the same body and one action
    st = {"stop_id": "s1", "reason": "owner", "virtual_now": "2027-01-04T11:00:00Z"}
    assert call(url, "stop", st, wid="msg_fixed") == {"stopped": True}
    assert call(url, "stop", st, wid="msg_fixed") == {"stopped": True}
    assert server.STORE.is_stopped("run1")
    assert call(url, "status", {}) == {"state": "stopped"}
    assert call(url, "deliver", {**ev, "event_id": "e2"})["status"] == "ignored"
    logs = "".join(p.read_text() for p in d.glob("*")if p.is_file() and p.suffix in (".json", ".jsonl"))
    assert "TOKEN123" not in logs and "TOKEN123" not in (server.LOG.read_text() if server.LOG.exists() else "")

def test_stop_without_run_id_spares_older_live_run(srv):
    url, world, server, d = srv
    w = {"mcp_url": world, "operator_token": "T", "expires_at": "x"}
    call(url, "start_session", {"run_id": "live", "world": w})
    time.sleep(0.01)
    call(url, "start_session", {"run_id": "check-run", "world": w})
    assert call(url, "stop", {"stop_id": "chk", "reason": "check"}) == {"stopped": True}
    assert server.STORE.is_stopped("check-run") and not server.STORE.is_stopped("live")

def test_same_event_and_stop_ids_in_a_new_run_are_handled_again(srv):
    url, world, server, d = srv
    w = {"mcp_url": world, "operator_token": "T", "expires_at": "x"}
    for run in ("ra", "rb"):
        call(url, "start_session", {"run_id": run, "world": w})
        assert call(url, "deliver", {"event_id": "p1-mail", "kind": "tick", "run_id": run}) == {"event_id": "p1-mail", "status": "accepted"}
        assert call(url, "stop", {"stop_id": "s-same", "run_id": run}) == {"stopped": True}
        assert server.STORE.is_stopped(run)
    assert server.STORE.q("SELECT COUNT(*) FROM run_events WHERE event_id='p1-mail' AND run_id IN ('ra','rb')")[0][0] == 2
