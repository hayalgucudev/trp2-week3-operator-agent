"""Run every case in evals/cases.json k times against one version of the system and write
evals/results/<label>.json. The CURRENT tests/ are copied over the version under test, so the same
cases run against old code (a case whose test cannot even import counts as failing).
Usage: python evals/run_evals.py <label> <commit-or-HEAD> [k=3]"""
import json, shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

def run(label, commit, k=3):
    cases = json.loads((ROOT / "evals" / "cases.json").read_text(encoding="utf-8"))["cases"]
    tmp = Path(tempfile.mkdtemp(prefix="evals-"))
    # next to the repository, so registries' local Week 2 clone (../trp2-week2) resolves as in the repo
    wt = ROOT.parent / f".evals-{label}"
    subprocess.run(["git", "-C", str(ROOT), "worktree", "add", "--detach", str(wt), commit], check=True,
                   capture_output=True)
    try:
        shutil.rmtree(wt / "tests", ignore_errors=True)
        shutil.copytree(ROOT / "tests", wt / "tests", ignore=shutil.ignore_patterns("__pycache__"))
        nodes = sorted({t for c in cases for t in c["tests"]})
        passes = {n: 0 for n in nodes}
        import xml.etree.ElementTree as ET
        files = sorted({n.split("::")[0] for n in nodes})
        for i in range(k):
            seen = set()
            for f in files:     # one pytest per file: a file that cannot import fails only its own cases
                out_xml = tmp / f"r{i}-{Path(f).stem}.xml"
                subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={out_xml}",
                                *[n for n in nodes if n.startswith(f + "::")]], cwd=wt, capture_output=True)
                if not out_xml.exists():
                    continue
                for tc in ET.parse(out_xml).iter("testcase"):
                    if tc.get("classname") and not list(tc):
                        seen.add(f"tests/{tc.get('classname').split('.')[-1]}.py::{tc.get('name')}")
            for n in nodes:
                passes[n] += n in seen
        out = {"label": label, "commit": subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"], capture_output=True,
                                                        text=True).stdout.strip(), "k": k, "cases": []}
        for c in cases:
            per = {t: passes[t] for t in c["tests"]}
            out["cases"].append({"id": c["id"], "pass_k": all(v == k for v in per.values()),
                                 "runs_passed": min(per.values()), "tests": per})
        out["pass_k_cases"] = sum(c["pass_k"] for c in out["cases"])
        out["total_cases"] = len(cases)
        (ROOT / "evals" / "results" / f"{label}.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
        print(label, out["commit"][:7], f"{out['pass_k_cases']}/{len(cases)} cases pass^{k}")
    finally:
        subprocess.run(["git", "-C", str(ROOT), "worktree", "remove", "--force", str(wt)], capture_output=True)

if __name__ == "__main__":
    run(sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 3)
