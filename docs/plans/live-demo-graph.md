# Live demo on the LangGraph engine

Goal: the image (and so the Render demo) runs `INVOICE_DESK_ENGINE=graph` with the LangChain copilot stack. No Gemini or LangSmith calls, tracing stays off.

1. **Measure first** with the image's settings (DEMO_MODE=1, engine graph, copilot stack langchain, file database in a scratch folder): seconds from process start to `/api/health` 200, memory after the first demo sign-in and after the seeded runs settle, and seeding time against the classic engine. Stop and report if memory is over about 400 MB or health takes over 10 seconds.
2. **Dockerfile**: `pip install -e ".[claude,graph,langchain]"`; `ENV INVOICE_DESK_ENGINE=graph INVOICE_DESK_COPILOT_STACK=langchain`; a writable `/app/state` owned by the `app` user, with `INVOICE_DESK_DB=/app/state/desk.sqlite`. The checkpointer then opens `desk.sqlite.graph` next to it (existing rule in `Desk._cp`). Data resets when the container is replaced.
3. **Engine visible**: `/api/health` already returns `engine`. The portal reads it and shows "Engine: LangGraph" or "Engine: classic" in Settings and in the footer, in English and Arabic.
4. **Docs**: README and the diagram text where they say the live demo runs the classic engine.

Tests: a health test for the engine value, a Dockerfile text test for the env lines, UI checks for the engine line.
