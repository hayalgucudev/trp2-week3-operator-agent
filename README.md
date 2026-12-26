# Operator agent (TRP2 Week 3)

An operator agent that sells my Week 2 delivery harness. It finds teams, writes to them, answers their
questions only from evidence, follows up, books calls, and starts a pilot order when a team says yes —
under the owner's rules, with memory across simulated weeks, and with every action recorded once.
It was run in the Sim Hours market `market-week-final` through the relay transport (contract `operator@1.0.0`).

## Start it

```
pip install -r requirements.txt
python -m pytest -q                 # all tests, no network
python server.py                    # MCP endpoint on 127.0.0.1:8787/mcp; polls the Sim Hours relay
```

`server.py` reads `.env` (git-ignored, never committed): the relay key, and optionally
`OPENROUTER_API_KEY`, `OPERATOR_MODEL`, `OPERATOR_PRICE_IN`, `OPERATOR_PRICE_OUT`. Without a model key
every step uses the code paths and templates; the model is only used to pick a situation label for
unclear mail. A run is started from Sim Hours (practice: `market-week-practice`, graded:
`market-week-final`); Sim Hours calls `start`, then `deliver` for each event, then `stop`.
Each run gets its own database `runs/<run_id>.db` (git-ignored).

To export a finished run into `memory/` and `traces/`: `python tools/export_run.py runs/<run>.db traces/events_<run>.jsonl .`
To run the evals: `python evals/run_evals.py <label> <commit> 3` (see `evals/`).

## The sales week that is submitted

Graded run `01a2b126-e3c6-760b-8775-95e01df99565` (third graded run). Its memory per simulated week is
in `memory/01a2b126-…/`, every step in `traces/01a2b126-…/`. The other two graded runs are exported
the same way. Scores and how they were measured: RESULTS.md. All runs: RUNS.md.

## Framework, models, files

- **LangGraph** (`langgraph` 1.3.6) for the agent graph: intake → triage → lead → specialists → guard → execute (`graph.py`).
- **Pydantic** (2.14) validates every proposed action (`graph.Proposal`, `extra="forbid"`).
- **SQLite** (standard library) for memory, ledger, approvals, traces (`opcore/store.py`).
- **Model**: `anthropic/claude-haiku-5.5` through OpenRouter, only for triage of unclear mail, capped at
  USD 2 a day (`opcore/model.py`, rules.json). In the submitted week it made 3 calls for USD 0.0000482 in total.
- `server.py` MCP server and session handling · `relay.py` relay poller · `runtime.py` worker, retries, recovery ·
  `world.py` world adapter · `agents.py` the desk (owner memory, prospects, owner events, approvals) ·
  `opcore/` policy, ledger, autonomy (R6), context assembly, registries · `registries/` owner, product
  and agent registries with JSON schemas · `config/` limits and playbook templates · `rules.json` the
  owner's settings (only the owner edits it).

## Credit and what is mine

Reused: LangGraph, Pydantic, pytest (open source, used as libraries; no code copied). The Sim Hours MCP
contract, relay protocol and market world are 10 Academy's. The Week 2 harness (the product sold) is my
own repository https://github.com/hayalgucudev/trp2-week2. Everything in this repository — server, relay
client, runtime, graph, opcore, registries, tests, evals, tools, market builder — was written for this
project by me with an AI coding assistant (Claude Code); no third-party agent code is included.

Documents: OFFER.md · RULES.md · ARCHITECTURE.md · CONTEXT.md · AUTONOMY.md · RESULTS.md · FAILURES.md ·
CLAIMS.md · RUNS.md · `market/` · `memory/` · `traces/` · `evals/`.
