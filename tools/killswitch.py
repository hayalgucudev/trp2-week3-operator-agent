"""Owner's kill switch. `on` stops every run within one step (checked before every node and send);
`off` needs an owner id from registries/owners.json. No agent holds a tool that calls this.

    python tools/killswitch.py on  --by remetula --reason "pause everything"
    python tools/killswitch.py off --by remetula
    python tools/killswitch.py status
"""
import argparse, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from opcore.store import Store
from opcore import autonomy

def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["on", "off", "status"])
    ap.add_argument("--by", default="")
    ap.add_argument("--reason", default="owner kill switch")
    ap.add_argument("--db", default=str(ROOT / "operator.db"))
    a = ap.parse_args(argv)
    s = Store(a.db)
    if a.cmd == "on":
        s.kill(a.by or "unknown", a.reason); print("kill switch: on")
    elif a.cmd == "off":
        ok = s.release(a.by, autonomy.load_owners())
        print("kill switch: off" if ok else f"refused: {a.by!r} is not an owner in registries/owners.json")
        return 0 if ok else 1
    print("kill switch:", "on" if s.killed() else "off")
    return 0

if __name__ == "__main__":
    sys.exit(main())
