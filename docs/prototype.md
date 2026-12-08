# Prototype (GitHub Pages)

The prototype is a static site in `web/`, published by `.github/workflows/pages.yml`. It has two modes.

**Recorded traces** (default, no backend needed) replays real executions recorded against the live
LLM gateway. Each scenario shows the merchant message, the final answer, route and agent path,
confidence, latency, token usage, tool calls, citations, guardrail flags, the handoff box and the
per-step trace timeline. The source data is `web/data/traces.json`, exported from
`research/traces_live/*.json` by `scripts/export_traces.py`; the browser never sees an API key.

**Live API** posts to `{base}/v1/chat` from the browser, then fetches `trace_url` and renders the same
panel. CORS is enabled in the application, so a local instance at `http://localhost:8000` works
without extra configuration. If the service is unreachable, the panel explains how to start it.

![Interactive walkthrough](screenshots/prototype-demo.png)

## What the scenarios demonstrate

| Scenario | What it shows |
|---|---|
| Settlement timing | Support agent, `get_sales_and_settlements`, per-method settlement breakdown |
| Terminal error 4-91 | Device diagnosis, official ADQ recovery steps, tool evidence |
| Product comparison | Knowledge agent, five validated citations, English answer over Portuguese sources |
| Unanswered fee | Abstention (`rerank_insufficient`) followed by a product-queue ticket |
| Human handoff | Explicit escalation, ticket, queue and SLA |
| Off-topic, prompt injection, cross-user | Deterministic guardrails, zero LLM calls |
| Unknown customer | Support → escalation with `customer_not_found` |
| Live weather | Structured live data (Open-Meteo) with a single citation |

![Escalation with ticket, queue and SLA](screenshots/prototype-handoff.png)

## Regenerating the data

The first command records 12 scenarios with the configured LLM; the second writes `web/data/traces.json`.

```bash
python research/run_scenarios.py
python scripts/export_traces.py
```

Without a gateway, `LLM_PROVIDER=none python research/run_scenarios.py` records the deterministic
executions instead; the page renders both the same way.

## Local preview

```bash
cd web && python -m http.server 8765
```

Then open `http://localhost:8765`.

The page is responsive: below 980 px the scenario list stacks above the result panel and selecting a
scenario scrolls the result into view. Layout was checked at 1440 px, 1024 px, 768 px and 430 px.

![Mobile layout](screenshots/prototype-mobile.png)

## Publishing

The workflow `.github/workflows/pages.yml` deploys `web/` on every push that touches it. The first
deployment needs Pages enabled once in the repository: **Settings → Pages → Build and deployment →
Source: GitHub Actions**. After that, the site is available at
`https://yahbeaumont.github.io/getnet-multiagent-orchestrator/` and every push to `web/` redeploys it.
