"""Minimal MCP streamable-HTTP client for the world door. The token is sent, never logged."""
import http.client, itertools, json, threading, urllib.parse

class MCPError(Exception):
    pass

STALE = (http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError, ConnectionAbortedError)


class Client:
    def __init__(self, url, token, timeout=60):     # 30 s was too short on 2026-12-26 (calls took 30+ s)
        self.url, self._token, self.timeout = url, token, timeout
        self.session, self.proto, self._ids, self._local = None, None, itertools.count(1), threading.local()

    # one kept-alive connection per thread: calls from parallel threads (discovery) never share a socket
    @property
    def _conn(self):
        return getattr(self._local, "conn", None)

    @_conn.setter
    def _conn(self, v):
        self._local.conn = v

    def __repr__(self):
        return f"Client({self.url!r})"

    def _post(self, msg):
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
             "Authorization": f"Bearer {self._token}"}
        if self.session:
            h["Mcp-Session-Id"] = self.session
        if self.proto:
            h["MCP-Protocol-Version"] = self.proto
        # one kept-alive connection: a new TLS handshake costs seconds on a slow network
        u = urllib.parse.urlsplit(self.url)
        path, data = u.path + (("?" + u.query) if u.query else ""), json.dumps(msg).encode()
        for attempt in (0, 1):
            reused = self._conn is not None
            if self._conn is None:
                cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
                self._conn = cls(u.netloc, timeout=self.timeout)
            try:
                self._conn.request("POST", path, data, h)
                r = self._conn.getresponse()
                raw, ctype = r.read().decode("utf-8", "replace"), r.getheader("Content-Type", "")
                break
            except STALE as e:
                self._conn.close(); self._conn = None
                # a kept-alive socket the server already closed: the request never reached it
                # (seen in run 01a2aea2: failed after 3 ms). One retry on a fresh socket, same body
                # and same idempotency_key. A fresh socket that fails is not retried.
                if not reused or attempt:
                    raise
            except Exception:
                self._conn.close(); self._conn = None
                raise
        if r.getheader("Connection", "").lower() == "close":
            self._conn.close(); self._conn = None
        self.session = r.getheader("Mcp-Session-Id") or self.session
        if r.status >= 400:
            raise MCPError(f"HTTP {r.status}: {raw[:300]}")
        if "id" not in msg:
            return None
        if "text/event-stream" in ctype:
            for line in raw.splitlines():
                if line.startswith("data:"):
                    d = json.loads(line[5:].strip() or "null")
                    if isinstance(d, dict) and d.get("id") == msg["id"]:
                        return self._result(d)
            raise MCPError("no answer in event stream")
        return self._result(json.loads(raw)) if raw.strip() else None

    @staticmethod
    def _result(d):
        if "error" in d:
            raise MCPError(json.dumps(d["error"])[:500])
        return d.get("result")

    def request(self, method, params=None):
        if self.proto is None and method != "initialize":
            self.initialize()
        return self._post({"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": params or {}})

    def initialize(self):
        res = self._post({"jsonrpc": "2.0", "id": next(self._ids), "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "rahmet-operator-agent", "version": "0.2.0"}}})
        self.proto = (res or {}).get("protocolVersion", "2025-06-18")
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return res

    def tools(self):
        out, cursor = [], None
        while True:
            res = self.request("tools/list", {"cursor": cursor} if cursor else {})
            out += res.get("tools", [])
            cursor = res.get("nextCursor")
            if not cursor:
                return out

    def call(self, name, args):
        """Returns structuredContent if present, else parsed text content. Raises on isError."""
        res = self.request("tools/call", {"name": name, "arguments": args}) or {}
        if res.get("structuredContent") is not None:
            data = res["structuredContent"]
        else:
            texts = [c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"]
            try:
                data = json.loads("".join(texts)) if texts else None
            except ValueError:
                data = "".join(texts)
        if res.get("isError"):
            raise MCPError(f"{name}: {json.dumps(data)[:500]}")
        return data
