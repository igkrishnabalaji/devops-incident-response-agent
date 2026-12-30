"use strict";
const byId = id => document.getElementById(id);
const labels = {
  investigating: "Investigating", awaiting_approval: "Needs approval", diagnosed: "Diagnosed",
  verifying: "Verifying", resolved: "Resolved", escalated: "Escalated", paused: "Paused",
  remediating: "Applying change", manual: "Manual takeover"
};
const planningLabels = {
  get_service_health: "Check service health", get_cpu_usage: "Check CPU usage",
  get_memory_usage: "Check memory", fetch_logs: "Inspect logs",
  get_deployment_history: "Compare releases", search_past_incidents: "Look for similar incidents",
  cpu: "Identify CPU saturation", deploy: "Identify release failure", crash: "Identify service crash"
};
const toolLabels = {
  get_service_health: "Service health", get_cpu_usage: "CPU usage", get_memory_usage: "Memory usage",
  fetch_logs: "Application logs", get_deployment_history: "Deployment history",
  search_past_incidents: "Similar incidents"
};
const decisionLabels = {
  approve: "Approved", reject: "Rejected", request_check: "Requested check", take_over: "Took over"
};
let selected = null;
let timer;
let generation = 0;

// Local, decorative line icons. All text still comes from regular DOM text nodes.
const paths = {
  layers: "m12 3 10 5-10 5L2 8z M2 12l10 5 10-5 M2 16l10 5 10-5",
  moon: "M20.8 14A9 9 0 0 1 10 3.2 9 9 0 1 0 20.8 14Z",
  sun: "M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0 M12 2v2 M12 20v2 M2 12h2 M20 12h2 M5 5l1.5 1.5 M17.5 17.5 19 19 M19 5l-1.5 1.5 M6.5 17.5 5 19",
  sliders: "M3 7h4m5 0h9M3 17h9m5 0h4M12 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M17 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0",
  inbox: "M3 13l3-9h12l3 9v6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z M3 13h5l2 3h4l2-3h5",
  history: "M3 11a9 9 0 1 1 2 7M3 4v7h6 M12 7v5l3 2",
  play: "M7 4.7a.8.8 0 0 1 1.2-.7l11.4 7.3a.8.8 0 0 1 0 1.4L8.2 20a.8.8 0 0 1-1.2-.7Z",
  database: "M4 6a8 3.3 0 0 0 16 0 8 3.3 0 0 0-16 0v12a8 3.3 0 0 0 16 0V6 M4 12a8 3.3 0 0 0 16 0",
  trace: "M4 3h6v6H4z M14 15h6v6h-6z M7 9v6q0 3 3 3h4 M10 6h8v5",
  spark: "M10 4c1 6 2 7 8 8-6 1-7 2-8 8-1-6-2-7-8-8 6-1 7-2 8-8Z M19 2v5m-2.5-2.5h5 M19 17v4m-2-2h4",
  server: "M4 4h16a1 1 0 0 1 1 1v4a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1Z M4 14h16a1 1 0 0 1 1 1v4a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-4a1 1 0 0 1 1-1Z M7 7h.5M7 17h.5",
  alert: "M10.5 4.2a1.75 1.75 0 0 1 3 0L22 19a1.35 1.35 0 0 1-1.2 2H3.2A1.35 1.35 0 0 1 2 19Z M12 9v5m0 3h.01",
  time: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 7v5l3 2",
  chip: "M5 5h14v14H5z M9 9h6v6H9z M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3M19 9h3m-3 6h3",
  check: "m5 12 4 4L19 6",
  close: "M6 6l12 12M6 18 18 6",
  user: "M16 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0 M4 21v-1a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v1",
  search: "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0 M15 15l6 6",
  file: "M6 3h8l5 5v13H5V3z M14 3v6h5 M9 13h6m-6 4h4",
  bolt: "M13 2 4 14h7l-1 8 10-13h-8z",
  down: "m6 9 6 6 6-6",
  pulse: "M2 12h5l3-8 4 16 3-8h5",
  terminal: "m4 6 6 6-6 6m9 0h7",
  branch: "M4 5h6a3 3 0 0 1 3 3v8a3 3 0 0 0 3 3h4 M13 11h4a3 3 0 0 0 3-3V5M4 3v4 M18 5h4 M20 17v4"
};
function svg(tag, attrs) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
  return node;
}
function icon(name) {
  const node = svg("svg", {viewBox: "0 0 24 24", class: "icon", "aria-hidden": true});
  node.append(svg("path", {d: paths[name], fill: name === "play" ? "currentColor" : "none"}));
  return node;
}
function decorate() {
  for (const node of document.querySelectorAll("[data-icon]")) node.prepend(icon(node.dataset.icon));
  const theme = byId("theme");
  const update = dark => {
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    theme.setAttribute("aria-pressed", String(dark));
    theme.title = dark ? "Switch to light mode" : "Switch to dark mode";
  };
  update(document.documentElement.dataset.theme === "dark");
  theme.onclick = () => {
    update(document.documentElement.dataset.theme !== "dark");
    try { localStorage.setItem("incident-lab-theme", document.documentElement.dataset.theme); } catch {}
  };
  // A decorative mesh in the masthead, independent of the incident's readings.
  for (let n = 0; n < 32; n++) {
    const path = "M0 " + (133 + 2*n) + " C190 " + (166 - 4*n) + " 225 " + (39 + 5*n) +
      " 395 " + (100 + 1.7*n) + " S600 " + (-43 + 5*n) + " 737 " + (54 + 2*n) +
      " S900 " + (103 - 2*n) + " 970 " + (44 - 2*n);
    byId("contours").append(svg("path", {d: path, opacity: n % 8 === 0 ? .9 : .55, "stroke-width": .9}));
  }
}

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
function box(cls, ...nodes) {
  const node = el("div", undefined, cls);
  node.append(...nodes);
  return node;
}
async function api(path, data) {
  const response = await fetch("/api/" + path, data === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(data)
  });
  const value = await response.json();
  if (!response.ok) throw new Error(typeof value.detail === "string" ? value.detail : "Request failed");
  return value;
}
function showError(error) {
  byId("error").hidden = false;
  byId("error").textContent = error.message + " Refresh to check the latest state.";
}
function button(label, command, state, extra = () => ({})) {
  const primary = command === "approve" || command === "resume";
  const btn = el("button", label, primary ? "primary" : "");
  btn.type = "button";
  btn.dataset.command = command;
  btn.prepend(icon({approve: "check", reject: "close", take_over: "user", request_check: "search", resume: "play"}[command]));
  btn.onclick = async () => {
    const id = state.id;
    if (selected !== id) return;
    const controls = btn.closest(".callout").querySelectorAll("button, select, textarea");
    const data = {command, review_id: state.review_id, ...extra()};
    controls.forEach(node => node.disabled = true);
    try {
      await api("incidents/" + id + "/decision", data);
      if (selected === id) await select(id, true);
    } catch (error) {
      controls.forEach(node => node.disabled = false);
      showError(error);
    }
  };
  return btn;
}

function checkResult(tool, result) {
  if (!result) return "Check unavailable. Review the remaining evidence before deciding.";
  if (tool === "search_past_incidents") return result.matches.join(" · ") || "No similar incidents found.";
  if (tool === "fetch_logs") return result.message;
  if (tool === "get_deployment_history") {
    return "Current " + result.current + " · Previous " + result.previous +
      (result.changed_recently ? " · Recent release" : " · No recent changes");
  }
  if (tool === "get_service_health") {
    return result.status + " · " + result.error_pct + "% errors" +
      (result.p95_ms == null ? "" : " · p95 latency " + result.p95_ms + " ms");
  }
  return result.percent + "%";
}
function reviewCard(state) {
  const release = state.evidence.get_deployment_history;
  const rollback = state.action === "rollback_deployment";
  const action = rollback
    ? "Roll back checkout-api from " + release.current + " to " + release.previous + "?"
    : "Restart the checkout-api worker?";
  const reason = rollback
    ? "Errors rose from " + release.previous_error_pct + "% to " + release.current_error_pct +
      "% on the new release. A rollback may briefly interrupt checkout."
    : state.cause === "cpu" ? "Logs show a worker retry loop. Restarting may interrupt in-flight requests."
      : "The service is down and logs show an unexpected worker exit.";
  const card = box("callout review", box("eyebrow", icon("user"), "Human review"),
    el("h3", action), el("p", reason));
  const lastReview = state.reviews?.at(-1);
  if (lastReview?.command === "request_check") {
    const tool = lastReview.tool;
    const result = state.evidence[tool];
    card.append(box("readout", el("strong", toolLabels[tool]), el("p", checkResult(tool, result))));
  }
  const note = el("textarea");
  note.id = "note";
  note.rows = 2;
  note.maxLength = 500;
  note.placeholder = "Record your reasoning for this decision";
  const label = el("label", "Operator note · optional, saved locally");
  label.htmlFor = note.id;
  const reasonData = () => ({note: note.value.trim()});
  card.append(label, note, box("actions",
    button("Approve change", "approve", state, reasonData),
    button("Reject", "reject", state, reasonData),
    button("Take over", "take_over", state, reasonData)));
  card.append(el("p", "Reject to escalate. Take over to stop automation and handle the incident yourself.", "hint"));
  const choices = Object.keys(state.review_tools);
  if (choices.length) {
    const picker = el("select");
    picker.id = "check";
    const prompt = el("label", "Need more evidence?");
    prompt.htmlFor = picker.id;
    choices.sort((a,b) => Number(a in state.evidence) - Number(b in state.evidence));
    for (const tool of choices) {
      const option = el("option", (tool in state.evidence ? "Refresh " : "") + toolLabels[tool]);
      option.value = tool;
      picker.append(option);
    }
    card.append(prompt, box("check-row", picker,
      button("Request check", "request_check", state, () => ({...reasonData(), tool: picker.value}))),
      el("p", "The agent will run this read-only check and pause again for your decision.", "hint"));
  } else {
    card.append(el("p", "You’ve used all three extra checks.", "hint"));
  }
  return card;
}
function reading(name, label, value, unit = "", severe = false) {
  const missing = value == null;
  const number = el("strong", missing ? "—" : String(value));
  if (unit && !missing) number.append(el("small", unit));
  const tone = missing ? "missing" : severe ? "critical" : name;
  const card = box("metric " + tone, box("metric-label", icon(name), label), number);
  if (missing) card.title = "No reading available";
  return card;
}
function pretty(text) {
  const words = text.replaceAll("_", " ").replace(/\bcpu\b/gi, "CPU");
  return words.charAt(0).toUpperCase() + words.slice(1);
}
function incidentSummary(state) {
  if (state.status === "diagnosed") {
    const next = state.action === "rollback_deployment" ? "Roll back the deployment" : "Restart the service";
    return box("callout summary diagnosed", icon("bolt"), el("strong", "Suggested action"), el("span", next));
  }
  if (state.status === "resolved") {
    const change = state.action === "rollback_deployment" ? "the rollback" : "the restart";
    return box("callout summary resolved", icon("check"), el("span", "Recovery verified after " + change + "."));
  }
  return box("callout summary " + state.status, icon(state.status === "manual" ? "user" : "alert"), el("span", state.summary));
}
function stepDetail(step) {
  if (step.kind === "tool" && toolLabels[step.title]) {
    return step.detail.replace(/^status: (up|down)/, (_, status) => pretty(status))
      .replace(/^percent: (\d+(?:\.\d+)?)$/, "$1%")
      .replace(/^message: /, "").replace("p95_ms: None", "p95 unavailable")
      .replace(/p95_ms: (\d+)/, "p95 $1 ms").replace(/error_pct: ([\d.]+)/g, "errors $1%")
      .replaceAll("_", " ");
  }
  return toolLabels[step.detail] || step.detail.replaceAll("rollback_deployment","roll back deployment")
    .replaceAll("restart_service","restart service");
}
function timelineStep(step) {
  const symbols = {plan:"spark", tool:"terminal", warn:"alert", diagnosis:"search", ok:"check", review:"user"};
  const [first, second] = step.title.split(" · ");
  const title = el("strong", planningLabels[second] || toolLabels[first] || pretty(second || first));
  const line = box("step-label", title);
  if (second) line.append(el("span", first, "source"));
  const time = el("time", new Date(step.at).toLocaleTimeString());
  time.dateTime = step.at;
  return box("step " + step.kind, box("marker", icon(symbols[step.kind] || "pulse")),
    box("step-body", box("row", line, time), el("p", stepDetail(step))));
}
function draw(state) {
  const date = new Date(state.created);
  const stamp = el("time", date.toLocaleString(undefined, {
    month: "short", day: "numeric", hour: "numeric", minute: "2-digit"
  }));
  stamp.dateTime = state.created;
  stamp.title = date.toLocaleString();
  const badge = el("span", labels[state.status], "badge " + state.status);
  badge.setAttribute("role", "status");
  const head = box("box report",
    box("row", box("identity", el("span", "INC-" + state.id.slice(0, 8).toUpperCase(), "id"), stamp), badge),
    el("h2", state.alert), el("p", state.diagnosis || (state.active ? "Gathering evidence for checkout-api" : "Cause unconfirmed")));
  const last = state.checks?.at(-1);
  const signals = last || state.evidence;
  const health = signals.get_service_health;
  if (health) {
    const cpu = signals.get_cpu_usage?.percent;
    head.append(box("metrics",
      reading("server", "Service", pretty(health.status), "", health.status === "down"),
      reading("alert", "Error rate", health.error_pct, "%", health.error_pct >= 5),
      reading("time", "p95 latency", health.p95_ms, "ms", health.p95_ms >= 500),
      reading("chip", "CPU", cpu, "%", cpu >= 85)));
  }
  if (state.summary) head.append(incidentSummary(state));
  if (state.review_id) head.append(reviewCard(state));
  if (state.status === "paused") {
    head.append(box("callout", el("p", "Execution stopped. Continue from the latest checkpoint."),
      box("actions", button("Resume investigation", "resume", state))));
  }
  if (state.reviews?.length) {
    const log = box("reviews", el("h3", "Operator decisions"));
    for (const item of state.reviews) {
      const title = decisionLabels[item.command] + (item.tool ? " · " + toolLabels[item.tool] : "");
      log.append(box("row", el("strong", title), el("time", new Date(item.at).toLocaleString())));
      if (item.note) log.append(el("p", item.note));
    }
    head.append(log);
  }
  const details = el("details");
  const summary = el("summary", "Evidence and verification data");
  summary.prepend(icon("file"));
  summary.append(icon("down"));
  details.open = byId("investigation").querySelector(".report")?.dataset.key === state.id &&
    Boolean(byId("investigation").querySelector("details[open]"));
  head.dataset.key = state.id;
  details.append(summary, el("pre", JSON.stringify({
    observed: state.evidence, unavailable: state.unavailable, decision: state.decision,
    receipt: state.receipt, verification: state.checks
  }, null, 2)));
  head.append(details);
  const feed = box("timeline");
  for (const step of state.events) feed.append(timelineStep(step));
  const title = el("h2", "Investigation timeline");
  title.prepend(icon("branch"));
  const log = box("box log", box("row", title,
    el("span", state.steps + (state.steps === 1 ? " decision" : " decisions"), "count")), feed);
  byId("investigation").replaceChildren(head, log);
}
function caseList(items, pending = false) {
  const list = byId(pending ? "queue" : "history");
  list.replaceChildren();
  if (!items.length) list.append(box("quiet", icon(pending ? "check" : "history"),
    el("p", pending ? "No changes waiting for review." : "No incidents yet.")));
  for (const item of items) {
    const btn = el("button", undefined, item.id === selected ? "selected" : "");
    if (item.id === selected) btn.setAttribute("aria-current", "true");
    const detail = pending ? (item.action === "rollback_deployment" ? "Rollback" : "Restart") : labels[item.status];
    btn.append(box("case-dot " + (pending ? "awaiting_approval" : item.status)),
      box("case-info", el("span", item.alert), el("small", detail + " · " + item.id.slice(0, 8))), icon("down"));
    btn.onclick = () => select(item.id, true);
    list.append(btn);
  }
}
let queueVersion = 0;
async function refreshQueue() {
  const version = ++queueVersion;
  const pending = await api("reviews");
  if (queueVersion === version) {
    byId("count").textContent = pending.length;
    byId("count").classList.toggle("awaiting_approval", pending.length > 0);
    caseList(pending, true);
  }
  return pending;
}
async function select(id, showResult = false) {
  selected = id;
  const version = ++generation;
  clearTimeout(timer);
  byId("error").hidden = true;
  try {
    const state = await api("incidents/" + id);
    if (version !== generation) return;
    draw(state);
    if (state.active) timer = setTimeout(() => select(id, showResult), 450);
    else {
      if (showResult) {
        const report = byId("investigation").querySelector(".report");
        const target = report.querySelector(".review") || report;
        const fits = target.offsetHeight < window.innerHeight - 32;
        target.scrollIntoView({block: fits ? "nearest" : "start"});
      }
      const [items] = await Promise.all([api("incidents"), refreshQueue()]);
      if (version === generation) caseList(items);
    }
  } catch (error) { showError(error); }
}
byId("simulation").onsubmit = async event => {
  event.preventDefault();
  byId("run").disabled = true;
  try {
    const data = Object.fromEntries(new FormData(event.target));
    const result = await api("incidents", data);
    await select(result.id, true);
  } catch (error) { showError(error); }
  finally { byId("run").disabled = false; }
};
async function init() {
  const [settings, items, queue] = await Promise.all([api("settings"), api("incidents"), refreshQueue()]);
  const modelName = settings.planner === "mistralai/mistral-small-3.2-24b-instruct"
    ? "Mistral Small 3.2" : settings.planner;
  const model = box("provider", icon("spark"), modelName);
  model.title = settings.planner;
  byId("providers").replaceChildren(model,
    box("provider", icon("database"), settings.pinecone ? "Pinecone" : "SQLite memory"),
    box("provider", icon("trace"), settings.langfuse ? "Langfuse" : "Local trace"));
  if (settings.warnings.length) {
    byId("warnings").hidden = false;
    byId("warnings").textContent = settings.warnings.join(" ");
  }
  caseList(items);
  const first = queue[0] || items[0];
  if (first && !selected) select(first.id);
  setInterval(() => {
    if (!document.hidden) refreshQueue().catch(showError);
  }, 10000);
}
decorate();
init().catch(showError);
