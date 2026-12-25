# Instructions for the coding agent

opcore/ is the tested operator core. Keep server.py's signature check, repeat-event handling and the tunnel.

1. Copy opcore/, tests/ and RULES.md into the project. Run `python -m pytest -q`: 10 must pass.
2. Do not add LangGraph or rewrite the core now. Connect it.
3. In server.py:
   - start_session: save run_id, world url and token (never log the token). A new run_id starts fresh.
   - Create one Store("operator.db") and one Operator(store, run_id, world, write=model.writer(store, run_id, day)).
   - deliver: answer at once with status "accepted", then handle the event on ONE background worker.
     mail.received -> on_mail; approval.decided -> on_approval(action key, approved);
     owner.changed -> on_owner_change(product, price); tick -> on_tick().
     Before mapping fields, log the payload field names from a real event. Do not guess them.
   - stop: call store.stop(run_id, reason) before returning, without waiting for the worker.
   - status: "working" while the queue is not empty, otherwise "idle", or "stopped".
4. Connect to world.mcp_url with the token, call tools/list, and print tool names and input schemas only.
   Then implement World (send, find_sent, order, find_order, ask_owner) in world.py with those tools.
   find_sent and find_order must really search the world and match this exact action.
5. Approvals: the owner request must carry the action key, so approval.decided can be matched to it.
6. The brief and goal from start_session decide who to contact. The core only reacts to events:
   add a first-outreach step that reads prospects from the world and sends through Operator.reply()
   with a stable key ("first:<prospect>"). Do the same for follow-ups, at most one per silent prospect.
7. Load the products from the owner's brief or the world's registry into Operator(products=...)
   if they differ from policy.PRODUCTS.
8. .env needs OPENROUTER_API_KEY, OPERATOR_MODEL, OPERATOR_PRICE_IN, OPERATOR_PRICE_OUT
   (USD per million tokens, checked on openrouter.ai today). Without a key the operator uses templates.
   I will add the key myself; never ask me to paste it.
9. Run Check contract and Check health again, then a practice run before any graded run.

Report what you tested and what you did not. Never invent a result. Ask before changing a price, rule or approval tier.
