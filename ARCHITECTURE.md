# Architecture

## Agents, roles, tools

One process (`server.py`) hosts one LangGraph graph (`graph.py`). Each event of a run passes
intake → triage → lead → specialists → guard → execute. Agents are records in
`registries/agents.json` (schema `registries/schemas/agents.schema.json`):

| Agent | Role | May propose | Model |
|---|---|---|---|
| lead | reads the triaged situations, assigns each to one specialist; never sends | nothing | none |
| research | owner brief, written rules, evidence catalogue, people records; asks the owner's people the rules question | nothing (writes business memory) | Haiku, triage only, 10 tokens |
| outreach | first messages and at most the allowed follow-ups | send_email, set_stage | templates |
| conversation | answers one prospect's mail from the offer and evidence | send_email, set_stage, record_opt_out, request_approval, ask_owner, record_contact | templates |
| delivery | books calls, prepares pilot orders at the price in force | book_call, submit_order, set_stage, send_email, ask_owner | none |

Specialists only **propose** actions (Pydantic `Proposal`, unknown fields refused). `guard` drops any
proposal its agent may not make, any paused deal or opted-out person, and (since 6b38656) any outreach
an owner size rule forbids. `execute` is the only node that writes, always through `Operator.act()`:
policy (rules.json tiers) then the ledger (record first, send once, look up an unknown result before
any resend). Stop is checked before every node and again by the ledger just before each send.

## How work moves

Sim Hours → relay (`relay.py`, 3 pollers, long-poll `endpoint_inbox_next`) → `deliver` is answered at
once and the event goes to one worker queue per run (`runtime.py`) → the graph. Owner decisions
(approval.decided, owner.changed) re-enter the same graph: an approved action resumes from its ledger
row; a refused pilot order is re-checked (`agents.after_refused_order`). A `stop` is answered on its own
thread, never queued behind held deliveries.

## One agent or several

Decisions that must never be wrong are made in code by one component, not split across agents: the R6
order check (`graph.order_check`, `opcore/autonomy.py`), the policy tiers and the ledger. Several agents
are used where the context differs: the lead sees only summaries; research sees the owner's rules;
prospect-facing agents see one prospect's memory and the offer. No agent sees another prospect's
memory, owner approval notes, secrets or raw world tool results (`kept_out` in the registry).

## Persistence and resume

Every run has its own SQLite file `runs/<run_id>.db`: memory, actions (the ledger), approvals,
traces, spend. The server's `operator.db` keeps sessions, world tokens (never logged) and
`run_events`. Every key is scoped by run id. On restart, events still `queued` are replayed; the
ledger makes a replay harmless (actions already `done` are not repeated; `unknown` mail is never
resent blind; CRM writes are retried with the same idempotency key). A world answer of
`status: error` is recorded `rejected`, a 503 answer is retried and otherwise `unknown`; neither is `done`.

## Policy tiers

`opcore/policy.check` returns **act** (send now), **wait** (ask the owner; the action stays `waiting`
until approval.decided) or **never** (refused). Settings are in `rules.json`, which only the owner
edits: prices, discounts, claims, unknown amounts and orders wait; follow-ups are capped at 2 in 7
virtual days; model spend at USD 2 a day. R1 stop, R2 opt-out, R3 stale price and R10 ledger cannot
be switched off. Pilot orders follow R6 option (c) (AUTONOMY.md).

## How something new enters

- **A product:** a new entry in `registries/products.json` (schema-checked, claims must point to files
  at the pinned Week 2 commit — `tests/test_registries.py`); in Sim Hours products come from the
  world's owner brief, and each owner.changed makes a new price version (older drafts become stale).
- **An owner rule:** in my market, the owner's registry entry; in Sim Hours, the brief, the written
  rules, owner.changed and the owner's people's answers are stored as owner memory and read by the
  order check and the size gate at the moment of sending.
- **An agent:** a record in `registries/agents.json` with role, allowed actions and tiers, context
  recipe and budget, kept-out list, memory scopes and lineage; the graph refuses actions not listed.

## Which code ran in Sim Hours

The graded and practice runs ran from branch `langgraph` (commits 720509d, 634124b, 9775671; RUNS.md),
where allowed actions come from `config/agents.json` and specialists get their input directly from the
graph state. `main` holds the same fixes (cherry-picked: 07c1604, 81fc404, 7214426, 070e582) **plus** the
registry work that never ran in a Sim Hours run: agent records with context recipes and budgets
(`opcore/context.py`, `opcore/registry.py`), product and owner registries, the act-and-tell tier and the
owner kill switch (`tools/killswitch.py`). Those parts are covered by tests only.
