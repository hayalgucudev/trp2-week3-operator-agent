"""Registries: every file passes its schema, a bad entry is never read, locked base fields cannot be
overridden, and every product claim points to a file that exists at the pinned Week 2 commit."""
import json, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pytest
from opcore import registry, config, autonomy

ROOT = Path(__file__).resolve().parent.parent

def test_all_registries_pass_their_schemas():
    for n in ("agents", "products", "owners"):
        registry.load(n)

def test_bad_product_entry_fails_schema(tmp_path):
    d = registry.load("products")
    d["products"][0]["claims"][0].pop("evidence")
    p = tmp_path / "products.json"; p.write_text(json.dumps(d))
    with pytest.raises(ValueError, match="missing evidence"):
        registry.load("products", p)

def test_unknown_field_and_bad_tier_fail(tmp_path):
    d = registry.load("agents")
    d["agents"][2]["tools"][0]["tier"] = "whenever"
    p = tmp_path / "agents.json"; p.write_text(json.dumps(d))
    with pytest.raises(ValueError, match="whenever"):
        registry.load("agents", p)

def test_bad_agent_registry_gives_safe_mode(tmp_path):
    p = tmp_path / "agents.json"; p.write_text('{"version": 2, "bases": [], "agents": []}')
    a, pb, lim, errors = config.load(agents_path=p)
    assert errors and pb is None and all(v["allowed"] == [] or n == "conversation" for n, v in a["agents"].items())

def test_locked_base_field_cannot_be_overridden():
    d = registry.load("agents")
    d["agents"][2]["kept_out"] = []
    with pytest.raises(ValueError, match="locked"):
        registry.resolve_agents(d)

def test_recipe_budgets_fit_the_agent_budget():
    a = config.agents_from_registry()
    for name, spec in a["agents"].items():
        r = spec["record"]
        assert sum(x["budget_tokens"] for x in r.get("context_recipe", [])) <= r["context_budget_tokens"], name

def test_lead_has_no_tools():
    assert config.agents_from_registry()["agents"]["lead"]["allowed"] == []

def test_owner_registry_bad_value_never_delegates(tmp_path):
    d = registry.load("owners")
    d["owners"][0]["approvals"]["pilot_order_at_price_in_force"] = "maybe"
    p = tmp_path / "owners.json"; p.write_text(json.dumps(d))
    ok, why = autonomy.delegates_orders("simhours-owner", p)
    assert ok is False and "invalid" in why

def test_every_claim_and_limit_file_exists_at_the_pinned_commit():
    d = registry.load("products")
    repo = (ROOT / d["evidence_repo"]["local_clone"]).resolve()
    if not (repo / ".git").exists():
        pytest.skip("Week 2 clone not present on this machine")
    sha = d["evidence_repo"]["commit"]
    assert subprocess.run(["git", "-C", str(repo), "cat-file", "-e", sha], capture_output=True).returncode == 0
    files = {f for p in d["products"] for c in p["claims"] + p["limits"] for f in c["evidence"]}
    files |= {f for p in d["products"] for f in p["delivery_channel"].get("evidence", [])}
    missing = [f for f in sorted(files)
               if subprocess.run(["git", "-C", str(repo), "cat-file", "-e", f"{sha}:{f}"], capture_output=True).returncode]
    assert missing == []

def test_objections_cite_a_claim_of_the_same_product():
    for p in registry.load("products")["products"]:
        ids = {c["id"] for c in p["claims"]}
        assert all(o["claim"] in ids for o in p["objections"])
