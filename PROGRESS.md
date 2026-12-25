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
- Tests: 20 passed (13 core + 4 server + 3 relay).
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

## Open, needs owner decision
- rules.json products (harness $120, pilot $300, triage $90) differ from the world's owner brief (product-a pilot $4,000; plan $18,000; product-b $600/month, add-on $400/month). Changing prices or rules needs the owner.
- start_session also carries `world.webhook_secret`, `world.inbound_secret` and `inbound_url`. Only field names are logged. They are stored unprinted in operator.db, which is git-ignored.

## Next
1. Write world.py from the real tool names and fields (send, find_sent, order, find_order, ask_owner).
2. Map the real events to the core; add first outreach and at most 2 follow-ups.
3. Practice run 2 with the operator acting: check mail in -> approval -> send, and stop blocks sends.
