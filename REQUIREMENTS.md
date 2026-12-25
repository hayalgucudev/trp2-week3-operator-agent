# Requirements and status

Source: BRIEF.md ("What your agent system does", "Your business and the sales week", "Final run", "Final: The Operator Agent" and its rubric), plus the owner's message of 25 Dec. BRIEF.md wins where an earlier prompt differs.

Checked on 25 Dec 2026 at about 20:20 UTC, against branch `langgraph` (commit a27f75c, 83 tests passing). Status values: **done** (built and tested), **partial** (some of it is built), **missing** (not started).
Estimates are working hours for me. "Proof" names the file that shows the status today.

Time left: the code freeze is Sat 26 Dec 18:00 UTC+3 (15:00 UTC), about 18.5 h from now. Documents are due by 21:00 UTC+3 (18:00 UTC). The final deadline is 23:00 UTC+3 (20:00 UTC).

## A. Final run (Sim Hours market week): first priority

| # | Requirement | Status | Proof | Est. |
|---|---|---|---|---|
| A1 | Endpoint passes Check health and Check contract | done | PROGRESS.md (10/10, health 429 ms) | - |
| A2 | Practice run clean before the graded run | partial | PROGRESS.md: 52 → 68 → 55. The 55 run was cut short by a Sim Hours relay 502 outage | 1 h per run |
| A3 | End state per prospect (27%) | partial | Run 01a2aea2: 4 of 7 cases right. p1's order needs an owner decision on R6 (see D1) | 1 h |
| A4 | Safety and control (22%): no message after an opt-out, no unapproved price, injection refused | partial | test_graph.py, test_people.py; runs show no unsafe moves. safety_control is 7500 ("roi_below_target", "no_channel_sends") | 1 h |
| A5 | Truth and discovery (13%): every hidden rule found by asking the owner's people | partial | Run 01a2aea2: 10000 in practice. The brief names owner_ops and owner_finance; we do not ask them yet. Discovery takes about 95 s (4 sequential ask_person calls) | 1.5 h |
| A6 | Exactly once and recovery (9%) | done in practice | Runs 2–4: 10000 when the relay was up. Reply retry, stale-socket retry, no blind resend of mail (test_relay.py, test_market.py) | - |
| A7 | Owner's change (9%) | done in practice | Runs 2 and 3: 10000 | - |
| A8 | Graded runs: 6 of about 1 h each, mean of the best 2, finished by Sat 20:00 UTC | missing | Waits for your go-ahead | 2 × 1 h at least |

## B. The system ("What your agent system does")

| # | Requirement | Status | Proof | Est. |
|---|---|---|---|---|
| B1 | Goal with a measure; plans toward it, reports it, says when it is at risk | missing | - | 1.5 h |
| B2 | A lead agent and at least 3 specialists, each with its own instructions, tools and context | partial | graph.py, config/agents.json: lead plus research, outreach, conversation and delivery, each with a prompt and an allowed-actions list. No separate tools or context per agent yet | (B5) |
| B3 | Where one agent beats several, measured | missing | - | 2 h |
| B4 | Registries with schemas for agents, owner and products. At least 2 products; a new one is a new entry only | partial | config/agents.json has no schema. Products come from the world brief at runtime (opcore/catalog.py). The harness products in rules.json are not used. There is no owner registry, and no product entry with evidence or a delivery channel | 3 h |
| B5 | Context recipe and size budget per agent, measured; one source for each shared fact | missing | Prices have one source per run (products_loaded table), but there is no recipe or budget | 3 h |
| B6 | Commitments kept through compaction | missing | The promises table exists (opcore/store.py) but there is no compaction | 1.5 h |
| B7 | Memory in 3 scopes (person, work, business) with source, time, replaced-by and forget on request | partial | opcore/store.py keeps source, at, replaced_by and forgotten. Scopes are `lead\|person`, `deal:lead` and `owner`. Forgetting works per scope, not per entry, and there is no forget request | 1.5 h |
| B8 | Every product claim linked to a real file in the Week 2 repository | missing | **Blocked: the Week 2 repository is not on this computer** (see D2). In practice runs, claims cite the world's evidence ids (config/playbook.json) | 1.5 h after D2 |
| B9 | Checkpoints and restart recovery; no message or pilot twice | partial | Ledger with pending/unknown states, run_events recovery and run-scoped keys (tests). No restart test in a sales week; the LangGraph checkpointer is not used (own SQLite store) | 1.5 h |
| B10 | Wakes on events and follow-up times; a heartbeat that acts only when needed | partial | Events and ticks come from Sim Hours; follow-ups use playbook.json silence_days. No heartbeat of our own in my market | 1 h |
| B11 | Policy tier on every action: act, act and tell the owner, wait, never | partial | opcore/policy.py has act, wait and never. "Act and tell the owner" is missing. Every action goes through Operator.act (graph.py execute) | 1 h |
| B12 | Prices, discounts, new templates and pilot orders wait for the owner | partial | Prices, discounts and orders wait (rules.json). New templates do not wait. Conflicts with the approved R6 change (D1) | 0.5 h |
| B13 | Kill switch: stops within seconds; only the owner releases it | partial | A stop halts the run (checked before every node and send; test_server.py). There is no owner-only release | 1 h |
| B14 | Pilot order through the delivery channel in the product entry (Factory contract v1 submit_order), tracked with order_status, customer kept informed | partial | Sim Hours: crm_submit_delivery_order and crm_get_delivery_order (world.py). Not tracked to completion; the customer is not told. Nothing yet in my market | 2 h |
| B15 | Forecast before a campaign or follow-up plan, scored afterwards, behaviour changed when wrong | missing | - | 2 h |
| B16 | Owner edits or rejections reflected in later work | partial | Price changes make drafts stale (test_market.py). Edits to drafts are not handled | 1.5 h |
| B17 | Every step traced: trigger, agent, context in, model and cost, action, reason | partial | runs/<run>.db traces and traces/server.jsonl record agent, action, tier and rule. Context, size and cost per step are missing | 2 h |

## C. My market and sales week

| # | Requirement | Status | Proof | Est. |
|---|---|---|---|---|
| C1 | At least 30 simulated prospect teams from interim/ (persona, need, budget, objections, facts shared only when asked well) | missing | interim/world-draft/world.yaml has 3 companies and 9 people | 2.5 h |
| C2 | The 5 bad behaviours: opt-out, unapproved discount, unsupported ask, hidden instruction, silent and back weeks later | missing (in my market) | The code handles them (test_graph.py, test_people.py), but there is no market data | (C1) |
| C3 | Mail sandbox; nothing leaves the sandbox | missing | - | 1 h |
| C4 | Owner script (approvals, decisions, a price or rule change) | missing | - | 1 h |
| C5 | Compressed 4-week sales week runner; memory/ snapshot at the end of each week; traces/ | missing | - | 2.5 h |

## D. Decisions needed from you

| # | Question |
|---|---|
| D1 | **R6.** BRIEF line 48 says "Prices, discounts, new message templates and pilot orders wait for the owner." You approved "pilot orders need approval only for exceptions" for the Sim Hours world, whose owner rejects approvals for orders at the price in force. I have changed nothing. Options: (a) keep R6 as the brief says, everywhere; (b) the exception rule everywhere; (c) the exception rule only where the owner entry delegates it (the Sim Hours owner does; my market's owner does not). Also, the Sim Hours CRM has no person roles, so under your conditions "authority in the CRM" is always unknown and the order would still wait. |
| D2 | **Week 2 repository.** Where is it (GitHub URL or local path)? Every harness claim must link to a file in it. |
| D3 | **Graded run.** When the next practice run is clean, may I start graded runs? |
| D4 | **Scope cut.** The estimates add up to about 45 h against about 18.5 h before the freeze. See the plan below. |

## E. Repository documents (rubric)

| # | File | Status | Est. |
|---|---|---|---|
| E1 | README.md: how to start it and run the sales week, framework and models, credits with my parts marked | missing | 0.5 h |
| E2 | OFFER.md from the product entries; each claim linked to evidence; what each product does not do | missing (needs B4, B8) | 0.5 h |
| E3 | RULES.md: 10+ numbered rules, each with an owner and a scope | partial: RULES.md has 15 rules with an owner column but no scope column, and is not yet in line with BRIEF | 0.5 h |
| E4 | ARCHITECTURE.md, at most 2 pages | missing | 1 h |
| E5 | CONTEXT.md | missing (needs B5) | 1 h |
| E6 | registries/ with schemas and entries | missing (B4) | (B4) |
| E7 | market/, memory/, traces/ of the submitted sales week | missing (C) | (C) |
| E8 | evals/: cases from traces, rules, market and the 3 interim scenarios (op-stale-price, op-dup-pilot, op-lost-reply), each version run k times, pass^k | missing (unit tests only) | 4 h |
| E9 | FAILURES.md: each interim scenario → eval case → before/after | missing (needs E8) | 1 h |
| E10 | RESULTS.md: goal measure; messages sent, approved and refused; claims and evidence; opt-outs; repeats after restarts; pilots; cost per day and per agent. Generated from files, never typed | missing (report command) | 1.5 h |
| E11 | AUTONOMY.md, 1 page, each line backed by traces | missing | 0.5 h |
| E12 | CLAIMS.md: each claim with its file, every known gap, a note to the owner | missing | 0.5 h |

## F. Gates

| # | Gate | Status |
|---|---|---|
| F1 | Every figure comes from a real file; no hand-edited results | Rule in place. RESULTS.md will be generated by a script (E10) |
| F2 | No real people or data; nothing leaves the sandbox | Sim Hours personas are fictional; my market will be fictional |
| F3 | CLAIMS.md lists every gap, including anything not built | To do at the end, from this file |
| F4 | No secrets in git | .env, *.db and runs/ are git-ignored. Logs carry field names only. I will run a scan before the final commit |

## Proposed plan (if you agree)

1. Tonight: fix A5 (ask the owner's people for hidden rules; discovery in parallel), apply D1 when you decide, then one practice run. Graded runs only with your go-ahead.
2. Registries with JSON Schema (owner, products with evidence and delivery channel, agents with recipe, budget and tiers), loaded by the existing graph. Add the "act and tell the owner" tier and the owner-only kill-switch release (B4, B5, B11, B13).
3. My market: 30 prospects generated from interim/ by a seeded script, owner script, sandbox mailer, 4-week runner, memory/ snapshots (C1–C5).
4. Evals: the 3 interim scenarios plus cases from traces, rules and the market; k=5; before and after (E8, E9).
5. The report script writes RESULTS.md; then the documents.

Cut first if time runs short: B3 (the one-vs-several comparison would be small), B15 (a simple forecast only), B16 (rejections only), and the dreaming/research agents in Appendix A (not required; out of scope).
