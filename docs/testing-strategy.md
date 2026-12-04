# Testing strategy

The goal is to trust the orchestration without paying for an LLM call on every test, and to make
agent behaviour reproducible enough to catch regressions.

## 1. Test pyramid

| Layer | Count | Speed | What it protects |
|---|---|---|---|
| Unit | 47 | ms | Chunking, BM25/RRF, router rules, guardrails, tools, escalation, web parsing, rate limiter |
| Contract | 3 | ms | OpenAPI paths and required fields match the running app |
| Integration (HTTP) | 10 | ~1 s each | Routes, status codes, traces, metrics, rate limit, validation |
| End-to-end | 7 | ~1 s each | The brief's scenarios through `TestClient` |
| Evaluation | 16 cases | ~2 min with LLM | Answer quality, routing and handoff accuracy |

Total: 74 tests, 80% line coverage, no network, no API key.

## 2. Determinism by design

| Source of non-determinism | Test double |
|---|---|
| LLM | `LLM_PROVIDER=none` (extractive) or `ScriptedLLM` with queued responses |
| Clock | `CustomerTools(conn, today=date(2026, 12, 4))` and a fixed seed date |
| Database | `init_db(tmp_path / "test.sqlite3")` per test |
| HTTP (weather, FX, Bing) | `respx` mocks the exact endpoints |
| Index | The committed `data/index` (real retrieval) or an empty index for abstention tests |

`ScriptedLLM` covers the LLM-only branches: a valid plan, an invalid plan, a tool-call turn followed
by a final answer, and an `LLMError` that must trigger the rules fallback. This is how the LLM paths
stay covered without a key.

## 3. What each layer proves

**Unit.** `test_rag.py` proves chunk IDs are stable, chunk sizes respect the target, overlap exists
and retrieval finds the Get Smart page. `test_router.py` proves keyword routing, JSON fence parsing,
plan deduplication, invalid-plan rejection and the LLM error fallback. `test_guardrails.py` covers
every block and redaction rule in both languages. `test_support_agent.py` proves amounts, the delayed
transaction warning, official ADQ steps, tool scoping by `user_id` and the deterministic fallback
when the LLM fails. `test_tools_web.py` mocks Open-Meteo, ExchangeRate-API and Bing, and asserts the
cache avoids a second HTTP call.

**Contract.** `test_contract.py` parses `specs/contracts/openapi.yaml` and fails if a path is missing
from the app or a required field disappears from the request/response. The spec is executable.

**Integration.** `test_api.py` exercises the real app (real index, temp DB) through `TestClient`:
response schema, support/knowledge/escalation paths, blocked requests, trace retrieval, metrics,
`422` validation and `429` rate limiting.

**End-to-end.** `test_e2e.py` parametrises the brief's scenarios and asserts the agent path, handoff
presence, non-empty answer and confidence bounds. Marked `slow` so `make test-fast` can skip them.

**Evaluation.** `eval/run_eval.py` scores the dataset (expected agents, handoff, required keywords,
forbidden phrases), reports routing/handoff accuracy and p50/p95 latency, and exits non-zero below a
threshold. CI runs it in deterministic mode; developers run it against the live model before
releasing prompt changes. The same dataset is the regression gate for prompt edits.

## 4. Integration testing the orchestration

The hard part of agent testing is that behaviour is a composition of model output, retrieval and
tools. The strategy is to test the composition at the seams:

1. **Plan execution** is tested with a router returning a fixed plan (rules router or ScriptedLLM),
   so the pipeline's ordering, merging and escalation policy are deterministic.
2. **Agent contracts** are tested directly with `AgentContext`/`AgentResult`, so each agent can be
   exercised without HTTP.
3. **Tool loops** are tested by scripting the model's tool call and asserting the executed tool, the
   arguments and the final answer.
4. **Failure injection**: LLM errors, invalid JSON, empty retrieval, unknown customer, ticket
   creation failure paths and rate limiting.
5. **End-to-end** tests only assert the contract and routing, not exact wording, so prompts can
   evolve without brittle snapshots.

## 5. Non-functional coverage

| Concern | Test |
|---|---|
| Security | Injection, unsafe request, cross-user access, PII redaction in input and output |
| Reliability | Fallback paths for every LLM call; index-missing behaviour |
| Performance | p50/p95 latency reported by the evaluation runner |
| Privacy | Traces/logs store `user_hash`, never the raw `user_id`; PII masked |

## 6. CI pipeline

`.github/workflows/ci.yml` runs on every push and pull request:

1. `ruff check` + `ruff format --check`
2. `mypy app`
3. `pytest --cov=app` (deterministic mode)
4. `python -m eval.run_eval --threshold 0.8`
5. Docker build, container start, `/readyz` wait and a live `POST /v1/chat` smoke test asserting the
   support agent and tool calls.

## 7. Next steps

- **Mutation testing** (mutmut) on the guardrails and retriever, where correctness matters most.
- **LLM-as-judge** on a larger golden set for fluency and faithfulness, sampled in nightly runs.
- **Load testing** (k6) against `/v1/chat` with `LLM_PROVIDER=none` to size the deterministic path.
- **Property-based tests** (Hypothesis) for the redaction regexes and the chunker.
- **Snapshot tests** for prompts, so prompt changes are reviewed like code.
