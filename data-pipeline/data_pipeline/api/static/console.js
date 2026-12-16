"use strict";
// Analyst console. Every value from the API is written with textContent or SVG attributes, never as HTML.
const $ = (id) => document.getElementById(id);
const SVG_NS = "http://www.w3.org/2000/svg";
const MAX_GRAPH_TXNS = 60;

function session() { return $("session").value.trim(); }

async function api(method, path, body, headers = {}) {
  const init = { method, headers: { "X-Session-Id": session(), ...headers } };
  if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  const response = await fetch(path, init);
  let data = null;
  try { data = await response.json(); } catch (_) { data = null; }
  return { ok: response.ok, status: response.status, data };
}

function cell(row, text, cls) {
  const td = document.createElement("td");
  td.textContent = text === null || text === undefined ? "" : String(text);
  if (cls) td.className = cls;
  row.appendChild(td);
  return td;
}

function button(label, onClick, cls) {
  const b = document.createElement("button");
  b.type = "button";
  b.textContent = label;
  if (cls) b.className = cls;
  b.addEventListener("click", onClick);
  return b;
}

function clearBody(table) {
  const body = table.querySelector("tbody");
  body.replaceChildren();
  return body;
}

function describeError(result) {
  return result.data && result.data.error ? result.data.error : `request failed (${result.status})`;
}

async function whoami() {
  if (!session()) { $("who").textContent = "not signed in"; return false; }
  const result = await api("GET", "/v1/me");
  if (!result.ok) { $("who").textContent = describeError(result); return false; }
  $("who").textContent = `${result.data.principal_id} (${result.data.role})`;
  return true;
}

async function loadCases() {
  const body = clearBody($("cases"));
  const select = $("chat-case");
  const current = select.value;
  const result = await api("GET", "/v1/cases");
  if (!result.ok) { body.append(placeholderRow(describeError(result), 3)); return; }
  select.replaceChildren(new Option("(no case: memory is not kept)", ""));
  for (const item of result.data) {
    select.append(new Option(item.case_id, item.case_id));
    const row = document.createElement("tr");
    row.className = "clickable";
    cell(row, item.case_id);
    cell(row, item.member_count);
    cell(row, item.shared_entities.join(", "));
    row.addEventListener("click", () => selectCase(item.case_id, row));
    body.appendChild(row);
  }
  if (current) select.value = current;
}

function placeholderRow(text, span) {
  const row = document.createElement("tr");
  const td = cell(row, text);
  td.colSpan = span;
  td.className = "muted";
  return row;
}

async function selectCase(caseId, row) {
  document.querySelectorAll("#cases tbody tr").forEach((r) => r.classList.remove("selected"));
  if (row) row.classList.add("selected");
  $("chat-case").value = caseId;
  const result = await api("GET", `/v1/cases/${encodeURIComponent(caseId)}`);
  if (!result.ok) { $("graph-caption").textContent = describeError(result); return; }
  drawGraph(result.data);
}

function drawGraph(graph) {
  const svg = $("graph");
  svg.replaceChildren();
  const txns = graph.nodes.filter((n) => n.kind === "transaction");
  const entities = graph.nodes.filter((n) => n.kind === "entity");
  const shown = txns.slice(0, MAX_GRAPH_TXNS);
  $("graph-caption").textContent =
    `${graph.case_id}: ${txns.length} transaction(s), ${entities.length} shared entit${entities.length === 1 ? "y" : "ies"}` +
    (txns.length > shown.length ? `; showing the first ${shown.length}.` : ".");
  const cx = 320, cy = 210, inner = 95, outer = 180;
  const pos = new Map();
  entities.forEach((e, i) => {
    const a = (2 * Math.PI * i) / Math.max(entities.length, 1) - Math.PI / 2;
    pos.set(e.id, { x: cx + inner * Math.cos(a), y: cy + inner * Math.sin(a) });
  });
  shown.forEach((t, i) => {
    const a = (2 * Math.PI * i) / Math.max(shown.length, 1) - Math.PI / 2;
    pos.set(t.id, { x: cx + outer * Math.cos(a), y: cy + outer * Math.sin(a) });
  });
  for (const edge of graph.edges) {
    const s = pos.get(edge.source), t = pos.get(edge.target);
    if (!s || !t) continue;
    svg.appendChild(svgEl("line", { x1: s.x, y1: s.y, x2: t.x, y2: t.y }));
  }
  for (const e of entities) {
    const p = pos.get(e.id);
    svg.appendChild(svgEl("circle", { cx: p.x, cy: p.y, r: 14, class: "ent" }));
    svg.appendChild(labelAt(p.x, p.y - 20, e.id));
  }
  for (const t of shown) {
    const p = pos.get(t.id);
    svg.appendChild(svgEl("circle", { cx: p.x, cy: p.y, r: 9, class: "txn" }));
    svg.appendChild(labelAt(p.x, p.y + 22, t.id));
  }
}

function svgEl(tag, attrs) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  return el;
}

function labelAt(x, y, text) {
  const el = svgEl("text", { x, y, "text-anchor": "middle" });
  el.textContent = text;
  return el;
}

async function loadQueue() {
  const body = clearBody($("queue"));
  const result = await api("GET", "/v1/queue?window_hours=48");
  if (!result.ok) { body.append(placeholderRow(describeError(result), 4)); return; }
  for (const item of result.data) {
    const row = document.createElement("tr");
    row.className = "clickable";
    cell(row, item.dispute_id);
    cell(row, item.reason_code);
    cell(row, item.overdue ? "overdue" : item.hours_until_due.toFixed(1));
    cell(row, item.demo_priority ? "due in 48 h" : "", "flag");
    row.addEventListener("click", () => selectDispute(item.dispute_id, row));
    body.appendChild(row);
  }
}

let currentDispute = null;

function selectDispute(disputeId, row) {
  document.querySelectorAll("#queue tbody tr").forEach((r) => r.classList.remove("selected"));
  if (row) row.classList.add("selected");
  currentDispute = disputeId;
  $("bench-caption").textContent = `Dispute ${disputeId}`;
  $("bench-evidence").disabled = false;
  $("bench-draft").disabled = false;
  $("bench-output").textContent = "";
}

async function benchCall(tool) {
  if (!currentDispute) return;
  $("bench-output").textContent = "Working...";
  const result = await api("POST", `/v1/tools/${tool}`, { dispute_id: currentDispute });
  $("bench-output").textContent = result.ok
    ? JSON.stringify(result.data.result ?? result.data, null, 2)
    : describeError(result);
}

async function loadApprovals() {
  const body = clearBody($("approvals"));
  const status = $("approval-status").value;
  const result = await api("GET", `/v1/actions?status=${encodeURIComponent(status)}`);
  if (!result.ok) { body.append(placeholderRow(describeError(result), 7)); return; }
  if (result.data.length === 0) { body.append(placeholderRow(`No ${status} actions.`, 7)); return; }
  for (const action of result.data) {
    const row = document.createElement("tr");
    cell(row, action.action_id.slice(0, 8));
    cell(row, action.action_type);
    cell(row, action.target);
    cell(row, action.requested_by);
    cell(row, `${action.approvals.length} of ${action.required_approvals}`);
    cell(row, action.status);
    const actions = cell(row, "");
    if (action.status === "proposed") {
      actions.append(button("Approve", () => decide(action.action_id, "approve")));
      actions.append(" ", button("Reject", () => decide(action.action_id, "reject"), "secondary"));
    } else if (action.status === "approved") {
      actions.append(button("Execute", () => decide(action.action_id, "execute")));
    } else if (action.status === "executed") {
      actions.append(button("Reverse", () => decide(action.action_id, "reverse"), "secondary"));
    }
    body.appendChild(row);
  }
}

async function decide(actionId, decision) {
  const payload = {};
  if (decision === "reject" || decision === "reverse") {
    const reason = window.prompt("Reason (5 to 300 characters):", "");
    if (reason === null) return;
    payload.reason = reason;
  }
  const result = await api("POST", `/v1/actions/${actionId}/${decision}`, decision === "approve" || decision === "execute" ? undefined : payload);
  $("approval-message").textContent = result.ok
    ? `${decision} recorded: ${result.data.status}.`
    : `${decision} refused: ${describeError(result)}`;
  await loadApprovals();
}

function logLine(text, kind) {
  const li = document.createElement("li");
  li.className = kind;
  li.textContent = text;
  $("chat-log").prepend(li);
}

async function sendChat(event) {
  event.preventDefault();
  const message = $("chat-input").value.trim();
  if (!message) return;
  const caseId = $("chat-case").value;
  logLine(message, "user");
  $("chat-input").value = "";
  const payload = { message };
  if (caseId) payload.case_id = caseId;
  // A fresh key per send: a retried send with the same key returns the same proposal, not a second one.
  const headers = { "Idempotency-Key": `chat-${crypto.randomUUID()}` };
  const result = await api("POST", "/v1/chat", payload, headers);
  if (!result.ok) { logLine(`Refused: ${describeError(result)}`, "denied"); return; }
  logLine(result.data.reply, result.data.outcome === "denied" ? "denied" : "copilot");
}

function wire() {
  $("session").addEventListener("change", async () => {
    sessionStorage.setItem("copilotSession", session());
    await refreshAll();
  });
  $("chat-form").addEventListener("submit", sendChat);
  $("approval-refresh").addEventListener("click", loadApprovals);
  $("approval-status").addEventListener("change", loadApprovals);
  $("bench-evidence").addEventListener("click", () => benchCall("dispute_evidence"));
  $("bench-draft").addEventListener("click", () => benchCall("draft_dispute"));
  const saved = sessionStorage.getItem("copilotSession");
  if (saved) $("session").value = saved;
}

async function refreshAll() {
  if (!(await whoami())) return;
  await Promise.all([loadCases(), loadQueue(), loadApprovals()]);
}

wire();
refreshAll();
