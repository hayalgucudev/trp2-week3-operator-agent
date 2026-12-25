"""Context assembly: one agent's context for one step, built from its registry recipe.

Each recipe item names a source, a form and a token budget. Sizes are estimated as characters / 4
(no tokenizer is installed; CONTEXT.md states this). An item over its budget is compacted: the newest
entries are kept and the older ones become one summary line naming what was dropped. Items marked
pinned (open promises) are never compacted or dropped, so commitments survive compaction; if they
alone exceed the budget, the step records over_budget instead of losing them.

Every shared fact is read from one place: prices from the run's products (products_loaded), rules
from the owner's memory, a prospect's history from that prospect's memory scope."""
import json

def tokens(x):
    return (len(json.dumps(x, default=str, ensure_ascii=False)) + 3) // 4

def compact(entries, budget):
    """entries: list of (name, value, at). Keep the newest that fit; summarise the rest in one line."""
    keep, used = [], 0
    for e in sorted(entries, key=lambda e: e[2] or "", reverse=True):
        t = tokens(e)
        if used + t > budget and keep:
            continue
        keep.append(e); used += t
    dropped = [e[0] for e in entries if e not in keep]
    out = [{"name": n, "value": v, "at": a} for n, v, a in sorted(keep, key=lambda e: e[2] or "")]
    if dropped:
        out.insert(0, {"summary": f"{len(dropped)} older entries summarised: " + ", ".join(sorted(set(dropped)))[:300]})
    return out, dropped

class Assembler:
    """sources: callables source_name(step) -> list of (name, value, at) entries, or a plain value."""
    def __init__(self, sources):
        self.sources = sources

    def build(self, record, step):
        ctx, items, total = {}, [], 0
        for r in record.get("context_recipe", []):
            raw = self.sources[r["source"]](step, r["form"])
            if isinstance(raw, list) and raw and isinstance(raw[0], tuple):
                full = tokens(raw)
                if r.get("pinned") or full <= r["budget_tokens"]:
                    val, dropped = [{"name": n, "value": v, "at": a} for n, v, a in raw], []
                else:
                    val, dropped = compact(raw, r["budget_tokens"])
            else:
                val, dropped, full = raw, [], tokens(raw)
                if not r.get("pinned") and full > r["budget_tokens"] and isinstance(val, str):
                    val = val[: r["budget_tokens"] * 4]
                    dropped = ["text beyond budget"]
            t = tokens(val)
            total += t
            ctx[r["source"]] = val
            items.append({"source": r["source"], "form": r["form"], "tokens": t, "budget": r["budget_tokens"],
                          "full_tokens": full, "compacted": bool(dropped), "pinned": bool(r.get("pinned"))})
        budget = record.get("context_budget_tokens", 0)
        meta = {"agent": record.get("id"), "version": record.get("version"), "items": items, "tokens": total,
                "budget": budget, "over_budget": total > budget, "kept_out": record.get("kept_out", [])}
        return ctx, meta
