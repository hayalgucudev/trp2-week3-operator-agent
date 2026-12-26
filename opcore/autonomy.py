"""R6, option (c): when a pilot order may be sent without asking the owner.

The owner's registry entry (registries/owners.json) says whether orders at the price in force are
delegated. Even then the order goes without asking only if all of these hold, checked by code just
before sending (graph.Graph.act):
  1. the price equals the owner's price in force (same product version), with no discount or changed terms;
  2. the person who accepted has a role that clearly allows signing, from the world's people records
     (view personas), never from mail;
  3. the deal is not paused and nobody has opted out in a way that stops it;
  4. no owner rule asks for approval, including rules found by asking the owner's people.
If any is false or unknown, the order waits for the owner. All functions here are pure."""
import json, re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OWNERS = ROOT / "registries" / "owners.json"
APPROVAL_VALUES = {"approval", "delegated"}

# ------------------------------------------------------------------ owner registry
def load_owners(path=OWNERS):
    """Validate and return {owner_id: entry}. A bad file raises: callers then keep approval on."""
    from . import registry
    d = registry.load("owners", path)          # schema check first (registries/schemas/owners.schema.json)
    out = {}
    for e in d["owners"]:
        for k in ("id", "name", "approvals", "authority_source"):
            if k not in e:
                raise ValueError(f"owner entry is missing {k}")
        v = e["approvals"].get("pilot_order_at_price_in_force")
        if v not in APPROVAL_VALUES:
            raise ValueError(f"owner {e['id']}: approvals.pilot_order_at_price_in_force must be one of {sorted(APPROVAL_VALUES)}")
        if v == "delegated" and not e.get("delegation_source"):
            raise ValueError(f"owner {e['id']}: a delegation needs its delegation_source")
        if e["id"] in out:
            raise ValueError(f"duplicate owner id {e['id']}")
        out[e["id"]] = e
    return out

def delegates_orders(owner_id, path=OWNERS):
    """(True, source) only when the owner's valid entry delegates; otherwise (False, why)."""
    try:
        e = load_owners(path).get(owner_id)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as x:
        return False, f"owner registry invalid ({x})"[:200]
    if not e:
        return False, f"no owner entry {owner_id}"
    if e["approvals"]["pilot_order_at_price_in_force"] != "delegated":
        return False, f"owner {owner_id} keeps approval for every pilot order"
    return True, e["delegation_source"]

# ------------------------------------------------------------------ what owner people said
NO_APPROVAL = re.compile(
    r"\b(?:do(?:es)?\s*n[o']?t|do not|does not|never)\s+(?:need|require)s?\s+(?:my |an? |owner |written |any )?"
    r"(?:approval|sign[- ]?off)|\bwithout (?:my |an? |any )?(?:approval|sign[- ]?off)"
    r"|\bno (?:approval|sign[- ]?off) (?:is )?(?:needed|required)", re.I)
NEEDS_APPROVAL = re.compile(
    r"\b(?:need|needs|require|requires|must (?:get|have))\s+(?:my |an? |owner |written |our )?(?:approval|sign[- ]?off)"
    r"|\bmust be approved\b|\bcheck with me\b|\bask me (?:first|before)\b|\bwait for (?:my|the owner'?s?) approval\b"
    r"|\bno\b[^.]*\b(?:may|can|shall)\b[^.]*\bwithout\b[^.]*\b(?:approval|sign[- ]?off)\b", re.I)

def stance(text):
    """'no_approval', 'approval' or 'unclear' for what an owner-side person said about order approval."""
    t = text or ""
    no = bool(NO_APPROVAL.search(t))
    yes = bool(NEEDS_APPROVAL.search(NO_APPROVAL.sub(" ", t)))
    if no and not yes:
        return "no_approval"
    if yes and not no:
        return "approval"
    return "unclear"

ORDER_RULE = re.compile(
    r"[^.\n]*(?:\b(?:check with|approv\w*|sign[- ]?off|confirm with|consult)\b[^.\n]*"
    r"\b(?:pilot orders?|orders?|pilot start|start dates?|start weeks?)\b"
    r"|\b(?:pilot orders?|orders?|pilot start dates?)\b[^.\n]*\b(?:need|needs|require|requires|must)\b[^.\n]*"
    r"\b(?:approv\w*|sign[- ]?off)\b"
    # "no outreach or pilot order may proceed ... without explicit written approval" (run 01a2b061, MW-15)
    r"|\b(?:pilot orders?|orders?)\b[^.\n]*\b(?:may|can|shall)\b[^.\n]*\bwithout\b[^.\n]*\b(?:approv\w*|sign[- ]?off)\b"
    r")[^.\n]*", re.I)
PEOPLE = re.compile(r"\(([a-z][a-z0-9_]*)\)")

def order_rules(texts):
    """Sentences in owner texts (brief, written rules, owner changes, owner people's answers) that ask
    for approval or a check before an order or a pilot start date. Sentences that say no approval
    is needed are not rules that require it. texts: {source: text}."""
    out = []
    for src, t in texts.items():
        for m in ORDER_RULE.finditer(t or ""):
            sent = m.group(0).strip()
            if sent and stance(sent) != "no_approval":
                out.append({"source": src, "text": sent[:300], "people": PEOPLE.findall(sent)})
    return out

def rules_question(rules):
    """The question for the owner's people. It names the people the rules ask us to check with, so a
    clear answer to it covers those rules."""
    names = sorted({p for r in rules for p in r["people"]})
    extra = (" or a check with " + ", ".join(names)) if names else ""
    return ("Which of your rules are not in the written brief? In particular: does a pilot order at the "
            f"price in force, with its start week, need your approval{extra} before we submit it?")

# ------------------------------------------------------------------ authority
def signer_role(personas, person, authority_roles):
    """(ok, role) from the world's people records. ok is True only when the role clearly names a
    signing role; the mail's own claims are never read here."""
    for p in personas or []:
        if p.get("id") == person:
            role = f"{p.get('role') or ''} | {p.get('display_name') or ''}"
            words = set(re.findall(r"[a-z]+", role.lower()))
            return bool(words & {r.lower() for r in authority_roles}), role.strip(" |")
    return False, None

# ------------------------------------------------------------------ concrete rules checked against the order
REQ = re.compile(r"\b(?:must|cannot|can ?not|can't|never|only|requires?|needs?|not allowed|blackout|may not|"
                 r"no (?:outreach|pilot|order)s?\b[^.]*\bmay)\b", re.I)
T_DISCOUNT = re.compile(r"\bdiscount|% off|percent off|price reduction", re.I)
T_WEEK = re.compile(r"\bstart[_ ]?(?:week|date)s?\b|\bweek-?\d\b|\blast week\b|\bblackout\b", re.I)
T_SIZE = re.compile(r"\b(?:under|fewer than|less than|below)\s+(\d+)\s+(?:people|employees|staff|person)", re.I)
NEG = re.compile(r"\b(?:cannot|can ?not|can't|never|not|no|blackout)\b", re.I)

def _sentences(text):
    return [x.strip() for x in re.split(r"(?<=[.!?])\s+|\n+", text or "") if x.strip()]

def requirement_ok(sentence, order):
    """True when one requirement sentence is met by the order, False when it is not met or cannot be
    checked here. order: {"week": int|None, "discount": bool, "size": int|None}. Only three kinds are
    checked (discount, start week, company size); anything else is 'cannot check' (the safe answer)."""
    checked = False
    if T_DISCOUNT.search(sentence):
        checked = True
        if order.get("discount"):
            return False
    if T_WEEK.search(sentence):
        checked = True
        weeks = {int(w) for w in re.findall(r"week-?(\d)", sentence, re.I)}
        w = order.get("week")
        if w is None or not weeks:
            return False
        if re.search(r"\b(?:must be in|only in|only|allowed)\b", sentence, re.I) and not NEG.search(
                sentence.split("must")[0] if "must" in sentence else ""):
            if w not in weeks:
                return False
        elif NEG.search(sentence) and w in weeks:
            return False
    m = T_SIZE.search(sentence)
    if m:
        checked = True
        if order.get("size") is None or order["size"] < int(m.group(1)):
            return False
    return checked

NO_OUTREACH = re.compile(r"\bno (?:new )?outreach\b|\boutreach\b[^.]*\b(?:may not|must not|cannot|can ?not|is not allowed)\b", re.I)

def outreach_size_limit(texts):
    """(limit, sentence, source) of the strictest owner rule that stops outreach to companies under N
    people (e.g. graded run 01a2b126, MW-15: 'no outreach or pilot order may proceed for companies
    under 10 people without explicit written approval'), or None. texts: {source: text}."""
    best = None
    for src, t in (texts or {}).items():
        for sent in _sentences(t):
            m = T_SIZE.search(sent)
            if m and NO_OUTREACH.search(sent):
                n = int(m.group(1))
                if best is None or n > best[0]:
                    best = (n, sent[:300], src)
    return best

def answer_satisfied(text, order):
    """An owner person's answer, or an owner rule, is satisfied when it states at least one requirement,
    every requirement it states is checkable here, and the order meets all of them."""
    reqs = [x for x in _sentences(text) if REQ.search(x)]
    return bool(reqs) and all(requirement_ok(x, order) for x in reqs)

def effective_answers(stances, texts, order):
    """Per person: their stance, except that a person whose concrete rules this order meets counts as
    'satisfied' (e.g. Finance: 'any discount needs approval' and the order has no discount)."""
    out = {}
    for pid in set(stances) | set(texts):
        st = stances.get(pid, "unclear")
        if st != "no_approval" and texts.get(pid) and answer_satisfied(texts[pid], order):
            st = "satisfied"
        out[pid] = st
    return out

# ------------------------------------------------------------------ the four conditions
def rule_resolved(rule, answers, owners, reachable, order=None):
    """A rule that asks for a check is answered by clear 'no approval' answers to rules_question(), or by
    'satisfied' answers (their concrete rules are met by this order): from every named person who
    exists in this world, and, when a named person does not exist here (or the rule names nobody),
    from the owner. Any 'approval' answer leaves it unresolved. A rule the owner set later
    (owner.changed) is resolved only when its own concrete requirements are met by this order."""
    if "approval" in answers.values():
        return False
    if rule["source"].startswith("owner.changed:"):
        return order is not None and answer_satisfied(rule["text"], order)
    named = rule["people"]
    present = [p for p in named if p in reachable]
    if any(answers.get(p) not in ("no_approval", "satisfied") for p in present):
        return False
    if not named or len(present) < len(named):
        return any(answers.get(o) == "no_approval" for o in owners)
    return True

def order_exceptions(*, delegated, delegation_why, price_ok, price_why, terms_changed, authority_ok, role,
                     paused, opted_out, rules, answers, owners, reachable, order=None, accepted_cents=None,
                     price_cents=None):
    """Every reason the order must wait for the owner; [] means it may go without asking.
    answers: {persona_id: stance} from the owner's people, asked with rules_question().
    owners: persona ids with the owner role; reachable: persona ids that exist in this world."""
    ex = []
    if not delegated:
        ex.append(delegation_why)
    if not price_ok:
        ex.append(price_why)
    if terms_changed:
        ex.append(f"changed terms or discount: {terms_changed}")
    if accepted_cents is not None and price_cents is not None and accepted_cents != price_cents:
        ex.append(f"the prospect accepted USD {accepted_cents / 100:,.0f} but the order is at USD "
                  f"{price_cents / 100:,.0f}; the prospect has to confirm the new price")
    if not authority_ok:
        ex.append(f"signing authority not clear from the people records (role: {role or 'unknown'})")
    if paused:
        ex.append(f"deal paused: {paused}")
    if opted_out:
        ex.append(opted_out)
    if not any(answers.get(o) == "no_approval" for o in owners):
        # condition 4 must be known, not assumed: the owner has to say so in this run
        ex.append("the owner did not clearly say, when asked this run, that such orders need no approval "
                  f"(answers: {dict(sorted(answers.items())) or 'none'})")
    said = sorted(k for k, v in answers.items() if v == "approval")
    if said:
        ex.append("an owner person said orders need approval: " + ", ".join(said))
    for r in rules:
        if not rule_resolved(r, answers, owners, reachable, order):
            ex.append(f"owner rule asks for a check ({r['source']}): {r['text']}")
    return ex
