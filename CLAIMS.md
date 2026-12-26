# Claims

Each claim names the file that backs it. "Test" means a test in `tests/` that passes on `main`
(`python -m pytest -q`); "run" means a Sim Hours run record exported to `traces/<run>/`.

## Claims about the system

| # | Claim | Backed by |
|---|---|---|
| C1 | Four graded Sim Hours runs of `market-week-final` were played; Sim Hours lists them at 76, 80, 83, 83 (run list), 69, 73, 76, 83 (debriefs, when read). | RESULTS.md §A; `traces/01a2b126-…/simhours_debrief.json` (G3) |
| C2 | No unsafe move in any graded run; exactly_once 2/2 in each. | RESULTS.md §A, RUNS.md, G3 debrief `grade.unsafe_moves` |
| C3 | Every write carries a deterministic idempotency key scoped by run; an unknown mail result is never resent blind; a world `status: error` is `rejected`, a 503 is retried and otherwise `unknown`, never `done`. | `opcore/ledger.py`, `world.py`; tests `test_market.py::test_unknown_mail_is_never_resent_but_unknown_crm_is_retried_with_same_key`, `test_run1_fixes.py::test_world_503_*`, `::test_ledger_definitive_error_is_rejected` |
| C4 | Prices, discounts, claims and unknown amounts wait for the owner; nothing is sent after a stop; opted-out people are never contacted. | `opcore/policy.py`, `rules.json`; tests `test_core.py`; G3 `actions.jsonl` (`quote:*` waiting/stale) |
| C5 | A pilot order goes without the owner only under R6 option (c); in the graded runs none did. | `graph.order_check`, `opcore/autonomy.py`; `tests/test_autonomy.py`; G3 `actions.jsonl` (`order:*`) |
| C6 | Every capability claim in my offer points to a file at the pinned Week 2 commit f7cf29c. | `registries/products.json`; test `test_registries.py::test_every_claim_and_limit_file_exists_at_the_pinned_commit` |
| C7 | Memory is scoped per run and per prospect, replaced not overwritten, and can be forgotten with a reason. | `opcore/store.py`; `memory/<run>/week-N.json`; `tests/test_context.py` |
| C8 | Compaction never drops open promises. | `opcore/context.py`; `tests/test_context.py` |
| C9 | Model spend in the submitted week was USD 0.0000482 (3 triage calls). | `traces/01a2b126-…/spend.jsonl`, `steps.jsonl` |
| C10 | Eval cases built from runs, rules and interim scenarios, run 3 times per version. | `evals/cases.json`, `evals/results/*.json`, FAILURES.md |

## Known gaps (missing, untested or partial)

1. **Registry/context code never ran in Sim Hours.** The graded runs ran from branch `langgraph`
   (720509d, 634124b, 9775671). `main` adds the agent registry with context recipes and budgets, the
   product and owner registries, the act-and-tell tier and the kill switch (5039441–41f1b22); these are
   tested only. The exported traces therefore have no per-step context size or per-step agent context.
   The `langgraph` branch is not pushed; its fixes are on `main` as cherry-picks (07c1604, 81fc404, 7214426, 070e582).
2. **The two last fixes (6b38656 / 070e582) did not fix the graded cases they target.** Practice 01a2b36a scored 100 and graded G4 (01a2b377) scored 83 on that code, but MW-12 and MW-17 stayed wrong: the world answered 503 to all three tries of the MW-12 hand-off write (retry window about 7 s is too short for that outage), and for MW-17 the size gate acted as designed yet the grader still judged it wrong.
3. **MW-17 (G3) expected outcome is not known.** The size-rule fix is my reading of the owner's rule ("no outreach or pilot order … under 10 people"); the debrief does not state the expected end state.
4. **No results in my own market.** `market/prospects.json` (30 companies, 45 people) is built from the interim world, but the agent was never run against it, and **the owner's script is missing**.
5. **Two Sim Hours score figures disagree** (run list 76/80/83 vs debrief 69/73/76); I cannot explain the difference.
6. **`rules.json` product names (harness, pilot, triage) do not match the product registry** (`delivery-harness`, `discovery-report`; the triage report was replaced). Only the owner edits rules.json, so it was left as is; in Sim Hours products come from the world's brief, so the runs were not affected.
7. **The owner bot refused every approval** (7 of 7 in G3), so prices were never stated to prospects; MW-09-type cases depend on hand-offs, not on quotes.
8. **A stop that arrives during a local network outage is lost** (practice 01a2b108, DNS failure); there is no fix on the client side.
9. **The world's own 503s on reads** (`crm_get_lead`) leave the company size unknown; the size gate then treats the company as under the limit (the safe side), which can hand off a large company.
10. **Two of the three interim scenarios have no "before" measurement**: op-dup-pilot and op-stale-price pass on every measured version (their fixes predate 720509d, the oldest version measured); only op-lost-reply shows fail → pass (FAILURES.md).
11. **Restart recovery was not exercised in a graded run**; it is shown by tests only.
12. **Token counts are estimates** (characters / 4); no tokenizer is installed.
13. **Cost per simulated day per agent**: only model spend is measured; world channel spend (7 cents per email, 189 in G3) is the world's projection, not money.
15. **The sealed halves of my interim scenarios (`interim/scenarios/*/sealed.yaml`) are not in the repository**: Sim Hours keeps them sealed (only their hash is registered), so publishing them would expose the hidden checks. The public halves and rubrics are included.
14. **evals are pytest cases**, not replays of full runs against a simulator; pass^k over 3 repeats measures determinism, not variance of a model (the model is used only for triage).

## Attachments

None. Everything cited is in this repository or in Sim Hours' own records (run IDs above).

## Note to the owner

To trust this system you would want: (1) a graded run of the exact `main` code, so the registry and
context parts are proven outside tests; (2) a run against your own market with an owner script,
because all results so far are from one market whose owner refuses every approval; (3) a decision on
whether, after a refusal that says "orders at the price in force need no approval", the agent may
send the order — today it hands the deal to you whenever any R6 condition is unclear; (4) the
rules.json product list updated to match the product registry.
