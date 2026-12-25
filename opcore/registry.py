"""Registries (agents, owners, products) checked against their JSON Schemas before any agent reads them.

The validator covers the JSON Schema subset the schemas in registries/schemas use: type, required,
properties, additionalProperties, items, enum, minItems, minimum, maximum, pattern, minLength.
An entry that fails its schema is never used: load() raises, and callers fall back to a safe
configuration that only escalates (see opcore/config.py)."""
import json, re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REG = ROOT / "registries"
TYPES = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float), "boolean": bool}

def errors(value, schema, path="$", root=None):
    root = root if root is not None else schema
    if "$ref" in schema:                       # only local refs: #/definitions/<name>
        name = schema["$ref"].split("/")[-1]
        return errors(value, root["definitions"][name], path, root)
    out = []
    t = schema.get("type")
    if t:
        ok = isinstance(value, TYPES[t]) and not (t in ("integer", "number") and isinstance(value, bool))
        if not ok:
            return [f"{path}: expected {t}"]
    if "enum" in schema and value not in schema["enum"]:
        out.append(f"{path}: {value!r} not in {schema['enum']}")
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            out.append(f"{path}: shorter than {schema['minLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            out.append(f"{path}: does not match {schema['pattern']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            out.append(f"{path}: below {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            out.append(f"{path}: above {schema['maximum']}")
    if isinstance(value, dict):
        for k in schema.get("required", []):
            if k not in value:
                out.append(f"{path}: missing {k}")
        props = schema.get("properties", {})
        for k, v in value.items():
            if k in props:
                out += errors(v, props[k], f"{path}.{k}", root)
            elif schema.get("additionalProperties") is False:
                out.append(f"{path}: unknown field {k}")
            elif isinstance(schema.get("additionalProperties"), dict):
                out += errors(v, schema["additionalProperties"], f"{path}.{k}", root)
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            out.append(f"{path}: fewer than {schema['minItems']} items")
        if "items" in schema:
            for i, v in enumerate(value):
                out += errors(v, schema["items"], f"{path}[{i}]", root)
    return out

def schema(name):
    return json.loads((REG / "schemas" / f"{name}.schema.json").read_text(encoding="utf-8-sig"))

def load(name, path=None):
    """Read registries/<name>.json and check it against registries/schemas/<name>.schema.json.
    Returns the parsed document; raises ValueError with every problem found."""
    p = Path(path) if path else REG / f"{name}.json"
    doc = json.loads(p.read_text(encoding="utf-8-sig"))
    errs = errors(doc, schema(name))
    if errs:
        raise ValueError(f"{p.name} fails its schema: " + "; ".join(errs[:12]))
    return doc

def resolve_agents(doc):
    """Agent records with inheritance: an instance names its base and overrides only what differs.
    Fields marked 'locked' in the base (rules every agent must keep) cannot be overridden."""
    base = {b["id"]: b for b in doc.get("bases", [])}
    out = {}
    for a in doc["agents"]:
        b = base.get(a.get("base"), {})
        merged = {**{k: v for k, v in b.items() if k not in ("id", "locked")}, **a}
        for k in b.get("locked", []):
            if k in a and a[k] != b[k]:
                raise ValueError(f"agent {a['id']} may not override locked field {k} of base {b['id']}")
            merged[k] = b[k]
        out[a["id"]] = merged
    return out
