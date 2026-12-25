"""One background worker. deliver() only queues; this thread does the work, in arrival order.

Until world.py is written from a real tools/list, events are only recorded (observe mode):
field names are logged so the mapping is never guessed."""
import json, queue, threading, time, traceback
from pathlib import Path
import worldclient
try:
    import agents                  # acting mode; any error inside agents is raised, never hidden
except ModuleNotFoundError as e:
    if e.name != "agents":
        raise
    agents = None                  # observe mode

TRACES = Path(__file__).resolve().parent / "traces"

def shape(v, depth=0):
    """Field names and types only, so traces show structure without dumping content."""
    if isinstance(v, dict) and depth < 3:
        return {k: shape(x, depth + 1) for k, x in v.items()}
    if isinstance(v, list):
        return [shape(v[0], depth + 1)] if v else []
    return type(v).__name__

class Worker:
    def __init__(self):
        self.q, self.store, self.log = queue.Queue(), None, print
        self.active = threading.Event()
        self.ops = {}          # run_id -> runtime objects (client, operator)

    def setup(self, store, log):
        self.store, self.log = store, log
        threading.Thread(target=self._loop, daemon=True, name="worker").start()
        # recovery: anything accepted but not finished before a restart is handled again
        for (eid,) in store.q("SELECT ek FROM run_events WHERE state='queued' ORDER BY at"):
            self.q.put(("event", eid))

    def busy(self):
        return self.active.is_set() or not self.q.empty()

    def put(self, eid):
        self.q.put(("event", eid))

    def open_run(self, run_id):
        self.q.put(("open", run_id))

    def _loop(self):
        while True:
            job, arg = self.q.get()
            self.active.set()
            try:
                self._open(arg) if job == "open" else self._event(arg)
            except Exception as e:
                self.log(event="worker_error", job=job, arg=arg, error=repr(e), tb=traceback.format_exc()[-1500:])
            finally:
                self.active.clear()

    def client(self, run_id):
        rt = self.ops.setdefault(run_id, {})
        if "client" not in rt:
            row = self.store.q("SELECT mcp_url, token FROM world WHERE run_id=?", run_id)
            if not row or not row[0][0]:
                return None
            rt["client"] = worldclient.Client(row[0][0], row[0][1])
        return rt["client"]

    def _open(self, run_id):
        c = self.client(run_id)
        if not c:
            self.log(event="no_world", run_id=run_id)
            return
        info = c.initialize()
        tools = c.tools()
        summary = [{"name": t["name"], "fields": sorted((t.get("inputSchema") or {}).get("properties", {})),
                    "required": (t.get("inputSchema") or {}).get("required", [])} for t in tools]
        self.log(event="world_tools", run_id=run_id, server=(info or {}).get("serverInfo"), tools=summary)
        TRACES.mkdir(exist_ok=True)
        (TRACES / f"world_tools_{run_id}.json").write_text(json.dumps(tools, indent=1), encoding="utf-8")
        if agents:
            agents.on_open(self, run_id)

    def _event(self, ek):
        row = self.store.q("SELECT run_id, kind, virtual_now, payload, event_id FROM run_events WHERE ek=?", ek)
        if not row:
            return
        run_id, kind, vnow, payload, eid = row[0]
        payload = json.loads(payload) if payload else None
        self.log(event="event", event_id=eid, kind=kind, virtual_now=vnow, run_id=run_id, shape=shape(payload))
        with open(TRACES / f"events_{run_id}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"event_id": eid, "kind": kind, "virtual_now": vnow, "payload": payload}) + "\n")
        if not self.store.is_stopped(run_id or ""):
            if agents:
                agents.on_event(self, run_id, eid, kind, vnow, payload)
        self.store.q("UPDATE run_events SET state='done' WHERE ek=?", ek)

WORKER = Worker()
setup = WORKER.setup
