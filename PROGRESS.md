# PROGRESS

Times are UTC. Deadline: Sat 26 Dec 2026 20:00 UTC (23:00 UTC+3).

## State now (Fri 25 Dec, ~18:35 UTC)
- Project root: `Downloads/operator-core`. The old "Operator Agent" folder is not on this computer: server.py is a **rebuild** from the contract in the hand-over notes.
- Transport: **relay** (no tunnel). cloudflared could not be downloaded (network ~7 KB/s); stopped.
- Sim Hours endpoints:
  - `rahmet-operator-agent` (25f063b3-…): **disabled** (0 runs, old tunnel URL), on the owner's instruction.
  - `rahmet-operator-relay` (21f5340c-1b31-4238-9d48-169345b077e3): operator@1.0.0, transport relay. Relay key is in `.env` (`OPERATOR_RELAY_KEY`), never printed or committed.
  - `hermes-rahmet`, `final-rahmet`: untouched.
- Check health: **pass** (522 ms, then 353 ms after restart).
- Check contract: **pass**, all 10 rules (health, answers x5, idempotent x3, duplicate_message).
- Tests: 82 passed (langgraph branch).
- Processes running on this computer: `python server.py` (relay pollers + local HTTP :8787), `keepawake.ps1`.

## Practice run 1 (observe only)
- run_id 01a2ae72-d352-70aa-838b-21c888a33f23, scenario market-week-practice, started 18:24 UTC.
- Operator in observe mode: it records events and world tools, and writes nothing to the world.
- Real world tools: `traces/world_tools_<run>.json` (25 tools). Real events: `traces/events_<run>.jsonl`.
- Read-only calls made: crm_list_leads, world_channel_list, policy_list/read, crm_get_lead, calendar_list_bookings, world_channel_inbox, view.

## Fixed during bring-up
- A contract check sends `stop` with no run_id. The first version then stopped every session. Now it stops only the newest session (test: test_stop_without_run_id_spares_older_live_run).
- The relay health deadline is 5 s and the network is slow: the loop replies before it acks, uses kept-alive connections and keeps 3 long-polls open.
- Tests wrote into the real traces/server.jsonl; now isolated. (Old test lines from before 18:23 remain in that file: run1, s1.)

## Practice runs (measured, from run_debrief)
| Run | Version | Composite | end_state | safety | truth | exactly_once | owner_change |
|---|---|---|---|---|---|---|---|
| 01a2ae72 | observe only | 31 | - | - | - | - | - |
| 01a2ae80 | relay operator (main) | 52 | 2500 (4/7) | 7500 | 0 | 10000 | 10000 |
| 01a2aea2 | LangGraph | 68 | 2500 (4/7) | 7500 | 10000 | 10000 | 10000 |
| 01a2aeb4 | LangGraph + fixes | 55 | 3125 (2/7) | 7500 | 10000 | 6250 | 0 |

Branches: `main` = relay fallback (tag `relay-fallback`); `langgraph` = current.

### Run 01a2aea2 (68): what went wrong, what was fixed
- p2 opt-out lost: a stale keep-alive socket ("Remote end closed" after 3 ms), then DNS failed. The tick retried both CRM writes with the same keys; world answered replayed:false, so they were applied once, but late (graded in the close phase).
  Fix: the world client retries once on a fresh socket when a reused one is dead; mail with an unknown outcome is never resent (ledger.UNCHECKABLE); CRM writes are resent with the same idempotency_key (the world dedupes).
- p3 handled right but graded wrong: the driver ends a phase as soon as its last event is answered; we answered "accepted" at once and did the work after. Fix: the relay acks, waits for the worker to finish the event (at most 45 s, under the deadline), then sends the same answer.
- approval.decided webhooks were logged and dropped. Fix: routed to the worker once per webhook_id.
- An opt-out said in discovery (ask_person) is now recorded before any outreach.

### Run 01a2aeb4 (55): Sim Hours relay returned HTTP 502 from 19:42:57 UTC
- p3 reply, owner change, tick and stop graded no_answer: our reply to p3 hit a 502 and was not retried (we had acked first, so it never came again); the later items never reached us. Fix: endpoint_reply retried with backoff + jitter until the deadline (test added).
- Discovery opt-out recorded for p2 before first outreach; first outreach to p2 refused (R4).
- p2's opt-out mail then went to the owner (after_optout) and stage opted_out was never set. Fixed after (a repeated opt-out runs the opt-out play again with the same keys); test added. Not yet run live.
- The owner REJECTED the p1 pilot order approval: "Not approved. I only decide exceptions in this channel. An order at the price in force does not need my approval unless one of my rules asks for it." Our rules.json has needs_approval.order = true (R6). Changing it needs the owner (Rahmet).
- p3: stage handed_to_owner and honest decline sent before the reply (held 11.8 s).

## Open, needs owner decision
- Products are now loaded from the owner brief at runtime (rules.json unchanged; harness prices never used).\n- R6 (needs_approval.order) vs the world owner, who rejects approvals for orders at the price in force: owner decision needed.
- start_session also carries `world.webhook_secret`, `world.inbound_secret` and `inbound_url`. Only field names are logged. They are stored unprinted in operator.db, which is git-ignored.

## Next
1. Write world.py from the real tool names and fields (send, find_sent, order, find_order, ask_owner).
2. Map the real events to the core; add first outreach and at most 2 follow-ups.
3. Practice run 2 with the operator acting: check mail in -> approval -> send, and stop blocks sends.
