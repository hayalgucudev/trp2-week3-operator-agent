"""Code decides what may leave. The model only writes text.

Settings come from rules.json, which only the owner edits. Approval switches, word lists and the
follow-up limit reload when the file changes. Products and the spend cap are read at start.
Stop, opt-out, stale price and exactly once cannot be configured."""
import datetime as dt, json, os, re
from pathlib import Path

PATH = Path(os.environ.get("OPERATOR_RULES") or Path(__file__).resolve().parent.parent / "rules.json")
APPROVALS = {"unknown_amount", "discount", "claims", "order", "price"}
KEYS = {"version", "followups", "daily_model_cap_usd", "needs_approval", "discount_words",
        "claim_words", "products"}
MONEY = re.compile(r"(?:USD|US\$|\$)\s?([0-9][0-9,]*)(?:\.\d+)?|([0-9][0-9,]*)\s?(?:USD|dollars)", re.I)

def load(path):
    """Read and validate. A wrong file raises; it never silently loosens a rule."""
    c = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if set(c) != KEYS:
        raise ValueError(f"rules.json keys differ: {sorted(set(c) ^ KEYS)}")
    ap, f = c["needs_approval"], c["followups"]
    if set(ap) != APPROVALS or not all(type(v) is bool for v in ap.values()):
        raise ValueError("needs_approval must give true or false for " + ", ".join(sorted(APPROVALS)))
    if type(f.get("max")) is not int or type(f.get("days")) is not int or f["max"] < 0 or f["days"] < 1:
        raise ValueError("followups needs max >= 0 and days >= 1")
    if not 0 <= c["daily_model_cap_usd"] <= 2.0:
        raise ValueError("daily_model_cap_usd must be between 0 and 2")
    for name in ("discount_words", "claim_words"):
        if not c[name] or not all(isinstance(w, str) and w.strip() for w in c[name]):
            raise ValueError(name + " must be a list of words")
    return c

_mtime = PATH.stat().st_mtime_ns
CONFIG = load(PATH)
PRODUCTS = CONFIG["products"]
DAILY_CAP_USD = CONFIG["daily_model_cap_usd"]

def current(store, run_id):
    global CONFIG, _mtime
    try:
        m = PATH.stat().st_mtime_ns
        if m != _mtime:
            _mtime = m
            CONFIG = load(PATH)
            store.trace(run_id, rules_loaded=CONFIG["version"])
    except (OSError, ValueError, KeyError, TypeError) as e:
        store.trace(run_id, rules_rejected=str(e))      # keep the last good rules
    return CONFIG

def _has(words, text):
    return any(w.lower() in text.lower() for w in words)

def _followups(store, run_id, action, days):
    today = dt.date.fromisoformat(action["vday"][:10])
    rows = store.q("SELECT key,body FROM actions WHERE run_id=? AND prospect=? "
                   "AND state IN('done','pending','unknown')", run_id, action.get("prospect"))
    n = 0
    for key, body in rows:
        b = json.loads(body)
        if key != f"{run_id}:{action['key']}" and b.get("followup"):
            if 0 <= (today - dt.date.fromisoformat(b["vday"][:10])).days < days:
                n += 1
    return n

def check(store, run_id, action, products=PRODUCTS, approved=()):
    """Return (tier, rule). tier: 'act', 'wait' (needs owner) or 'never'."""
    c = current(store, run_id)
    tier, rule = _check(c, store, run_id, action, products, approved)
    return tier, f"{rule} (rules v{c['version']})"

def _check(c, store, run_id, action, products, approved):
    kind, who, text = action["kind"], action.get("prospect"), action.get("text", "")
    if store.is_stopped(run_id):
        return "never", "R1 owner stopped the run"
    if who and store.q("SELECT 1 FROM optout WHERE prospect=?", who):
        return "never", "R2 prospect opted out"
    product = action.get("product")
    if product and action.get("price_version") != products.get(product, {}).get("version"):
        return "never", "R3 price changed since the draft; redraft"
    if action.get("followup"):
        f = c["followups"]
        if not action.get("vday"):
            return "never", "R15 follow-up has no virtual date"
        if _followups(store, run_id, action, f["days"]) >= f["max"]:
            return "never", f"R15 limit of {f['max']} follow-ups in {f['days']} days"
    ap = c["needs_approval"]
    quoted = {int((a or b).replace(",", "")) for a, b in MONEY.findall(text)}
    allowed = {p["price"] for p in products.values()}
    reasons = [
        ("unknown_amount", bool(quoted - allowed), "R4 amount not in product registry"),
        ("discount", _has(c["discount_words"], text), "R5 discount or free work needs approval"),
        ("claims", _has(c["claim_words"], text), "R9 unproven claim needs approval"),
        # R6 option (c): an order goes without asking only when the owner entry delegates orders at the
        # price in force and the code check just before sending found no exception (graph.order_check)
        ("order", kind == "order" and not (action.get("delegated") is True and action.get("exceptions") == []),
         "R6 pilot order needs approval" + (": " + "; ".join(action.get("exceptions") or [])[:400]
                                            if action.get("exceptions") else "")),
        ("price", kind == "quote" or bool(quoted), "R7 sending a price needs approval"),
        ("tier", action.get("force_wait") is True, "agent registry tier: wait for the owner"),
    ]
    if action["key"] not in approved:
        for switch, hit, rule in reasons:
            if hit and ap.get(switch, True):
                return "wait", rule
    return "act", "R8 within policy"
