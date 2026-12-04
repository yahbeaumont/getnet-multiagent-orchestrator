# Architecture

This document goes deeper than the README: component responsibilities, runtime flows, the data model
and the architecture decisions (ADRs) behind them.

## 1. Context

Getnet merchants ask questions in Portuguese or English that fall into three families:

| Family | Example | Needs |
|---|---|---|
| Product knowledge | "What's the difference between Get Clássica and Get Smart?" | Official documentation, citations, no invention |
| Account support | "When will yesterday's sales be deposited?" | The merchant's own data, deterministic facts |
| Human handoff | "I want to talk to someone about a chargeback" | A ticket, a queue, an SLA |

A single prompt cannot do all three safely: product answers need grounding, account answers need
authorisation and exact numbers, and sensitive cases need a human. Splitting responsibilities into
agents keeps each prompt small and each failure mode isolated.

## 2. Components

```mermaid
flowchart TB
    subgraph API
      R[routes.py]
      SC[schemas.py]
    end
    subgraph Orchestration
      O[pipeline.py]
      TR[Trace / Metrics / Logs]
    end
    subgraph Agents
      RT[Router]
      KN[Knowledge]
      SU[Support]
      ES[Escalation]
    end
    subgraph Capabilities
      RET[HybridRetriever]
      IDX[(KnowledgeIndex)]
      WS[WebSearch + LiveData]
      CT[CustomerTools]
      DB[(SQLite)]
    end
    R --> O
    O --> RT
    O --> KN
    O --> SU
    O --> ES
    KN --> RET --> IDX
    KN --> WS
    SU --> CT --> DB
    ES --> CT
    O --> TR
```

| Component | Responsibility | Does not |
|---|---|---|
| `api/routes.py` | HTTP concerns: validation, rate limit, status codes | Business logic |
| `orchestrator/pipeline.py` | Plan execution, composition, escalation policy, tracing | Call tools directly |
| `agents/router.py` | Choose agents and order | Answer the user |
| `agents/knowledge.py` | Retrieval, rerank, grounded generation, web data | Touch merchant data |
| `agents/support.py` | Tool loop over merchant data | Invent values |
| `agents/escalation.py` | Ticket, queue, SLA, operator summary | Decide when to escalate |
| `guardrails/` | Block, redact, gate confidence | Rewrite answers |
| `core/observability.py` | Trace, JSON logs, Prometheus | Persist traces |

The orchestrator owns policy; agents own capability. That split is what makes the escalation rules
testable without a model: the pipeline decides, the agent executes.

## 3. Runtime flows

### Knowledge question

```mermaid
sequenceDiagram
    participant C as Client
    participant O as Orchestrator
    participant RT as Router
    participant KN as Knowledge
    participant R as Retriever
    participant L as LLM
    C->>O: POST /v1/chat
    O->>O: input guardrails
    O->>RT: plan(message)
    RT->>L: structured JSON
    L-->>RT: {"plan":["knowledge"],...}
    O->>KN: run(context)
    KN->>R: hybrid search + expansion fallback
    R-->>KN: 12 candidates
    KN->>L: rerank (sufficient?)
    L-->>KN: chunk_ids + sufficient
    KN->>L: grounded generation with chunk IDs
    L-->>KN: answer with [citations]
    KN->>KN: validate citations
    KN-->>O: AgentResult
    O->>O: output guardrails, trace, metrics
    O-->>C: 200 JSON
```

### Account question with a tool loop

```mermaid
sequenceDiagram
    participant O as Orchestrator
    participant SU as Support
    participant L as LLM
    participant T as Tools
    O->>SU: run(context)
    SU->>L: messages + tool specs
    L-->>SU: tool_call get_sales_and_settlements
    SU->>T: execute(user_id from request)
    T-->>SU: sales JSON + summary
    SU->>L: tool result
    L-->>SU: final answer
    SU-->>O: AgentResult(tool_calls=[...])
```

### Escalation

```mermaid
sequenceDiagram
    participant O as Orchestrator
    participant ES as Escalation
    participant DB as Tickets
    O->>O: reason = explicit | sensitive | not_found | device | abstained | low_confidence
    O->>ES: run(context, reason, summary)
    ES->>DB: recent ticket? (30 min window)
    alt recent ticket
      DB-->>ES: reuse
    else none
      ES->>DB: INSERT ticket (queue, priority, SLA)
    end
    ES-->>O: AgentResult + Handoff
    O-->>Client: answer + handoff{ticket_id, queue, sla}
```

## 4. Data model

```mermaid
erDiagram
    CUSTOMERS ||--o{ TERMINALS : owns
    CUSTOMERS ||--o{ TRANSACTIONS : makes
    CUSTOMERS ||--o{ TICKETS : opens
    CUSTOMERS {
      text user_id PK
      text name
      text document
      text plan
      text bank_account
    }
    TERMINALS {
      text terminal_id PK
      text model
      text firmware
      text connectivity
      text last_seen
    }
    TRANSACTIONS {
      int id PK
      text method
      int amount_cents
      text settlement_date
      text settlement_status
      text reason
      text nsu
    }
    TICKETS {
      text ticket_id PK
      text category
      text priority
      int sla_hours
      text queue
      text status
    }
```

Transactions are seeded relative to `date.today()` (business-day settlement), so the demo always has
a meaningful "yesterday". The seed data is synthetic; no real merchant data is used.

## 5. Architecture decisions

### ADR-1: Explicit orchestration instead of an agent framework

**Context.** Four agents, one entry point, bounded plans.
**Decision.** A hand-written pipeline (`orchestrator/pipeline.py`) with typed `AgentContext` and
`AgentResult` contracts.
**Why.** Frameworks hide control flow behind abstractions; tracing, retries, fallbacks and the
confidence gate are the core of this challenge. ~170 lines of explicit code are easier to test and
explain than a graph runtime, and there is no dependency to pin.
**Trade-off.** We implement tool-loop bookkeeping ourselves (~60 lines). Acceptable at this size.

### ADR-2: Deterministic fallback for every LLM call

**Context.** Evaluators may run the service without an API key; production may lose the provider.
**Decision.** `LLM_PROVIDER=none` switches to a rules router, extractive answers and template replies.
**Why.** The service stays useful and testable offline, and every failure degrades instead of
crashing. The evaluation dataset passes in both modes.
**Trade-off.** Extractive answers are less fluent; they are a floor, not the product.

### ADR-3: Hybrid retrieval with reciprocal rank fusion

**Context.** Product names live in headings; merchants use EN and PT; the corpus is small (~480
chunks).
**Decision.** BM25 (title weighted ×2, section included) + a 512-d hashing embedder, fused with RRF
(k=60), plus an EN↔PT lexicon used only as a fallback.
**Why.** BM25 is exact and explainable; the dense channel recovers paraphrases; RRF needs no score
calibration between the two. No external model means no download, no key and fast cold starts.
**Trade-off.** Hashing embeddings are weaker than trained ones. The `embed()` seam allows swapping in
OpenAI/BGE embeddings without touching the retriever.

### ADR-4: Abstain over hallucinate

**Context.** RAG systems fail confidently on off-corpus questions ("capital da Mongólia" matched
"capital de giro").
**Decision.** Three layers: minimum relevance (0.33), a rule that multi-term questions must match at
least two distinct terms, and an LLM rerank with an explicit `sufficient` flag. Failure → abstain →
escalation.
**Why.** A handoff is a safe outcome; a wrong financial answer is not.
**Trade-off.** Some answerable questions are escalated (e.g. niche product details). Tuned on the
evaluation set; the thresholds are configuration, not constants.

### ADR-5: SQLite for the demo domain

**Context.** The support agent needs relational data (customers, terminals, transactions, tickets).
**Decision.** SQLite with a seeded schema, parameterised queries and a connection created at startup.
**Why.** Zero infrastructure, deterministic tests with a temp file, and the SQL is the same one a
Postgres deployment would use.
**Trade-off.** Concurrent writes are serialised. Production would use Postgres and a connection pool;
the tool layer is the only place that changes.

### ADR-6: In-process tracing, Prometheus metrics, JSON logs

**Context.** Bonus: observability without external infrastructure.
**Decision.** A bounded `TraceStore` (ring buffer), a private Prometheus registry, one JSON log line
per request.
**Why.** The trace is the unit the demo inspects and the API exposes (`/v1/traces/{id}`); metrics are
scrapeable; logs are structured for Loki/ELK. No agent framework or APM agent required.
**Trade-off.** Traces are per-replica and ephemeral. Production: OTel SDK + Tempo/Jaeger, Redis for
shared traces.

### ADR-7: Trust boundary at the API

**Context.** `user_id` arrives in the request body.
**Decision.** The API treats `user_id` as authenticated, never passes it to the model as an argument,
hashes it in logs, and scopes every SQL query by it. Cross-user attempts are blocked by guardrails.
**Why.** Prompt injection must not become data exfiltration. In production the identity would come
from a verified token; the tool contract stays the same.

## 6. Failure handling

| Failure | Behaviour |
|---|---|
| LLM timeout / API error | Retries (SDK), then rules/extractive/template fallback; `LLMError` logged |
| Invalid router JSON | Rules router |
| Rerank invalid JSON | Keep retrieval order |
| Generation without valid citations | Extractive answer, confidence capped at 0.6 |
| Tool error | Answer says what is unavailable; escalation offered |
| Unknown customer | `customer_not_found` → abstain → escalation (no invented data) |
| Index missing | Service starts, `/readyz` reports `degraded`, retrieval abstains |
| Rate limit exceeded | `429` + `Retry-After` |

## 7. Deployment

Single container, non-root user, healthcheck on `/healthz`, `uvicorn` with one worker (SQLite and the
in-memory trace store are per-process). Horizontal scaling requires Postgres, Redis (rate limit and
traces) and a shared vector store; the API is stateless otherwise.
