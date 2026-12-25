"""SQLite state: action ledger, memory, promises, approvals, opt-outs, spend, stop flags."""
import json, sqlite3, threading, time

SCHEMA = """
CREATE TABLE IF NOT EXISTS actions(key TEXT PRIMARY KEY, run_id TEXT, kind TEXT, prospect TEXT,
  body TEXT, state TEXT, result TEXT, at REAL);
CREATE TABLE IF NOT EXISTS memory(id INTEGER PRIMARY KEY, run_id TEXT, scope TEXT, name TEXT,
  value TEXT, source TEXT, at TEXT, replaced_by INTEGER, forgotten INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS promises(id INTEGER PRIMARY KEY, run_id TEXT, prospect TEXT, text TEXT,
  due TEXT, done INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS approvals(run_id TEXT, key TEXT, decision TEXT, PRIMARY KEY(run_id,key));
CREATE TABLE IF NOT EXISTS optout(prospect TEXT PRIMARY KEY, source TEXT);
CREATE TABLE IF NOT EXISTS spend(run_id TEXT, day TEXT, usd REAL);
CREATE TABLE IF NOT EXISTS stopped(run_id TEXT PRIMARY KEY, reason TEXT);
CREATE TABLE IF NOT EXISTS traces(id INTEGER PRIMARY KEY, run_id TEXT, at REAL, data TEXT);
"""

class Store:
    def __init__(self, path="operator.db"):
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.lock = threading.RLock()
        self.inflight = set()
        self.db.executescript(SCHEMA)
        self.migrate()

    def migrate(self):
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(promises)")}
        if "ref" not in cols:          # promises tied to the action they are about
            self.db.execute("ALTER TABLE promises ADD COLUMN ref TEXT")

    def q(self, sql, *args):
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    # stop switch is per run, so a new run starts fresh
    def stop(self, run_id, reason):
        self.q("INSERT OR IGNORE INTO stopped VALUES(?,?)", run_id, reason)

    def is_stopped(self, run_id):
        return bool(self.q("SELECT 1 FROM stopped WHERE run_id=?", run_id))

    def remember(self, run_id, scope, name, value, source, at):
        with self.lock:
            cur = self.db.execute(
                "INSERT INTO memory(run_id,scope,name,value,source,at) VALUES(?,?,?,?,?,?)",
                (run_id, scope, name, json.dumps(value), source, at))
            self.db.execute(
                "UPDATE memory SET replaced_by=? WHERE run_id=? AND scope=? AND name=? AND id<>? "
                "AND replaced_by IS NULL", (cur.lastrowid, run_id, scope, name, cur.lastrowid))

    def recall(self, run_id, scope):
        rows = self.q("SELECT name,value,source,at FROM memory WHERE run_id=? AND scope=? "
                      "AND replaced_by IS NULL AND forgotten=0", run_id, scope)
        return {n: {"value": json.loads(v), "source": s, "at": a} for n, v, s, a in rows}

    def forget(self, run_id, scope):
        self.q("UPDATE memory SET forgotten=1, value='null' WHERE run_id=? AND scope=?", run_id, scope)

    def trace(self, run_id, **data):
        self.q("INSERT INTO traces(run_id,at,data) VALUES(?,?,?)", run_id, time.time(), json.dumps(data, default=str))
