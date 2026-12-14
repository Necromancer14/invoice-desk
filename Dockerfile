# Stage 1: build the React portal
FROM node:22-alpine AS web
WORKDIR /web
COPY web/package*.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# Stage 2: the API, serving the built portal. Port 7860 is what Hugging Face Spaces expects.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 DEMO_MODE=1
# The live demo runs the LangGraph engine and the LangChain copilot stack. LangSmith tracing is not enabled.
# The desk database and the graph checkpoints (desk.sqlite.graph, made next to it) live in /app/state, which the
# app user can write. They reset when the container is replaced (Render's free disk does not outlive the container), so
# INVOICE_DESK_EPHEMERAL=1 makes the demo note say "Resets on restart". The demo's finished history ships in data/
# (demo_snapshot.json.gz, built by tools/build_demo_snapshot.py and committed) and is loaded at the first sign-in.
ENV INVOICE_DESK_ENGINE=graph INVOICE_DESK_COPILOT_STACK=langchain INVOICE_DESK_DB=/app/state/desk.sqlite INVOICE_DESK_EPHEMERAL=1
RUN useradd -m -u 1000 app
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install -e ".[claude,graph,langchain]"
# /data is where docker-compose.yml keeps its volume; creating it here makes the volume writable by the app user
RUN mkdir -p /app/state /data && chown app:app /app/state /data
COPY data ./data
COPY --from=web /web/dist ./web/dist
USER app
EXPOSE 7860
CMD ["sh", "-c", "uvicorn invoice_desk.api:app --host 0.0.0.0 --port ${PORT:-7860}"]
