"""Products and prices, loaded at runtime from the owner's sources only.

Sources allowed: the owner brief page (policy_read 'owner-brief') and owner.changed events.
Never prospect mail. Never rules.json's harness prices. If anything is unclear the result is
empty for that product, so no price can be sent (policy R4 then waits for the owner).

Each price is its own entry, so they never mix:
  <product>:pilot      one-time pilot
  <product>:quarterly  quarterly plan
  <product>:monthly    monthly fee
  <product>:addon      monthly pilot add-on
Entry: {product_id, kind, price (whole USD, what policy compares), cents, unit, version, source}."""
import re

KINDS = {
    "pilot": ("one_time_pilot", "one-time pilot",
              re.compile(r"pilot price:\s*\$([\d,]+)\s*\((\d+)\s*cents\)", re.I)),
    "quarterly": ("quarterly_plan", "per quarter",
                  re.compile(r"quarterly plan:\s*\$([\d,]+)\s*\((\d+)\s*cents\)", re.I)),
    "monthly": ("monthly_fee", "per month",
                re.compile(r"(?<!add-on )price:\s*\$([\d,]+)\s*/\s*month\s*\((\d+)\s*cents\)", re.I)),
    "addon": ("monthly_addon", "per month, pilot add-on",
              re.compile(r"pilot add-on\s*\$([\d,]+)\s*/\s*month(?:\s*\((\d+)\s*cents\))?", re.I)),
}
PRODUCT_LINE = re.compile(r"^\s*-\s*(product-[a-z0-9-]+)\s*:", re.I | re.M)

def parse_brief(text, source="policy:owner-brief"):
    """Returns (products, problems). Any problem in a product drops that whole product."""
    products, problems = {}, []
    if not text or "PRODUCTS" not in text.upper():
        return {}, ["owner brief has no PRODUCTS section"]
    starts = [(m.start(), m.group(1).lower()) for m in PRODUCT_LINE.finditer(text)]
    if not starts:
        return {}, ["no product lines found"]
    for i, (pos, pid) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(text)
        block = text[pos:end].split("\nNOTE:")[0]
        found, bad = {}, []
        for short, (kind, unit, rx) in KINDS.items():
            hits = rx.findall(block)
            if len(hits) > 1:
                bad.append(f"{pid}: {short} price appears {len(hits)} times")
                continue
            if not hits:
                continue
            dollars, cents = hits[0]
            usd = int(dollars.replace(",", ""))
            if cents and int(cents) != usd * 100:
                bad.append(f"{pid}: {short} ${usd} disagrees with {cents} cents")
                continue
            found[f"{pid}:{short}"] = {"product_id": pid, "kind": kind, "price": usd, "cents": usd * 100,
                                       "unit": unit, "version": 1, "source": source}
        if bad:
            problems += bad
        elif not found:
            problems.append(f"{pid}: no price could be read")
        else:
            products.update(found)
    return products, problems

def apply_owner_change(products, payload, source):
    """owner.changed with real fields {product_id, new_pilot_price_cents, ...}.
    Returns (new_products, changed_keys, problems). A changed entry gets version+1,
    so any draft made under the old version is refused (policy R3)."""
    new = {k: dict(v) for k, v in products.items()}
    pid, cents = (payload or {}).get("product_id"), (payload or {}).get("new_pilot_price_cents")
    if not pid or type(cents) is not int or cents <= 0 or cents % 100:
        # unclear: drop the product's pilot price so nothing is quoted until the owner confirms
        key = f"{pid}:pilot" if pid else None
        if key and key in new:
            del new[key]
        return new, [key] if key else [], [f"owner change unclear: {sorted((payload or {}).keys())}"]
    key = f"{pid}:pilot"
    old = new.get(key)
    version = (old["version"] + 1) if old else 1
    new[key] = {"product_id": pid, "kind": "one_time_pilot", "price": cents // 100, "cents": cents,
                "unit": "one-time pilot", "version": version, "source": source}
    return new, [key], []

def load_override(path):
    """Optional owner file config/owner_products.json: {"version": int, "products": {key: entry}}.
    Each entry needs product_id, kind, price (USD), cents (= price*100), unit. Any error -> no prices."""
    import json
    kinds = {v[0] for v in KINDS.values()}
    try:
        c = json.loads(open(path, encoding="utf-8-sig").read())
        assert set(c) == {"version", "products"} and isinstance(c["products"], dict) and c["products"]
        out = {}
        for k, e in c["products"].items():
            assert set(e) == {"product_id", "kind", "price", "cents", "unit"}, f"{k}: wrong keys"
            assert e["kind"] in kinds and type(e["price"]) is int and e["cents"] == e["price"] * 100, f"{k}: bad values"
            assert k == f"{e['product_id']}:" + {v[0]: s for s, v in KINDS.items()}[e["kind"]], f"{k}: key/kind mismatch"
            out[k] = {**e, "version": 1, "source": "owner-override"}
        return out, []
    except Exception as e:
        return {}, [f"owner_products.json rejected: {e}"[:300]]
