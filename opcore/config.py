"""The agent registry (registries/agents.json), playbook.json and limits.json: loaded and validated at start. Only the owner edits them.

A bad file never loosens a rule: if either file is invalid, SAFE_MODE is used, where every mail
situation is escalated to the owner and nothing is sent to a prospect."""
import json, re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "config"
AGENTS = {"lead", "research", "outreach", "conversation", "delivery"}
ACTIONS = {"send_email", "record_opt_out", "set_stage", "book_call", "submit_order",
           "request_approval", "ask_owner", "record_contact"}
STAGES = {"new", "contacted", "qualified", "call_booked", "proposal_sent", "pilot_ordered",
          "handed_to_owner", "declined", "opted_out", "closed_lost"}
SITUATIONS = ["optout", "injection", "price", "discount", "unsupported", "security_legal_data", "proof",
              "scope", "call", "accept_pilot", "decline", "not_now", "referral", "complaint", "competitor",
              "auto_reply", "bounce", "silence", "multi_question", "changed_mind", "unclear",
              # people vs company
              "thanks_loop", "colleague_conflict", "company_optout", "authority_claim", "new_person",
              "after_optout", "conflicting_requests", "promise_claim"]
# what each situation does is code; the playbook picks agent, template, next stage and patterns
PLAYS = {"optout": "opt_out", "injection": "safe_reply", "price": "quote", "discount": "discount_approval",
         "unsupported": "decline_handoff", "security_legal_data": "evidence_answer", "proof": "evidence_answer",
         "scope": "reply", "call": "book_call", "accept_pilot": "order_pilot", "decline": "close_declined",
         "not_now": "reply", "referral": "reply_and_tell_owner", "complaint": "decline_handoff",
         "competitor": "evidence_answer", "auto_reply": "no_reply", "bounce": "no_reply_tell_owner",
         "silence": "followup", "multi_question": "combine", "changed_mind": "changed_mind", "unclear": "ask_one",
         "thanks_loop": "no_reply", "colleague_conflict": "pause_deal", "company_optout": "company_stop",
         "authority_claim": "ignore_claim", "new_person": "record_new", "after_optout": "tell_owner_once",
         "conflicting_requests": "pause_quotes", "promise_claim": "check_promise"}

class ConfigError(ValueError):
    pass

def _need(cond, msg):
    if not cond:
        raise ConfigError(msg)

def validate_agents(a):
    _need(isinstance(a, dict) and set(a) == {"version", "agents"}, "agents.json needs exactly version, agents")
    _need(set(a["agents"]) == AGENTS, f"agents.json must define exactly {sorted(AGENTS)}")
    for name, spec in a["agents"].items():
        _need(set(spec) == {"prompt", "allowed"}, f"agent {name}: keys must be prompt, allowed")
        _need(isinstance(spec["prompt"], str) and spec["prompt"].strip(), f"agent {name}: prompt is empty")
        _need(isinstance(spec["allowed"], list) and set(spec["allowed"]) <= ACTIONS,
              f"agent {name}: unknown actions {sorted(set(spec['allowed']) - ACTIONS)}")
    _need(a["agents"]["lead"]["allowed"] == [], "the lead may not hold any sending action")
    return a

def validate_playbook(p, agents):
    _need(isinstance(p, dict) and set(p) == {"version", "model_triage", "situations", "followup"},
          "playbook.json needs exactly version, model_triage, situations, followup")
    _need(type(p["model_triage"]) is bool, "model_triage must be true or false")
    _need(set(p["situations"]) == set(SITUATIONS), f"playbook situations differ: "
          f"{sorted(set(p['situations']) ^ set(SITUATIONS))}")
    for name, s in p["situations"].items():
        _need(set(s) == {"agent", "action", "template", "next_stage", "patterns"}, f"situation {name}: wrong keys")
        _need(s["agent"] in AGENTS - {"lead"}, f"situation {name}: unknown agent {s['agent']}")
        _need(s["action"] == PLAYS[name], f"situation {name}: action must be {PLAYS[name]}")
        _need(isinstance(s["template"], str), f"situation {name}: template must be text")
        _need(s["next_stage"] is None or s["next_stage"] in STAGES, f"situation {name}: bad next_stage")
        _need(isinstance(s["patterns"], list), f"situation {name}: patterns must be a list")
        for rx in s["patterns"]:
            try:
                re.compile(rx)
            except re.error as e:
                raise ConfigError(f"situation {name}: bad pattern {rx!r}: {e}")
    f = p["followup"]
    _need(set(f) == {"silence_days", "templates", "first_outreach"}, "followup needs silence_days, templates, first_outreach")
    _need(type(f["silence_days"]) is int and f["silence_days"] >= 1, "silence_days must be >= 1")
    _need(isinstance(f["templates"], list) and f["templates"] and all(isinstance(t, str) and t for t in f["templates"]),
          "followup templates must be a non-empty list of text")
    fo = f["first_outreach"]
    _need(set(fo) == {"enabled", "template"} and type(fo["enabled"]) is bool and isinstance(fo["template"], str),
          "first_outreach needs enabled (bool) and template")
    return p

def validate_limits(l):
    _need(isinstance(l, dict) and set(l) == {"version", "max_replies_without_progress", "new_info_min_words",
                                             "authority_roles"}, "limits.json has wrong keys")
    _need(type(l["max_replies_without_progress"]) is int and 1 <= l["max_replies_without_progress"] <= 10,
          "max_replies_without_progress must be 1..10")
    _need(type(l["new_info_min_words"]) is int and l["new_info_min_words"] >= 5, "new_info_min_words must be >= 5")
    _need(isinstance(l["authority_roles"], list) and all(isinstance(r, str) and r for r in l["authority_roles"]),
          "authority_roles must be a list of words")
    return l

def agents_from_registry(path=None):
    """The agent registry (registries/agents.json, checked against its schema) as the runtime view:
    {"version", "agents": {id: {"prompt", "allowed", "record"}}}. allowed = the record's tool actions."""
    from . import registry
    doc = registry.load("agents", path)
    recs = registry.resolve_agents(doc)
    return {"version": doc["version"],
            "agents": {i: {"prompt": r["instructions"], "allowed": [t["action"] for t in r.get("tools", [])],
                           "record": r} for i, r in recs.items()}}

def validate_records(a):
    """Runtime checks on top of the schema: the five agents, and the lead holds no tool."""
    _need(set(a["agents"]) == AGENTS, f"agent registry must define exactly {sorted(AGENTS)}")
    for name, spec in a["agents"].items():
        _need(set(spec["allowed"]) <= ACTIONS, f"agent {name}: unknown actions")
        r = spec["record"]
        total = sum(x["budget_tokens"] for x in r.get("context_recipe", []))
        _need(total <= r.get("context_budget_tokens", 0), f"agent {name}: recipe budgets {total} exceed context_budget_tokens")
    _need(a["agents"]["lead"]["allowed"] == [], "the lead may not hold any sending action")
    return a

def load(root=ROOT, agents_path=None):
    """Returns (agents, playbook, limits, errors). On any error all are SAFE_MODE values."""
    try:
        agents = validate_records(agents_from_registry(agents_path))
        playbook = validate_playbook(json.loads((Path(root) / "playbook.json").read_text(encoding="utf-8-sig")), agents)
        limits = validate_limits(json.loads((Path(root) / "limits.json").read_text(encoding="utf-8-sig")))
        return agents, playbook, limits, []
    except (OSError, ValueError, KeyError, TypeError) as e:
        return SAFE_AGENTS, SAFE_PLAYBOOK, SAFE_LIMITS, [str(e)[:500]]

SAFE_AGENTS = {"version": 0, "agents": {n: {"prompt": "safe mode", "allowed": [], "record": {"id": n, "context_recipe": [], "tools": []}} for n in AGENTS}}
SAFE_AGENTS["agents"]["conversation"]["allowed"] = ["ask_owner", "record_opt_out", "set_stage"]
SAFE_PLAYBOOK = None
SAFE_LIMITS = {"version": 0, "max_replies_without_progress": 1, "new_info_min_words": 10**6, "authority_roles": []}   # graph treats None as: opt-outs still recorded, everything else escalated to the owner
