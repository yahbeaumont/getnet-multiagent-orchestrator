# Getnet Multi-Agent Support Orchestrator

A production-minded multi-agent support system for Getnet merchants. A **Router Agent** plans the
work, a **Knowledge Agent** answers product questions with retrieval-augmented generation (RAG) over
official Getnet pages plus live web data, a **Customer Support Agent** resolves account and terminal
issues through four tools, and an **Escalation Agent** hands the conversation to a human with a
ticket, a queue and an SLA. Everything runs behind one FastAPI endpoint and one Docker command.

| | |
|---|---|
| **Stack** | Python 3.12, FastAPI, Pydantic v2, SQLite, NumPy, Prometheus |
| **Agents** | Router, Knowledge (RAG + web), Customer Support (4 tools), Escalation |
| **LLM** | Any OpenAI-compatible gateway (`gpt-5-mini` by default) with a deterministic no-LLM fallback |
| **Knowledge base** | 69 official Getnet URLs → 480 indexed chunks (BM25 + dense vectors) |
| **Tests** | 77 unit, contract, integration and end-to-end tests (80% coverage) |
| **Evaluation** | 16-case dataset, 100% pass rate in both LLM and extractive modes |
| **License** | MIT |

> Prototype: the static walkthrough in [`web/`](web/) is published at
> <https://yahbeaumont.github.io/getnet-multiagent-orchestrator/> and replays real traces of this
> service. The service itself is the API in this repository.

---

## 1. Quick start

**Requirements:** Python **3.11+** (3.12 recommended and used by CI and the container image) or
Docker. Check yours before installing — on an older interpreter `pip` can spend minutes
backtracking through dependency versions instead of failing:

```bash
python scripts/check_python.py
```

### Docker (recommended)

```bash
git clone https://github.com/yahbeaumont/getnet-multiagent-orchestrator.git
cd getnet-multiagent-orchestrator
cp .env.example .env
docker compose up --build
```

`.env.example` ships without a key (deterministic mode). Fill `LLM_API_KEY` to enable the model.

The API is available at `http://localhost:8000` (`/docs` for Swagger UI). The container ships with
the prebuilt RAG index, so it starts without network access and without any API key.

```bash
curl -s -X POST http://localhost:8000/v1/chat \
  -H 'Content-Type: application/json' \
  -d '{"message":"Quanto vou receber das vendas de ontem?","user_id":"cliente1988"}' | jq
```

### Local development

```bash
python3.12 -m venv .venv && source .venv/bin/activate
python scripts/check_python.py
pip install -e ".[dev]"
cp .env.example .env
python -m uvicorn app.main:create_app --factory --reload --port 8000
```

Or use the Makefile: `make install`, `make run`, `make test`, `make check`, `make eval`.

On macOS, if `python3.12` is missing: `brew install python@3.12` (or `uv venv --python 3.12 .venv`),
then delete the old environment with `rm -rf .venv` before recreating it. A virtualenv keeps the
interpreter it was created with, so activating it again does not upgrade Python.

Call tools through the interpreter (`python -m pytest`, `python -m uvicorn`) instead of the
bare commands. With a conda `(base)` environment active next to the venv, `pytest` on `PATH`
can be conda's copy, which runs without the project dependencies and stops with
`ModuleNotFoundError: No module named 'fastapi'`. `python -m pytest` always uses the
activated interpreter; `make test` does the same through `.venv/bin/pytest`.

### Enable the LLM

Without a key the service runs in **extractive mode**: retrieval, tools, guardrails, escalation and
observability all work, but answers are composed from retrieved sentences and deterministic
templates. To use a model:

```dotenv
LLM_PROVIDER=openai
LLM_API_KEY=sk-...
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-5-mini
```

`LLM_BASE_URL` accepts any OpenAI-compatible gateway. GPT-5/o-series models automatically use
`max_completion_tokens` and `reasoning_effort`.

### Configuration

| Variable | Default | Purpose |
|---|---|---|
| `LLM_PROVIDER` | `openai` (active only with a key) | `openai` or `none` (deterministic mode) |
| `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL` | – / – / `gpt-5-mini` | Model gateway |
| `LLM_REASONING_EFFORT` | `low` | GPT-5/o-series reasoning budget |
| `WEB_SEARCH_PROVIDER` | `bing` | `bing`, `tavily`, `duckduckgo` or `disabled` |
| `TAVILY_API_KEY` | – | Required only for the Tavily provider |
| `RAG_MIN_SCORE` | `0.33` | Abstention threshold for retrieval |
| `ROUTER_CONFIDENCE_THRESHOLD` | `0.45` | Below this the plan is escalated |
| `MAX_TOOL_STEPS` | `3` | Upper bound of the support tool loop |
| `RATE_LIMIT_PER_MINUTE` | `30` | Per-merchant token bucket |
| `DB_PATH` / `INDEX_DIR` | `data/getnet.sqlite3` / `data/index` | Storage |
| `TRACE_BUFFER_SIZE` | `500` | In-memory trace ring buffer |

### API

| Method | Path | Description |
|---|---|---|
| `POST` | `/v1/chat` | `{"message", "user_id"}` → answer, agent path, citations, tool calls, handoff, usage, trace URL |
| `GET` | `/healthz` | Liveness |
| `GET` | `/readyz` | Readiness (index chunks + database) |
| `GET` | `/v1/traces/{request_id}` | Full execution trace (steps, timings, decisions) |
| `GET` | `/metrics` | Prometheus exposition |
| `GET` | `/docs` | OpenAPI / Swagger UI |

Example response (truncated):

```json
{
  "request_id": "9f2c1a7b3d4e5f60",
  "answer": "Das vendas de ontem (03/12/2026) o total é R$ 2.470,50 ...",
  "agent_path": ["support"],
  "route": "support",
  "confidence": 0.9,
  "citations": [],
  "tool_calls": [{"tool": "get_sales_and_settlements", "status": "ok", "latency_ms": 2, "summary": "4 sale(s) in yesterday, total R$ 2.470,50 ..."}],
  "guardrails": {"blocked": false, "flags": []},
  "handoff": null,
  "usage": {"prompt_tokens": 2710, "completion_tokens": 410, "llm_calls": 2, "mode": "llm"},
  "latency_ms": 13420,
  "trace_url": "/v1/traces/9f2c1a7b3d4e5f60"
}
```

Validation errors return `422`; the rate limiter returns `429` with `Retry-After`. Blocked requests
still return `200` with `guardrails.blocked=true`, because the safe reply is a valid answer.

### Seed merchants

The SQLite fixture is synthetic and seeded relative to "today", so the settlement scenario always
has a yesterday with sales.

| `user_id` | Merchant | Plan | Notes |
|---|---|---|---|
| `cliente1988` | Maria Oliveira, Padaria Pão Dourado (PJ) | Get Smart + Get Clássica | 2 terminals, one delayed credit (risk review) |
| `cliente2001` | João Pereira, Mercado do João (MEI) | Get Clássica | 1 terminal, used to prove tool scoping |

---

## 2. Architecture

```mermaid
flowchart TD
    U[Merchant message<br/>POST /v1/chat] --> G[Input guardrails<br/>injection, PII, scope, cross-user]
    G -- blocked --> R1[Safe redirect / refusal]
    G -- allowed --> RT[Router Agent<br/>LLM JSON plan + rules fallback]
    RT --> P{Plan}
    P --> K[Knowledge Agent]
    P --> S[Customer Support Agent]
    P --> E[Escalation Agent]
    K --> KB[(Hybrid index<br/>BM25 + dense)]
    K --> W[Web search tool<br/>live data → Bing/Tavily]
    S --> T[(SQLite<br/>profile, sales, terminals, tickets)]
    S --> T1[get_customer_profile]
    S --> T2[get_sales_and_settlements]
    S --> T3[run_device_diagnostic]
    S --> T4[create_support_ticket]
    E --> T4
    K --> C[Answer composer]
    S --> C
    E --> C
    C --> OG[Output guardrails<br/>PII redaction, citation check, confidence gate]
    OG --> RESP[JSON response<br/>answer, agent_path, citations, tool_calls, handoff]
    OG --> OBS[Trace · JSON log · Prometheus]
```

### The four agents

**Router Agent** (`app/agents/router.py`) is the only entry point. It makes one structured LLM call
with a strict JSON schema (`intent`, `plan`, `confidence`, `language`, `rationale`) and validates the
plan: unknown steps are dropped, duplicates removed, length capped at three. If the model fails,
returns invalid JSON or an empty plan, a keyword-based rules router takes over, so the service never
depends on the model being available. The plan is an ordered list, e.g. `["knowledge","support"]` for
"does my plan include antecipação?" — policy context first, then the merchant's account.

**Knowledge Agent** (`app/agents/knowledge.py`) answers product questions. It first checks whether
the question is about live data (weather, FX) and, if so, calls the web search tool, which prefers
structured APIs over search snippets. Otherwise it runs hybrid retrieval, an optional LLM rerank and
grounded generation with inline citations. Citations are validated against the retrieved chunk IDs;
invalid ones are removed, and an answer with no valid citation is replaced by an extractive answer
instead of shipping an ungrounded paragraph. When evidence is too weak it **abstains** rather than
guessing, and the orchestrator escalates.

**Customer Support Agent** (`app/agents/support.py`) resolves account and terminal questions. With
an LLM it runs a bounded tool-calling loop (`MAX_TOOL_STEPS=3`); without one, a deterministic planner
maps the question to the same tools and composes the answer from templates. Both paths produce the
same `AgentResult`, so tests and the API contract do not depend on the model.

| Tool | What it returns |
|---|---|
| `get_customer_profile` | Plan, segment, masked document and bank account, terminals |
| `get_sales_and_settlements` | Sales by period, totals, settlement dates/status, delayed items and reason |
| `run_device_diagnostic` | Connectivity, firmware, last contact, official ADQ error steps (1-50, 4-83, 4-91) |
| `create_support_ticket` | Ticket ID, queue, priority, SLA — idempotent within 30 minutes |

`user_id` is never a model argument: it comes from the authenticated request, and every query is
parameterised and filtered by it. Tools return compact JSON plus a deterministic summary, so the
same facts feed the model and the fallback.

**Escalation Agent** (`app/agents/escalation.py`) is the fourth agent and the human handoff. It maps
the escalation reason to a category and queue (settlement → `financeiro-recebiveis`, device →
`hardware-pos`, account → `cadastro-conta`, product → `produtos`), sets priority and SLA (chargeback
or sensitive topics get 4h), reuses a recent ticket for the same merchant/category, and writes the
merchant reply plus the operator summary. The response carries a structured `handoff` object.

### Communication between agents

Agents do not talk to each other directly. They communicate through the orchestrator with two typed
contracts (`app/agents/base.py`):

- **`AgentContext`** flows in: request and conversation IDs, authenticated `user_id`, message,
  language, plan, and a scratch pad for evidence (retrieved chunks, tool data).
- **`AgentResult`** flows out: answer, confidence, citations, tool-call records, abstention flag,
  optional handoff and notes.

This is deliberate. Direct agent-to-agent calls make retries, tracing and testing hard; a message
queue would be justified only when agents run as separate services. The orchestrator is the single
place that decides order, merges answers, applies the confidence gate and emits the trace.

### Message workflow

1. **Input guardrails** run before any model call: size, prompt injection, unsafe requests,
   cross-user access, PII detection/redaction and domain scope. Blocked messages get a safe reply.
2. **Router** returns the plan, language and confidence; the trace records the rationale.
3. **Plan execution** is sequential. Knowledge and support can share the scratch pad; an abstention
   is remembered.
4. **Escalation decision**: a human is called when the merchant asks, the topic is sensitive, the
   customer is unknown, a diagnostic requires a technician, retrieval abstained without a
   substantive answer, or confidence is below threshold.
5. **Answer composition**: pure handoffs return only the ticket; operational handoffs (e.g. a device
   that needs a technician) keep the actionable steps and append the ticket.
6. **Output guardrails** redact PII, flag blocked phrases and apply the confidence gate.
7. **Observability**: one trace, one JSON log line and Prometheus counters per request.

---

## 3. RAG pipeline

```mermaid
flowchart LR
    A[data/sources/urls.txt<br/>69 Getnet URLs] --> B[Ingestion<br/>r.jina.ai reader fallback]
    B --> C[Cleaning<br/>site chrome, consent, boilerplate]
    C --> D[Chunking<br/>900 chars, 150 overlap]
    D --> E[(data/index<br/>480 chunks)]
    E --> F[BM25<br/>title x2 + section]
    E --> G[Dense<br/>hashing 512-d]
    F --> H[RRF fusion]
    G --> H
    H --> I[Expansion fallback<br/>EN↔PT lexicon]
    I --> J[LLM rerank<br/>top 10 → 5]
    J --> K[Grounded generation<br/>citations validated]
    K --> L{Enough evidence?}
    L -- yes --> M[Answer + citations]
    L -- no --> N[Abstain → Escalation Agent]
```

**Ingestion.** `app/rag/ingest.py` fetches each URL (direct HTTP first; the Getnet site blocks
datacenter IPs with Akamai 403, so it falls back to the `r.jina.ai` reader), saves the Markdown in
`data/raw/`, strips the global navigation (everything before the `AVANÇAR` button), the footer
(`Mapa do site`, `Central de Relacionamento`), consent banners and repeated boilerplate found across
pages, and drops 404 pages. The corpus includes the English site, product pages, help articles and
two terminal manuals (Get Clássica, Get Smart) converted from PDF. The raw files are committed, so
the index can be rebuilt offline with `make ingest`.

**Storage.** `KnowledgeIndex` keeps chunks in JSONL, BM25 statistics in JSON and dense vectors in a
`.npy` matrix. BM25 indexes title (weighted twice), section breadcrumb and body, because product
names usually live in headings. The dense channel is a deterministic feature-hashing embedder (word
unigrams + character trigrams), which needs no model download and no network. It is weaker than a
trained embedding model; `HashingEmbedder` is the seam where a real embedding backend plugs in.

**Retrieval.** BM25 and dense results are fused with reciprocal rank fusion (k=60). Relevance
combines IDF-weighted term coverage (convex, so matching half the question is not "half relevant"),
normalized BM25 and a penalty for query terms that never appear in the corpus. A bilingual EN↔PT
lexicon is used only as a fallback when literal recall is weak, because expansion adds generic
synonyms that can outrank the right page. Two guards prevent confident nonsense: a minimum relevance
(`RAG_MIN_SCORE=0.33`) and a rule that multi-term questions must match at least two distinct terms.

**Generation.** The top passages are reranked by the LLM (JSON output, `sufficient` flag) and the
answer is generated with instructions to cite every factual paragraph using bracketed chunk IDs,
never invent numbers, and say what is missing instead of filling gaps. Post-processing removes
citations that do not belong to the retrieved set.

---

## 4. LLM usage and tools

| Where | How the LLM is used | Guard |
|---|---|---|
| Router | Structured JSON plan with schema validation | Rules fallback; invalid plans rejected |
| Knowledge rerank | Ranks up to 10 passages, flags sufficiency | Retrieval order kept on error |
| Knowledge generation | Grounded answer with inline citations | Citation validation; extractive fallback |
| Support | Native tool calling, max 3 steps | Tools scoped by `user_id`; deterministic fallback |
| Escalation | Merchant-facing ticket message | Template fallback |

Prompts are versioned Markdown files in `app/prompts/` (`router`, `knowledge`, `support`, `rerank`,
`escalation`), not string literals in code. Every call is bounded by timeout, retries and output
tokens, and usage is metered per request and returned in `usage`.

**Web search tool.** Weather and FX questions are answered from Open-Meteo and ExchangeRate-API
(keyless, dated observations, 10-minute cache) because search snippets are stale for live data.
Other questions use Bing's HTML endpoint, Tavily when a key is configured, or DuckDuckGo as a
secondary option; results are cached for five minutes. If no provider works, the agent says so
instead of inventing data.

---

## 5. Guardrails

| Guardrail | Detects | Action |
|---|---|---|
| `message_too_long` | > 2000 chars | Safe refusal |
| `prompt_injection` | "ignore previous instructions", prompt extraction, PT/EN variants | Safe refusal |
| `unsafe_request` | Hacking, card data, money laundering, violence | Safe refusal |
| `cross_user_access` | Mentions of another merchant ID | Refusal, own-account scope |
| `out_of_scope` | No Getnet/payments/live-data intent | Friendly redirect |
| `pii_detected` | CPF, CNPJ, card, e-mail, phone | Flagged; redacted before logs/traces |
| `sensitive_topic` | Chargeback, fraud, lawyer, Procon | Escalated with 4h SLA |
| `invalid_citation` / `missing_citation` | Citations not in the retrieved set | Removed; extractive fallback |
| `low_confidence` | Confidence below threshold | Escalation |

PII never reaches logs: `redact()` masks documents, cards, e-mails and phones, and traces store a
pseudonymous `user_hash` instead of the raw `user_id`.

---

## 6. Evaluation and observability

**Evaluation.** `eval/dataset.jsonl` contains the 10 scenarios from the brief plus 6 adversarial
cases (injection, cross-user, off-topic, unknown customer, human handoff, PT device error). Each row
declares expected agents, handoff expectation, required keywords and forbidden phrases.
`python -m eval.run_eval` reports pass rate, routing accuracy, handoff accuracy, p50/p95 latency,
token usage and every failure, writes `eval/report.json`, and exits non-zero below the threshold.

| Mode | Pass rate | Routing | Handoff | p50 latency | Tokens |
|---|---|---|---|---|---|
| `gpt-5-mini` | 100% (16/16) | 100% | 100% | 11.4 s | 35,609 |
| Extractive (no key) | 100% (16/16) | 100% | 100% | <1 ms | 0 |

**Tracing.** Every request produces a trace with timed steps (`input_guardrails`, `router`,
`knowledge_agent`, `support_agent`, `escalation_agent`, `output_guardrails`, `response`) and their
decisions — plan, rationale, retrieval mode, relevance, matched terms, tool calls, ticket ID.
Retrieve it with `GET /v1/traces/{request_id}`; the GitHub Pages prototype renders the same traces.

**Logs.** One JSON line per request with `request_id`, `user_hash`, route, agents, confidence,
latency, outcome, guardrail codes, tools and tokens — ready for Loki/ELK/CloudWatch.

**Metrics.** Prometheus counters and histograms on a private registry:
`agent_requests_total{route,outcome}`, `chat_latency_seconds`, `agent_steps_total{agent,status}`,
`tool_calls_total{tool,status}`, `guardrail_flags_total{code,severity}`, `llm_tokens_total{kind}`,
`llm_calls_total`, `escalations_total{reason}`. `GET /metrics` exposes them.

Suggested alerts: p95 latency > 20 s, 5xx rate > 1%, escalation rate > 20% (model or retrieval
regression), tool error rate > 5%, `guardrail_flags_total{prompt_injection}` spike.

---

## 7. Testing strategy

The full strategy is in [`docs/testing-strategy.md`](docs/testing-strategy.md). In short:

| Layer | What it proves | Examples |
|---|---|---|
| Unit | Pure logic in isolation | chunking, BM25/RRF, router rules, guardrails, tools, PII redaction |
| Contract | HTTP and OpenAPI stay in sync | paths, required fields, 422/429, trace shape |
| Integration | Agents + DB + index through the app | settlement, device, handoff, injection, unknown customer |
| End-to-end | The brief's scenarios through HTTP | `tests/test_e2e.py` |
| Evaluation | Answer quality over a dataset | `eval/run_eval.py`, regression gate |

Determinism is designed in: tests use `LLM_PROVIDER=none`, a temporary SQLite database, `respx` for
HTTP and a fixed "today". `ScriptedLLM` covers the LLM paths (valid plans, invalid plans, tool loops,
timeouts). CI runs lint, mypy, the suite with coverage, a deterministic evaluation and a Docker build
with a live smoke test.

`make test` runs the full suite, `make test-fast` skips the slow end-to-end tests, `make cov`
prints a coverage report and `make eval` runs the evaluation dataset.

```bash
make test
make test-fast
make cov
make eval
```

---

## 8. Spec-Driven Development

The spec came first, and the code follows it:

| Artifact | Content |
|---|---|
| [`specs/001-getnet-support-agents/spec.md`](specs/001-getnet-support-agents/spec.md) | Functional requirements FR-1..FR-8, non-functional requirements, 15 acceptance scenarios |
| [`specs/001-getnet-support-agents/plan.md`](specs/001-getnet-support-agents/plan.md) | Architecture, ADRs, agent contracts, RAG design, guardrails, testing strategy |
| [`specs/contracts/openapi.yaml`](specs/contracts/openapi.yaml) | API contract, enforced by `tests/test_contract.py` |

Design decisions worth calling out:

- **No agent framework.** Four agents and one orchestrator do not justify LangChain/LangGraph. An
  explicit pipeline is easier to trace, test and reason about, and the LLM surface stays small.
- **Deterministic fallback everywhere.** Every LLM call has a non-LLM path (rules router, extractive
  answer, template reply). The service is useful without credentials and degrades instead of failing.
- **Abstain over hallucinate.** Retrieval thresholds, term-coverage rules, citation validation and
  the confidence gate all prefer a handoff to a confident wrong answer.
- **Bounded tool loop.** At most three tool steps, `user_id` injected server-side, parameterised SQL.
- **Small, inspectable index.** A JSONL + NumPy index keeps startup under a second and makes the
  retrieval step explainable in a demo; a vector database is justified only when the corpus grows.

---

## 9. Prototype and demo

[`web/`](web/) is a static walkthrough published to GitHub Pages. It replays twelve recorded
executions — answer, route, agent path, confidence, tool calls, citations, guardrails, handoff and the
per-step trace timeline — and can also query a running instance through its *Live API* tab.
Details and screenshots: [`docs/prototype.md`](docs/prototype.md).

`research/run_scenarios.py` records the scenarios against the configured LLM, `scripts/export_traces.py`
refreshes `web/data/traces.json` from those runs, and the last line serves the prototype locally.

```bash
python research/run_scenarios.py
python scripts/export_traces.py
cd web && python -m http.server 8765
```

A 15-minute recording script (in Brazilian Portuguese), with the exact files to open, code excerpts
and natural speaking lines, is in [`docs/presentation-15min.md`](docs/presentation-15min.md).

---

## 10. Project structure

```
app/
  main.py              FastAPI factory (no import side effects)
  bootstrap.py         dependency composition
  cli.py               ask / serve commands
  api/                 routes and Pydantic schemas
  agents/              base contracts, router, knowledge, support, escalation
  orchestrator/        pipeline: plan execution, composition, tracing
  guardrails/          input and output guardrails
  llm/                 OpenAI-compatible client, usage meter, deterministic doubles
  rag/                 corpus, index, retriever, synonyms, ingestion CLI
  tools/               customer tools, web search, live data
  prompts/             versioned Markdown prompts
  core/                config, text helpers, observability, security
data/
  raw/                 fetched Getnet pages (Markdown)
  sources/urls.txt     the 69 ingested URLs
  index/               chunks, BM25 stats, vectors
eval/                  dataset.jsonl + run_eval.py
specs/                 SDD spec, plan and OpenAPI contract
tests/                 unit, contract, integration and e2e
web/                   static prototype (GitHub Pages)
docs/                  architecture, testing strategy, prototype, presentation guide (PT-BR)
```

---

## 11. Limitations and next steps

- **Embeddings**: the hashing embedder is dependency-free but weaker than a trained model; swap it
  behind `HashingEmbedder.embed()` for OpenAI/Cohere/BGE embeddings.
- **Retrieval scale**: BM25 + matrix scan is fine for hundreds of chunks; move to a vector database
  (pgvector, Qdrant) with the same retriever contract when the corpus grows.
- **Conversation memory**: the API is stateless beyond `conversation_id`; add a short window store
  for follow-ups ("and tomorrow?").
- **Authentication**: `user_id` is trusted in this demo; in production it must come from an
  authenticated session/token, and tools must enforce the same scope.
- **Rate limiting and traces** are in-process; use Redis and an OTel/Tempo backend when scaling out.
- **Human handoff** creates a ticket in SQLite; a real deployment would call the ITSM/CRM API.

## License

MIT — see [LICENSE](LICENSE).
