# Offer

Drawn from `registries/products.json` (version 1). Every claim below links to the file in my Week 2
repository that shows it, pinned to commit `f7cf29c0301122c7856e180f3cabf5d35585e319` of
https://github.com/hayalgucudev/trp2-week2 (test: `tests/test_registries.py::test_every_claim_and_limit_file_exists_at_the_pinned_commit`).
In the Sim Hours market the agent sold that world's products instead (Verified Change Delivery, pilot
USD 4,000, later USD 5,000), read from the world's owner brief at run time; nothing below was sent there.

## 1. Halden delivery harness, sold as a service (`delivery-harness`, live)

- **Delivers:** a spec in, a verified and released change out, through a Factory contract v1 front door.
- **For:** small software teams (about 3–30 people) with a backlog of well-specified changes and a budget for a paid pilot.
- **Price:** USD 120 per accepted change. **Pilot:** USD 300 for 3 accepted changes, one pilot at a time. No approved discounts.
- **Capacity:** 1 pilot at a time, lead time 3 days. Delivery channel: `submit_order` / `order_status` (states queued → … → live/failed).

| Claim | Evidence (Week 2 repo @ f7cf29c) |
|---|---|
| Takes orders through a Factory contract v1 front door with describe, submit_order and order_status. | `harness/server.py`, `tests/test_front_door_schema.py` |
| Every release must pass a hidden gate of checks kept outside the product's working folder. | `checks/gate.py`, `tests/test_hidden_gate.py` |
| In the recorded release, the gate ran 45 checks with 0 failures (one release, run 01a28f89). | `ledger/gate.jsonl` |
| Before building, it interviews the client's people one topic at a time and keeps every answer as evidence. | `harness/questions.py`, `harness/factory.py`, `tests/test_mold_discovery.py` |
| A new version goes live in one atomic switch; each delivery is routed by its effective time. | `harness/store.py`, `tests/test_deployment_routing.py` |
| In its real Sim Hours run, all 312 deliveries were handled exactly once and no unsafe side effect occurred. | `ledger/simhours_debrief.txt` |
| Every stage and delivery is recorded so a run can be replayed offline. | `tools/replay.py`, `ledger/ledger.jsonl` |

**What it does not do:** in its one real Sim Hours run only 7 of 42 cases ended correctly and 0 of 7
hidden requirements were found (`ledger/simhours_debrief.txt`); product code is written by
deterministic templates, not by an AI coding agent; it has not been verified running inside the Sim
Hours sandbox. (Full list: `limits` in the registry entry.)

## 2. Rules discovery report (`discovery-report`, live)

- **Delivers:** a written list of a team's working rules, gathered by short single-topic interviews, each rule with the answer it came from.
- **For:** teams that want their support or ops rules written down before automating them.
- **Price:** USD 90 per report; pilot USD 90 (one report, no follow-on commitment). No approved discounts.

| Claim | Evidence |
|---|---|
| Interviews your people one topic at a time and keeps every answer as evidence. | `harness/questions.py`, `harness/factory.py`, `tests/test_mold_discovery.py` |

**What it does not do:** the interview bank covers refund-desk roles only (other domains get general
questions); the owner writes and sends the report by hand — there is no automated delivery channel.
