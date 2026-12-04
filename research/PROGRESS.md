# Progress notes (internal, not shipped)

## Status (2026-12-04 ~20:00 UTC)
Core service is complete and validated:
- Agents: router, knowledge, support, escalation. Guardrails in/out. Pipeline, API, bootstrap, CLI.
- RAG index: 480 chunks, 69 URLs, BM25 + hashing dense, RRF, expansion fallback, rerank, abstain rules.
- Tests: 72 passing, 76% coverage. ruff + mypy clean.
- Eval: 16 cases, 100% pass with gpt-5-mini AND extractive. Report in eval/report.json.
- Live traces recorded in research/traces_live/*.json (12 scenarios) -> web/data/traces.json via scripts/export_traces.py.
- README.md (EN) written. docs/architecture.md, docs/testing-strategy.md written.
- Dockerfile, docker-compose.yml, .dockerignore, .gitignore, .env.example, LICENSE, Makefile,
  .github/workflows/{ci,pages}.yml written. Docker NOT available in sandbox: image not built locally;
  `pip install .` validated in a clean venv (wheel includes prompts).
- web/index.html + web/styles.css written; web/app.js pending.

## Key decisions / gotchas
- FastAPI 0.165 native OTel telemetry breaks with installed OTel (get_logger signature); disabled via
  FastAPI(telemetry={"tracing": False, "metrics": False, "logs": False}).
- App factory only: `uvicorn app.main:create_app --factory` (no module-level app).
- Env names: LLM_PROVIDER, LLM_API_KEY, LLM_BASE_URL, LLM_MODEL, LLM_REASONING_EFFORT,
  WEB_SEARCH_PROVIDER, TAVILY_API_KEY, RAG_MIN_SCORE, ROUTER_CONFIDENCE_THRESHOLD, MAX_TOOL_STEPS,
  RATE_LIMIT_PER_MINUTE, DB_PATH, INDEX_DIR, TRACE_BUFFER_SIZE, LOG_LEVEL, APP_ENV.
- rag_min_score=0.33; weak_match rule requires >=2 distinct matched terms for multi-term queries.
- Tickets table has `queue` column; data/getnet.sqlite3 is gitignored (created at runtime).
- CI eval threshold 0.8.

## Remaining
1. web/app.js (prototype rendering).
2. docs/presentation-guide-ptbr.md — 15 min script, PT-BR, code/test walkthrough.
3. Regenerate live traces with final code (research/run_scenarios.py, ~3 min) + re-export traces.json.
4. Commit, create public repo `getnet-multiagent-orchestrator` on `yahbeaumont` via gh, push, enable Pages.
5. Final PT-BR report with links.

## Commands
- venv: `cd /home/ubuntu/work/getnet-multiagent && . .venv/bin/activate`
- tests: `pytest -q`; lint: `ruff check app tests eval`; types: `mypy app`
- live env: `LLM_PROVIDER=openai LLM_API_KEY=$OPENAI_API_KEY LLM_BASE_URL=$OPENAI_API_BASE LLM_MODEL=gpt-5-mini`
