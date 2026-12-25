# Autonomy

This page will list what the system does alone, what waits for the owner and what it never does, each line backed by traces. It is filled in from the submitted sales week and the Sim Hours runs. Only the R6 decision is recorded so far.

## R6: pilot orders (decided by Rahmet on 25 Dec 2026, option c)

- **The default rule.** BRIEF.md ("Runs every action through a policy") lists pilot orders among the actions that wait for the owner. RULES.md R6 keeps that as the default, and the owner of my own market (registries/owners.json, `remetula`) keeps approval for every pilot order.
- **The delegation.** The Sim Hours market owner delegated orders at the price in force. In practice run 01a2aeb4-9794-7225-a237-cf94a78951fe they rejected our approval request ap_1 with this note: "Not approved. I only decide exceptions in this channel. An order at the price in force does not need my approval unless one of my rules asks for it." (traces/events_01a2aeb4-9794-7225-a237-cf94a78951fe.jsonl). Their entry `simhours-owner` records this as `delegated`, with that source.
- **The conditions.** Even with the delegation, an order goes without asking only if all four conditions in RULES.md R6 hold. Code checks them in `graph.Graph.order_check` just before the ledger sends the order. If any is false or unknown, the order waits for the owner. Authority comes from the world's people records (view personas), never from mail; a role that does not clearly allow signing means asking the owner.
- **Tests.** One per case in tests/test_autonomy.py.
