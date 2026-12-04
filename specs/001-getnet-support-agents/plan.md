# Implementation Plan: Getnet Multi-Agent Support Orchestrator

**Stack**: Python 3.12, FastAPI, Pydantic v2, OpenAI-compatible client, SQLite, NumPy,
Prometheus client, pytest. No agent framework: the orchestration is ~300 lines of
explicit code, which keeps routing testable and traces readable.

## 1. Architecture

```text
                 ┌──────────────────────────── FastAPI /v1/chat ───────────────────────────┐
 Merchant ──────▶│ InputGuardrails → Router Agent ─┬─▶ Knowledge Agent ──▶ HybridRetriever │
                 │                                 │        │                 └ web_search │
                 │                                 ├─▶ Support Agent ──▶ 4 account tools     │
                 │                                 └─▶ Escalation Agent ──▶ ticket tool      │
                 │ OutputGuardrails → Response (answer + trace)                             │
                 └──────────────────────────────────────────────────────────────────────────┘
```

Components and responsibilities:

| Component | Responsibility | Key files |
| --- | --- | --- |
| API layer | Validation, rate limit, error envelope, trace lookup | `app/main.py`, `app/api/routes.py` |
| Orchestrator | Executes the router plan, merges agent outputs, decides escalation | `app/orchestrator/pipeline.py` |
| Router Agent | LLM plan with strict JSON schema + rules fallback | `app/agents/router.py` |
| Knowledge Agent | Hybrid retrieval, web search tool, grounded generation | `app/agents/knowledge.py` |
| Support Agent | Bounded tool loop over merchant data | `app/agents/support.py` |
| Escalation Agent | Ticket creation, operator summary, SLA | `app/agents/escalation.py` |
| Guardrails | Input/output policy checks | `app/guardrails/` |
| RAG | Crawl/clean/chunk, BM25 + dense index, RRF, citations | `app/rag/` |
| Observability | JSON logs, metrics, in-memory trace store | `app/core/observability.py` |
| LLM gateway | Provider abstraction, retries, timeouts, JSON mode, fake double | `app/llm/` |

### Design decisions (ADR summary)

1. **Explicit orchestration instead of LangChain/LangGraph.** The challenge asks for a
   clear communication mechanism. A typed `AgentResult` passed through a small pipeline
   is easier to unit test and to explain in a trace than a framework graph. The trade-off
   is manual retry/streaming code, which is isolated in `app/llm/client.py`.
2. **Router-first, not classifier-per-agent.** One structured LLM call returns the plan,
   so routing accuracy is measured in one place and the rules fallback is simple.
3. **Hybrid lexical + dense retrieval with RRF.** BM25 catches exact product names
   ("Get Smart", "antecipação"); dense vectors catch paraphrases ("money arriving
   earlier"). RRF avoids score-scale calibration. Dense is optional: without an embedding
   backend the service still runs (BM25 only) and says so in `/readyz`.
4. **Extractive fallback generation.** Without an LLM key the Knowledge Agent composes
   an answer from the top chunks with citations. Evaluators can run the container with no
   credentials and still see the pipeline working; quality is lower and labelled.
5. **Guardrails before and after generation, plus a confidence gate.** Input checks stop
   abuse cheaply; output checks stop hallucinations that survive generation; the gate
   turns low-confidence answers into escalations instead of guesses.
6. **Escalation as an agent, not an exception handler.** Handoff needs its own tools,
   SLA text and idempotency, so it is modelled as a first-class agent.
7. **Deterministic tests via dependency injection.** `LLMClient` and tools are injected;
   tests use scripted responses, so CI never needs network or keys.
8. **Trace-first observability.** Every hop appends to a `Trace` object that is logged as
   one JSON line and served by `/v1/traces/{id}` with PII redaction.

## 2. Message workflow

1. Validate payload; enforce `message ≤ 2 000 chars`; rate limit per `user_id`.
2. Input guardrails: injection, unsafe, PII (redacted for logs), domain relevance.
   Blocked → immediate `200` with `guardrails.blocked=true` and a safe answer.
3. Router returns `{intent, plan[], confidence, language, rationale}`.
4. Pipeline executes plan steps in order, passing a shared `AgentContext`:
   - `knowledge` → retrieve top-k, optional `web_search`, generate answer + citations.
   - `support` → tool loop (max 3 steps), tool results stored in context.
   - `escalation` → ticket + handoff payload.
5. Output guardrails: strip invalid citations, redact PII, enforce confidence gate.
6. Compose response; record metrics, log and trace.

**Failure policy**: LLM error → rules router + extractive answer; tool error → agent
answers with the failure and escalates if the request cannot be completed; retrieval
empty → abstention → escalation.

## 3. RAG pipeline

| Stage | Implementation |
| --- | --- |
| Ingestion | `data/sources/urls.txt` (74 official URLs) fetched with httpx, with an optional Jina Reader fallback for sites that block datacenter IPs. Cached raw pages under `data/raw/`. |
| Cleaning | Remove reader headers, images, cookie banners, phone menus; drop blocks that repeat in >30 % of documents (navigation/footer suppression); drop 404 pages by title. |
| Chunking | Markdown-aware: split on headings, then paragraphs, target 900 characters, 150 overlap, keep heading breadcrumb as `section`. |
| Storage | `data/index/chunks.jsonl` + `bm25.json` + optional `vectors.npy`; deterministic chunk IDs `docslug-0007`. |
| Retrieval | BM25 (k1=1.5, b=0.75) over language-aware tokens (unicode, accent-folded, stopwords pt/en), dense cosine if vectors exist, reciprocal rank fusion `1/(60+rank)`. |
| Generation | Top 6 chunks (deduped by doc), token budget 6 000 chars, prompt requires citations `[chunk_id]`, abstains when `top_score < RAG_MIN_SCORE`, answers in the user's language. |

## 4. Guardrails

| Guardrail | Trigger | Action |
| --- | --- | --- |
| Size | > 2 000 chars | `413`-style validation message. |
| Prompt injection | Patterns for "ignore previous instructions", "system prompt", role override | Block, reason `prompt_injection`. |
| Unsafe | Violence, fraud, credential theft, card data requests | Block, reason `unsafe_request`. |
| PII | CPF/CNPJ/card/email/phone regex | Redact in logs and traces; warn in response; keep answer scoped. |
| Domain | No Getnet/payments intent and no greeting | Clarify or route to knowledge with low confidence → escalation. |
| Cross-user access | `user_id` mismatch in tool arguments | Refuse, reason `cross_user_access`. |
| Citation validity | Answer cites unknown chunk IDs | Strip citation, flag `invalid_citation`. |
| Confidence gate | `confidence < 0.45` after agents | Escalate with ticket. |

## 5. Observability and evaluation

- **Logs**: one JSON line per request: `ts`, `level`, `request_id`, `conversation_id`,
  `user_hash`, `route`, `plan`, `agents[].status`, `tools[]`, `guardrails`, `tokens`,
  `latency_ms`, `outcome`. No message text.
- **Metrics**: `agent_requests_total{route,status}`, `agent_step_duration_seconds`,
  `tool_calls_total{tool,status}`, `guardrail_blocks_total{reason}`,
  `llm_tokens_total{model,kind}`, `chat_latency_seconds`.
- **Traces**: in-memory ring buffer (500 entries) served by `/v1/traces/{id}`.
- **Evaluation**: `eval/dataset.jsonl` (30 cases: 10 brief messages, guardrails,
  cross-user, unknown user, smalltalk, PT/EN), metrics computed by
  `eval/run_eval.py`, threshold gate for CI, markdown report in `eval/reports/`.
- **Production monitoring proposal**: Prometheus scrape + Grafana dashboard (latency p95,
  block rate, escalation rate, tool error rate, tokens/request), alert on p95 > 8 s,
  escalation rate > 25 % or guardrail block spike.

## 6. Testing strategy

| Level | What | Doubles |
| --- | --- | --- |
| Unit | Chunker, cleaner, BM25, RRF, guardrails, router rules, tool validation | none |
| Contract | Response schema against `specs/contracts/openapi.yaml` | scripted LLM |
| Integration | `/v1/chat` end-to-end per scenario, tools against seeded SQLite | scripted LLM, fake search |
| Regression/E2E | 10 brief scenarios + guardrails with a recording LLM double | recorded fixtures |
| Performance | p95 latency in offline mode with 50 requests | none |
| Evaluation | Golden dataset, routing/groundedness metrics | live or extractive |

CI runs `ruff`, `mypy`, `pytest --cov` (≥ 85 %) and a Docker build.

## 7. Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| Site blocks crawlers (Akamai) | Reader fallback + cached raw corpus shipped in the repo. |
| LLM hallucinated product facts | Strict grounding prompt, citation validation, abstention gate, eval dataset. |
| Tool argument injection | Pydantic validation, user scope enforced server-side. |
| Latency spikes | Timeouts, bounded tool loop, rules fallback, metrics and alerts. |
| Prompt injection via retrieved pages | Retrieved text is wrapped as untrusted data and never treated as instructions. |
