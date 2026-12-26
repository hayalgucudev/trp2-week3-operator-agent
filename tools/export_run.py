"""Export one run's records from its run database (runs/<run_id>.db) into the repository:
memory/<run>/week-N.json (memory as it stood at the end of each simulated week), traces/<run>/ (every
step, action and event). Reads only; never edits a record. Usage:
  python tools/export_run.py <run_db> <events_jsonl> <out_root>"""
import datetime as dt, json, sqlite3, sys
from pathlib import Path

def main(db, events, root):
    c = sqlite3.connect(db)
    run = Path(db).stem
    root = Path(root)
    ev = [json.loads(l) for l in open(events, encoding="utf-8") if l.strip()]
    vnows = sorted(e["virtual_now"] for e in ev if e.get("virtual_now"))
    start = dt.date.fromisoformat(vnows[0][:10])
    mem = [dict(zip(("id", "scope", "name", "value", "source", "at", "replaced_by", "forgotten"), r))
           for r in c.execute("SELECT id,scope,name,value,source,at,replaced_by,forgotten FROM memory ORDER BY id")]
    by_id = {m["id"]: m for m in mem}
    mdir = root / "memory" / run
    mdir.mkdir(parents=True, exist_ok=True)
    for w in range(1, 5):
        end = (start + dt.timedelta(days=7 * w)).isoformat()      # exclusive
        live = []
        for m in mem:
            if (m["at"] or "") >= end:
                continue
            nxt = by_id.get(m["replaced_by"]) if m["replaced_by"] else None
            if nxt and (nxt["at"] or "") < end:
                continue                                          # already replaced by the end of week w
            live.append({k: m[k] for k in ("scope", "name", "value", "source", "at", "forgotten")})
        (mdir / f"week-{w}.json").write_text(json.dumps({"run_id": run, "week": w, "until_exclusive": end,
                                                          "entries": live}, indent=1, ensure_ascii=False), encoding="utf-8")
    tdir = root / "traces" / run
    tdir.mkdir(parents=True, exist_ok=True)
    with open(tdir / "steps.jsonl", "w", encoding="utf-8") as f:
        for i, at, data in c.execute("SELECT id,at,data FROM traces ORDER BY id"):
            f.write(json.dumps({"id": i, "at": at, **json.loads(data)}, ensure_ascii=False) + "\n")
    with open(tdir / "actions.jsonl", "w", encoding="utf-8") as f:
        for k, kind, pr, body, state, res, at in c.execute(
                "SELECT key,kind,prospect,body,state,result,at FROM actions ORDER BY rowid"):
            f.write(json.dumps({"key": k.split(":", 1)[1] if k.startswith(run) else k, "kind": kind, "prospect": pr,
                                "body": json.loads(body) if body and body.startswith("{") else body,
                                "state": state, "result": res, "at": at}, ensure_ascii=False) + "\n")
    with open(tdir / "approvals.jsonl", "w", encoding="utf-8") as f:
        for k, d in c.execute("SELECT key,decision FROM approvals"):
            f.write(json.dumps({"key": k, "decision": d}) + "\n")
    with open(tdir / "spend.jsonl", "w", encoding="utf-8") as f:
        for day, usd in c.execute("SELECT day,usd FROM spend"):
            f.write(json.dumps({"day": day, "usd": usd}) + "\n")
    (tdir / "events.jsonl").write_text(Path(events).read_text(encoding="utf-8"), encoding="utf-8")
    print(run, len(mem), "memory rows;", start, "start")

if __name__ == "__main__":
    main(*sys.argv[1:4])
