# Context

Context is assembled per agent and step by `opcore/context.py` from the agent's `context_recipe` in
`registries/agents.json`. Sizes are estimated as characters / 4 (no tokenizer installed).

## Per agent

| Agent | What enters (source → form, token budget) | Total | Reads / writes memory | Kept out |
|---|---|---|---|---|
| lead | event → summary 200; pipeline → summary 600 | 1000 | reads work, business; writes work | mail bodies beyond the event summary, prices, secrets and tokens |
| research | event → full 400; owner_rules → full 1500; offer → full 400 | 2500 | reads business, prospect; writes business | other prospects' memory, secrets and tokens |
| outreach | prospect → latest 500; promises → full 300 (pinned); offer → summary 400; evidence → ids 200; situation → full 300 | 2000 | reads prospect, business; writes prospect, work | other prospects' memory, owner approval notes, secrets and tokens, raw world tool results |
| conversation | event → full 600; prospect → full 800; promises → full 300 (pinned); deal → full 300; offer → full 400; evidence → ids 200; situation → full 300 | 3000 | as outreach | as outreach |
| delivery | event → full 400; prospect → latest 400; deal → full 300; offer → full 400; approvals → full 300; situation → full 300 | 2200 | as outreach | as outreach |

The three prospect-facing agents share the base record `prospect-facing` (instructions, memory scopes,
kept-out list, which is locked). Source: `registries/agents.json` (version 2). **Gap:** this registry-driven assembly is on branch
`main` (commits 5039441–41f1b22); the graded Sim Hours runs ran from the earlier `langgraph` line, whose
graph builds each specialist's input directly (situations, the mail, one prospect's memory scope,
owner memory). So the exported run traces do not carry per-step context sizes; the assembly and
compaction are shown by tests only (`tests/test_context.py`). See CLAIMS.md.

## Where each shared fact lives (one place each)

- **Prices:** the run's products (`products_loaded`), versioned; rebuilt on each owner.changed.
- **Owner rules:** owner memory (`brief_text`, `rules_text`, `owner_rule:<source>`), read at send time.
- **A prospect's history:** that prospect's memory scope `<lead_id>|<person>`.
- **A company deal:** scope `deal:<lead_id>` (pauses, requests).
- **What was sent or ordered:** the ledger (`actions`), never memory.
- **Opt-outs:** the `optout` table, checked by policy before every send.

## Scoping, replacement, forgetting

Memory rows are `(run_id, scope, name, value, source, at)`. Remembering a name again replaces the old
row (`replaced_by`), so history is kept but only the latest is read. `forget` marks a row forgotten
with a reason (`opcore/store.py`). A new run never reads another run's memory.
`memory/<run>/week-N.json` shows memory as it stood at the end of each simulated week.

## Compaction keeps commitments

When a recipe item is over budget, the newest entries are kept and the older ones become one
summary line naming what was dropped. Items marked `pinned` (open promises) are never compacted or
dropped; if they alone exceed the budget the step records `over_budget` instead of losing them
(`tests/test_context.py`).
