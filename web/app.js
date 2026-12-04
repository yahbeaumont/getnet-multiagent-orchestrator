/* Static prototype: replays recorded traces or queries a live instance. */

const STEP_LABELS = {
  input_guardrails: "Input guardrails",
  router: "Router plan",
  knowledge_agent: "Knowledge Agent",
  support_agent: "Customer Support Agent",
  escalation_agent: "Escalation Agent",
  output_guardrails: "Output guardrails",
  blocked: "Blocked",
  response: "Response",
};

const state = { traces: [], current: null, mode: "recorded" };

const el = (id) => document.getElementById(id);
const esc = (value) =>
  String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");

function detailFor(step) {
  const d = step.detail || {};
  if (step.name === "router") {
    return `${d.intent || "?"} → [${(d.plan || []).join(", ")}] · confidence ${fmt(d.confidence)} · ${d.mode || ""}`;
  }
  if (step.name === "knowledge_agent") {
    const notes = d.notes || {};
    const bits = [
      d.abstained ? "abstained" : "answered",
      notes.reason ? `reason ${notes.reason}` : "",
      `confidence ${fmt(d.confidence)}`,
      notes.retrieval_mode ? `retrieval ${notes.retrieval_mode}` : "",
      notes.best_relevance !== undefined ? `best ${fmt(notes.best_relevance)}` : "",
      `${d.citations || 0} citation(s)`,
    ];
    return bits.filter(Boolean).join(" · ");
  }
  if (step.name === "support_agent") {
    const tools = (d.tools || []).join(", ") || "no tools";
    return `${d.abstained ? "abstained" : "answered"} · confidence ${fmt(d.confidence)} · ${tools}`;
  }
  if (step.name === "escalation_agent") {
    return d.ticket ? `ticket ${d.ticket}${d.reason ? " · " + d.reason : ""}` : "handoff prepared";
  }
  if (step.name === "output_guardrails") {
    const flags = (d.flags || []).map((f) => f.code).join(", ");
    return flags || "clean";
  }
  if (step.name === "blocked") return `reason: ${d.reason || "guardrail"}`;
  if (step.name === "response") {
    return `${d.outcome} · ${(d.agents || []).join(" → ")} · ${d.latency_ms} ms`;
  }
  return "";
}

const fmt = (value) =>
  value === undefined || value === null || Number.isNaN(Number(value))
    ? "–"
    : Number(value).toFixed(2);

function stepClass(step) {
  if (step.name === "blocked" || (step.detail && step.detail.abstained)) return "blocked";
  return step.status === "error" ? "error" : "ok";
}

function renderTimeline(trace) {
  const steps = (trace && trace.steps) || [];
  return `<div class="timeline">${steps
    .map((step) => {
      const detail = detailFor(step);
      return `<div class="step ${stepClass(step)}">
        <span class="step-dot">${step.status === "error" ? "!" : "•"}</span>
        <div>
          <div class="step-name">${esc(STEP_LABELS[step.name] || step.name)}</div>
          ${detail ? `<div class="step-detail">${esc(detail)}</div>` : ""}
        </div>
        <span class="step-ms">${step.duration_ms} ms</span>
      </div>`;
    })
    .join("")}</div>`;
}

function renderResult(data, trace) {
  const r = data.result || data;
  const confidence = Math.max(0, Math.min(1, Number(r.confidence) || 0));
  const flags = (r.guardrails && r.guardrails.flags) || [];
  const citations = r.citations || [];
  const tools = r.tool_calls || [];
  const handoff = r.handoff;

  const meta = `
    <div class="result-meta">
      <span class="pill">route <strong>${esc(r.route || "–")}</strong></span>
      <span class="pill">agents <strong>${esc((r.agent_path || []).join(" → ") || "–")}</strong></span>
      <span class="pill confidence">confidence <span class="bar"><span style="width:${confidence * 100}%"></span></span><strong>${fmt(confidence)}</strong></span>
      <span class="pill">latency <strong>${esc(r.latency_ms ?? "–")} ms</strong></span>
      <span class="pill">mode <strong>${esc(r.usage ? r.usage.mode : r.mode || "–")}</strong></span>
      ${r.usage ? `<span class="pill">tokens <strong>${(r.usage.prompt_tokens || 0) + (r.usage.completion_tokens || 0)}</strong></span>` : ""}
    </div>`;

  const handoffBlock = handoff
    ? `<div class="block handoff"><h4>Human handoff</h4><ul>
        <li>ticket <strong>${esc(handoff.ticket_id)}</strong></li>
        <li>queue <strong>${esc(handoff.queue)}</strong></li>
        <li>SLA <strong>${esc(handoff.sla)}</strong></li>
        <li>reason ${esc(handoff.reason)}</li>
      </ul></div>`
    : "";

  const toolsBlock = tools.length
    ? `<div class="block"><h4>Tool calls</h4>${tools
        .map(
          (tool) => `<div class="tool-row">
            <span class="tool-name">${esc(tool.tool)}</span>
            <span class="tool-status ${esc(tool.status)}">${esc(tool.status)}</span>
            <span class="tool-ms">${esc(tool.latency_ms)} ms</span>
            <span class="tool-summary">${esc(tool.summary)}</span>
          </div>`
        )
        .join("")}</div>`
    : "";

  const citationsBlock = citations.length
    ? `<div class="block"><h4>Citations</h4><ul>${citations
        .map(
          (citation) =>
            `<li><a href="${esc(citation.url)}" target="_blank" rel="noopener">${esc(citation.title)}</a> <span class="step-detail">${esc(citation.chunk_id)}${citation.section ? " · " + esc(citation.section) : ""}</span></li>`
        )
        .join("")}</ul></div>`
    : "";

  const flagsBlock = flags.length
    ? `<div class="block"><h4>Guardrail flags</h4><ul>${flags
        .map((flag) => `<li><code>${esc(flag.code)}</code> · ${esc(flag.severity)}${flag.detail ? " · " + esc(flag.detail) : ""}</li>`)
        .join("")}</ul></div>`
    : "";

  const answer = (r.answer || "").split(/\n{2,}/).map((p) => `<p>${esc(p)}</p>`).join("");

  return `${meta}
    <div class="answer"><h4>Answer</h4>${answer}</div>
    ${handoffBlock}${toolsBlock}${citationsBlock}${flagsBlock}
    ${trace ? renderTimeline(trace) : ""}
    <details><summary>Raw JSON response</summary><pre class="json">${esc(JSON.stringify(r, null, 2))}</pre></details>`;
}

function showScenario(id) {
  const scenario = state.traces.find((item) => item.id === id);
  if (!scenario) return;
  state.current = id;
  document.querySelectorAll(".scenario").forEach((button) => {
    button.classList.toggle("active", button.dataset.id === id);
  });
  const panel = el("result-panel");
  panel.innerHTML = `
    <div class="result-head">
      <div>
        <span class="tag ${esc(scenario.tag)}">${esc(scenario.tag)}</span>
        <h3>${esc(scenario.label)}</h3>
      </div>
      <span class="meta">user ${esc(scenario.user_id)} · ${esc(scenario.trace?.duration_ms ?? "–")} ms total</span>
    </div>
    <div class="message-bubble"><small>Merchant message</small>${esc(scenario.message)}</div>
    ${renderResult(scenario, scenario.trace)}`;
}

function renderScenarioList() {
  el("scenario-list").innerHTML = state.traces
    .map(
      (scenario) => `<button class="scenario" data-id="${esc(scenario.id)}">
        <span class="tag ${esc(scenario.tag)}">${esc(scenario.tag)}</span>
        <span class="label">${esc(scenario.label)}</span>
        <span class="meta">${esc(scenario.message.slice(0, 62))}${scenario.message.length > 62 ? "…" : ""}</span>
      </button>`
    )
    .join("");
  document.querySelectorAll(".scenario").forEach((button) => {
    button.addEventListener("click", () => {
      showScenario(button.dataset.id);
      if (window.matchMedia("(max-width: 980px)").matches) {
        el("result-panel").scrollIntoView({ behavior: "smooth", block: "start" });
      }
    });
  });
}

async function sendLive(event) {
  event.preventDefault();
  const button = event.target.querySelector("button[type=submit]");
  const base = el("live-base").value.replace(/\/$/, "");
  const payload = { message: el("live-message").value, user_id: el("live-user").value };
  button.disabled = true;
  button.textContent = "Waiting for agents…";
  el("result-panel").innerHTML = `<div class="empty-state">Running the orchestration…</div>`;
  try {
    const response = await fetch(`${base}/v1/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail ? JSON.stringify(data.detail) : `HTTP ${response.status}`);
    let trace = null;
    try {
      const traceResponse = await fetch(`${base}${data.trace_url}`);
      if (traceResponse.ok) trace = (await traceResponse.json()).trace;
    } catch (_) {
      /* trace is optional in live mode */
    }
    el("result-panel").innerHTML = `
      <div class="result-head">
        <div><span class="tag ${tagFor(data)}">${tagFor(data)}</span><h3>Live response</h3></div>
        <span class="meta">${esc(data.request_id)}</span>
      </div>
      <div class="message-bubble"><small>Merchant message</small>${esc(payload.message)}</div>
      ${renderResult(data, trace)}`;
  } catch (error) {
    el("result-panel").innerHTML = `<div class="empty-state">
      <p><strong>Could not reach the API.</strong></p>
      <p>${esc(error.message)}</p>
      <p>Start it with <code>docker compose up --build</code> and check the base URL.</p>
    </div>`;
  } finally {
    button.disabled = false;
    button.textContent = "Send request";
  }
}

function tagFor(data) {
  if (data.guardrails && data.guardrails.blocked) return "Guardrail";
  if (data.handoff) return "Escalation";
  return (data.agent_path || []).includes("support") ? "Support" : "Knowledge";
}

function setMode(mode) {
  state.mode = mode;
  document.querySelectorAll(".mode").forEach((button) => {
    const active = button.dataset.mode === mode;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", String(active));
  });
  el("scenario-list").classList.toggle("hidden", mode === "live");
  el("live-form").classList.toggle("hidden", mode !== "live");
  if (mode === "recorded" && state.traces.length) {
    showScenario(state.current || state.traces[0].id);
  } else if (mode === "live") {
    el("result-panel").innerHTML = `<div class="empty-state">Configure the API and send a message. The response and its trace will appear here.</div>`;
  }
}

async function init() {
  document.querySelectorAll(".mode").forEach((button) => {
    button.addEventListener("click", () => setMode(button.dataset.mode));
  });
  el("live-form").addEventListener("submit", sendLive);
  try {
    const response = await fetch("data/traces.json");
    state.traces = await response.json();
    renderScenarioList();
    showScenario(state.traces[0].id);
  } catch (error) {
    el("result-panel").innerHTML = `<div class="empty-state">Could not load <code>data/traces.json</code>: ${esc(error.message)}</div>`;
  }
}

init();
