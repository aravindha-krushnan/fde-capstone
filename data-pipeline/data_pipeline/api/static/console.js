"use strict";

// Analyst console. API values are rendered with textContent or SVG attributes, never as HTML.
const $ = (id) => document.getElementById(id);
const SVG_NS = "http://www.w3.org/2000/svg";
const MAX_GRAPH_TXNS = 60;
const NOTICE_TEXT = "Prototype console. Data is masked and synthetic. Actions are simulated and require a second approver.";
const STAFF_ROLES = ["analyst", "investigator", "approver", "senior_approver"];
let currentDispute = null;
let currentPrincipal = null;
let latestDraft = null;
let proposalKey = null;
let pendingDecision = null;
const decisionKeys = new Map();

function session() { return $("session").value.trim(); }

async function api(method, path, body, headers = {}) {
  const init = { method, headers: { "X-Session-Id": session(), ...headers } };
  if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  try {
    const response = await fetch(path, init);
    let data = null;
    try { data = await response.json(); } catch (_) { data = null; }
    return { ok: response.ok, status: response.status, data };
  } catch (_) {
    return { ok: false, status: 0, data: { error: "could not reach the local copilot API" } };
  }
}

function describeError(result) {
  if (result.data && result.data.error) return result.data.error;
  return result.status ? `Request failed (${result.status}).` : "Could not reach the local copilot API.";
}

function setNotice(message, kind = "") {
  const notice = $("notice");
  notice.className = `notice${kind ? ` ${kind}` : ""}`;
  const content = document.createElement("span");
  content.className = "notice-mark";
  content.setAttribute("aria-hidden", "true");
  content.textContent = kind === "error" ? "!" : kind === "success" ? "✓" : "i";
  const text = document.createElement("span");
  text.textContent = message;
  notice.replaceChildren(content, text);
}

function setSessionState(message, kind = "") {
  const who = $("who");
  who.textContent = message;
  who.className = `session-state${kind ? ` ${kind}` : ""}`;
}

function cell(row, text, cls) {
  const td = document.createElement("td");
  td.textContent = text === null || text === undefined ? "" : String(text);
  if (cls) td.className = cls;
  row.appendChild(td);
  return td;
}

function rowHeading(row, text) {
  const th = document.createElement("th");
  th.scope = "row";
  th.className = "id-cell row-heading";
  th.textContent = text === null || text === undefined ? "" : String(text);
  row.appendChild(th);
  return th;
}

function placeholderRow(text, span) {
  const row = document.createElement("tr");
  const td = cell(row, text, "table-message");
  td.colSpan = span;
  return row;
}

function clearBody(table) {
  const body = table.querySelector("tbody");
  body.replaceChildren();
  return body;
}

function idempotencyKey() {
  return crypto.randomUUID();
}

async function whoami() {
  if (!session()) {
    setSessionState("Not connected");
    return false;
  }
  const result = await api("GET", "/v1/me");
  if (!result.ok) {
    setSessionState(result.status === 401 ? "Session refused" : "Connection failed", "error");
    setNotice(describeError(result), "error");
    return false;
  }
  if (currentPrincipal && (currentPrincipal.principal_id !== result.data.principal_id || currentPrincipal.role !== result.data.role)) {
    setDisconnectedState();
  }
  const identity = `${result.data.principal_id} (${result.data.role})`;
  currentPrincipal = result.data;
  setSessionState(identity, "connected");
  $("connect-button").textContent = "Reconnect";
  $("chat-input").disabled = false;
  $("chat-case").disabled = false;
  $("chat-form").querySelector("button[type=submit]").disabled = false;
  $("lookup-kind").disabled = false;
  $("lookup-id").disabled = false;
  $("lookup-form").querySelector("button[type=submit]").disabled = false;
  $("approval-status").disabled = false;
  $("sidebar-user").textContent = result.data.principal_id;
  $("sidebar-role").textContent = result.data.role.replaceAll("_", " ");
  const isStaff = STAFF_ROLES.includes(result.data.role);
  applyRoleAccess(isStaff);
  $("proposal-open").hidden = !["analyst", "approver", "senior_approver"].includes(result.data.role);
  setNotice(isStaff
    ? NOTICE_TEXT
    : `Connected as ${result.data.role.replaceAll("_", " ")}. Analyst queues and case tools are staff-only; lookups remain subject to your session scope.`);
  return true;
}

function applyRoleAccess(isStaff) {
  document.querySelectorAll(".staff-only").forEach((element) => { element.hidden = !isStaff; });
  const deviceOption = $("lookup-kind").querySelector('option[value="device_history"]');
  deviceOption.hidden = !isStaff;
  if (!isStaff && $("lookup-kind").value === "device_history") {
    $("lookup-kind").value = "lookup_transaction";
    updateLookupLabel();
  }
}

function setDisconnectedState() {
  currentPrincipal = null;
  latestDraft = null;
  proposalKey = null;
  $("sidebar-user").textContent = "Analyst session";
  $("sidebar-role").textContent = "Not connected";
  $("proposal-open").hidden = true;
  applyRoleAccess(false);
  $("connect-button").textContent = "Connect";
  $("chat-input").disabled = true;
  $("chat-case").disabled = true;
  $("chat-form").querySelector("button[type=submit]").disabled = true;
  $("lookup-kind").disabled = true;
  $("lookup-id").disabled = true;
  $("lookup-form").querySelector("button[type=submit]").disabled = true;
  $("approval-status").disabled = true;
  if ($("proposal-dialog").open) $("proposal-dialog").close();
  if ($("action-detail-dialog").open) $("action-detail-dialog").close();
  if ($("decision-dialog").open) $("decision-dialog").close();
  $("metric-open").textContent = "—";
  $("metric-risk").textContent = "—";
  $("metric-cases").textContent = "—";
  $("metric-actions").textContent = "—";
  $("nav-risk-count").textContent = "—";
  $("case-count").textContent = "— cases";
  $("queue-summary").textContent = "Waiting for session";
  clearBody($("queue")).append(placeholderRow("Connect a session to load the dispute queue.", 5));
  clearBody($("cases-table")).append(placeholderRow("Connect a session to load cases.", 3));
  clearBody($("approvals")).append(placeholderRow("Connect a session to load approvals.", 6));
  $("chat-case").replaceChildren(new Option("No case selected", ""));
  $("graph").replaceChildren();
  $("graph-caption").textContent = "Choose a case to map its shared entities.";
  $("case-memory").replaceChildren();
  const emptyMemory = document.createElement("li");
  emptyMemory.className = "memory-empty";
  emptyMemory.textContent = "Select a case to view its activity history.";
  $("case-memory").appendChild(emptyMemory);
  $("case-memory-count").textContent = "No case selected";
  $("bench-caption").textContent = "Select a dispute to review its evidence.";
  $("bench-output").textContent = "Evidence results appear here. Draft generation is disabled on this API route.";
  $("bench-output").classList.remove("has-content");
  $("bench-evidence").disabled = true;
  $("bench-draft").disabled = true;
  $("bench-propose").hidden = true;
  $("bench-propose").disabled = true;
  $("chat-input").value = "";
  $("chat-log").replaceChildren();
  const emptyChat = document.createElement("li");
  emptyChat.className = "chat-empty";
  emptyChat.textContent = "Your conversation will appear here.";
  $("chat-log").appendChild(emptyChat);
  $("approval-message").textContent = "";
  $("lookup-id").value = "";
  $("lookup-output").textContent = "Results are authorized for your current session and merchant scope.";
  $("lookup-output").classList.remove("has-content");
  currentDispute = null;
}

function activateRow(row, callback) {
  row.classList.add("clickable");
  row.tabIndex = 0;
  row.addEventListener("click", callback);
  row.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      callback();
    }
  });
}

async function loadCases() {
  const body = clearBody($("cases-table"));
  const select = $("chat-case");
  const current = select.value;
  const result = await api("GET", "/v1/cases");
  if (!result.ok) {
    body.append(placeholderRow(describeError(result), 3));
    $("case-count").textContent = "Unavailable";
    return;
  }
  const cases = Array.isArray(result.data) ? result.data : [];
  select.replaceChildren(new Option("No case selected", ""));
  $("case-count").textContent = `${cases.length} ${cases.length === 1 ? "case" : "cases"}`;
  $("metric-cases").textContent = String(cases.length);
  if (!cases.length) body.append(placeholderRow("No correlated cases found.", 3));
  for (const item of cases) {
    select.append(new Option(item.case_id, item.case_id));
    const row = document.createElement("tr");
    rowHeading(row, item.case_id);
    cell(row, item.member_count);
    const entities = Array.isArray(item.shared_entities) ? item.shared_entities : [];
    const links = cell(row, entities.join(", ") || "—", "case-links");
    if (entities.length) links.title = entities.join(", ");
    activateRow(row, () => selectCase(item.case_id, row));
    body.appendChild(row);
  }
  if (current && cases.some((item) => item.case_id === current)) select.value = current;
  else if (cases.length) await selectCase(cases[0].case_id, body.querySelector("tr.clickable"));
}

async function selectCase(caseId, row) {
  document.querySelectorAll("#cases-table tbody tr").forEach((item) => item.classList.remove("selected"));
  if (row) row.classList.add("selected");
  $("chat-case").value = caseId;
  const result = await api("GET", `/v1/cases/${encodeURIComponent(caseId)}`);
  if (!result.ok) {
    $("graph-caption").textContent = describeError(result);
    $("graph").replaceChildren();
    return;
  }
  drawGraph(result.data);
  await loadCaseMemory(caseId);
}

async function loadCaseMemory(caseId) {
  const list = $("case-memory");
  list.replaceChildren();
  if (!caseId) {
    const empty = document.createElement("li");
    empty.className = "memory-empty";
    empty.textContent = "Select a case to view its activity history.";
    list.appendChild(empty);
    $("case-memory-count").textContent = "No case selected";
    return;
  }
  const result = await api("GET", `/v1/memory?case_id=${encodeURIComponent(caseId)}`);
  if (!result.ok) {
    const error = document.createElement("li");
    error.className = "memory-empty";
    error.textContent = describeError(result);
    list.appendChild(error);
    $("case-memory-count").textContent = "Unavailable";
    return;
  }
  const turns = Array.isArray(result.data.turns) ? result.data.turns : [];
  $("case-memory-count").textContent = `${turns.length} ${turns.length === 1 ? "entry" : "entries"}`;
  if (!turns.length) {
    const empty = document.createElement("li");
    empty.className = "memory-empty";
    empty.textContent = "No saved activity for this case.";
    list.appendChild(empty);
    return;
  }
  for (const turn of turns) {
    const item = document.createElement("li");
    item.textContent = [turn.intent, turn.tool, turn.target, turn.outcome].filter(Boolean).join(" · ");
    const time = document.createElement("time");
    time.textContent = turn.created_at;
    item.append(" — ", time);
    list.appendChild(item);
  }
}

function drawGraph(graph) {
  const svg = $("graph");
  svg.replaceChildren();
  const txns = graph.nodes.filter((node) => node.kind === "transaction");
  const entities = graph.nodes.filter((node) => node.kind === "entity");
  const shown = txns.slice(0, MAX_GRAPH_TXNS);
  $("graph-caption").textContent = `${graph.case_id}: ${txns.length} transactions, ${entities.length} shared entities` +
    (txns.length > shown.length ? ` · showing ${shown.length}` : "");
  const cx = 320, cy = 166, inner = entities.length > 8 ? 86 : 70, outer = shown.length > 16 ? 143 : 126;
  const positions = new Map();
  entities.forEach((entity, index) => {
    const angle = (2 * Math.PI * index) / Math.max(entities.length, 1) - Math.PI / 2;
    positions.set(entity.id, { x: cx + inner * Math.cos(angle), y: cy + inner * Math.sin(angle) });
  });
  shown.forEach((txn, index) => {
    const angle = (2 * Math.PI * index) / Math.max(shown.length, 1) - Math.PI / 2;
    positions.set(txn.id, { x: cx + outer * Math.cos(angle), y: cy + outer * Math.sin(angle) });
  });
  for (const edge of graph.edges) {
    const source = positions.get(edge.source), target = positions.get(edge.target);
    if (source && target) svg.appendChild(svgElement("line", { x1: source.x, y1: source.y, x2: target.x, y2: target.y }));
  }
  for (const entity of entities) {
    const point = positions.get(entity.id);
    svg.appendChild(svgElement("circle", { cx: point.x, cy: point.y, r: 7, class: "ent" }));
    appendLabel(svg, point.x, point.y - 12, entity.entity_type || "shared entity");
  }
  for (const txn of shown) {
    const point = positions.get(txn.id);
    svg.appendChild(svgElement("circle", { cx: point.x, cy: point.y, r: 4.5, class: "txn" }));
    appendLabel(svg, point.x, point.y + 15, txn.id);
  }
}

function svgElement(tag, attrs) {
  const element = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) element.setAttribute(key, value);
  return element;
}

function appendLabel(svg, x, y, text) {
  const label = svgElement("text", { x, y, "text-anchor": "middle" });
  label.textContent = text;
  svg.appendChild(label);
}

function remainingTime(hours) {
  if (hours < 0) return `${Math.abs(hours).toFixed(1)}h overdue`;
  if (hours < 1) return `${Math.max(1, Math.round(hours * 60))}m left`;
  if (hours < 48) return `${hours.toFixed(1)}h left`;
  return `${(hours / 24).toFixed(1)}d left`;
}

async function loadQueue() {
  const body = clearBody($("queue"));
  const result = await api("GET", "/v1/queue?window_hours=48");
  if (!result.ok) {
    body.append(placeholderRow(describeError(result), 5));
    $("queue-summary").textContent = "Queue unavailable";
    return;
  }
  const queue = Array.isArray(result.data) ? result.data : [];
  const atRisk = queue.filter((item) => item.demo_priority).length;
  $("metric-open").textContent = String(queue.length);
  $("metric-risk").textContent = String(atRisk);
  $("nav-risk-count").textContent = String(atRisk);
  $("queue-summary").textContent = `${queue.length} open · ${atRisk} due soon`;
  if (!queue.length) body.append(placeholderRow("No open disputes in the queue.", 5));
  for (const item of queue) {
    const row = document.createElement("tr");
    rowHeading(row, item.dispute_id);
    cell(row, item.reason_code, "reason-code");
    cell(row, item.evidence_count === 1 ? "1 item" : `${item.evidence_count} items`);
    const time = cell(row, remainingTime(item.hours_until_due), `time-cell${item.overdue ? " overdue" : ""}`);
    if (item.due_at) time.title = `Due ${item.due_at}`;
    const priority = item.overdue ? "Overdue" : item.demo_priority ? "Due soon" : "On track";
    cell(row, priority, `priority-pill ${item.overdue ? "urgent" : item.demo_priority ? "soon" : "normal"}`);
    activateRow(row, () => selectDispute(item.dispute_id, row));
    body.appendChild(row);
  }
}

function selectDispute(disputeId, row) {
  document.querySelectorAll("#queue tbody tr").forEach((item) => item.classList.remove("selected"));
  if (row) row.classList.add("selected");
  currentDispute = disputeId;
  latestDraft = null;
  $("bench-propose").hidden = true;
  $("bench-propose").disabled = true;
  $("bench-caption").textContent = `Selected dispute · ${disputeId}`;
  $("bench-evidence").disabled = false;
  $("bench-draft").disabled = false;
  $("bench-output").textContent = "Choose Assemble evidence or Draft response to continue.";
  $("bench-output").classList.remove("has-content");
}

async function benchCall(tool) {
  if (!currentDispute) return;
  const evidenceButton = $("bench-evidence"), draftButton = $("bench-draft");
  evidenceButton.disabled = true;
  draftButton.disabled = true;
  $("bench-output").textContent = tool === "draft_dispute" ? "Preparing a cited draft…" : "Assembling authorized evidence…";
  const headers = tool === "draft_dispute" ? { "Idempotency-Key": idempotencyKey() } : {};
  const result = await api("POST", `/v1/tools/${tool}`, { dispute_id: currentDispute }, headers);
  const payload = result.data && (result.data.result ?? result.data);
  if (!result.ok) {
    $("bench-output").textContent = `Unable to complete request: ${describeError(result)}`;
  } else if (tool === "draft_dispute") {
    $("bench-output").textContent = formatDraft(payload);
    latestDraft = payload && payload.status === "drafted" ? payload : null;
    const mayPropose = currentPrincipal && ["analyst", "approver", "senior_approver"].includes(currentPrincipal.role);
    $("bench-propose").hidden = !latestDraft || !mayPropose;
    $("bench-propose").disabled = !latestDraft || !mayPropose;
  } else {
    $("bench-output").textContent = JSON.stringify(payload, null, 2);
  }
  $("bench-output").classList.add("has-content");
  evidenceButton.disabled = false;
  draftButton.disabled = false;
}

function formatDraft(draft) {
  if (!draft || typeof draft !== "object") return "The API returned an unreadable draft result.";
  if (draft.status === "llm_disabled") {
    return `Draft not created\n\nThe API has drafting disabled for this route. No letter was generated.\n${draft.notes || ""}`.trim();
  }
  if (draft.status === "llm_unavailable") {
    return `Draft not created\n\nThe configured drafting model is unavailable.\n${draft.notes || ""}`.trim();
  }
  if (draft.status === "insufficient") {
    return `Insufficient evidence\n\nMissing: ${(draft.missing || []).join(", ") || "required evidence"}\n${draft.notes || ""}`.trim();
  }
  if (draft.status === "drafted") {
    const citations = (draft.claims || []).map((claim) => `${claim.citation}: “${claim.quote}”`).join("\n\n");
    return `Cited draft · ${draft.dispute_id}\nDraft ID: ${draft.draft_id}\n\n${draft.letter || ""}\n\nEvidence\n${citations}`;
  }
  return `${draft.status || "Draft check complete"}\n\n${draft.notes || JSON.stringify(draft, null, 2)}`;
}

async function loadApprovals() {
  const body = clearBody($("approvals"));
  const selectedStatus = $("approval-status").value;
  const result = await api("GET", "/v1/actions");
  if (!result.ok) {
    body.append(placeholderRow(describeError(result), 6));
    $("metric-actions").textContent = "—";
    return;
  }
  const actions = Array.isArray(result.data) ? result.data : [];
  const proposedCount = actions.filter((action) => action.status === "proposed").length;
  $("metric-actions").textContent = String(proposedCount);
  const visible = actions.filter((action) => action.status === selectedStatus);
  if (!visible.length) body.append(placeholderRow(`No ${selectedStatus} actions.`, 6));
  for (const action of visible) {
    const row = document.createElement("tr");
    row.className = "action-row";
    row.tabIndex = 0;
    row.setAttribute("aria-label", `Open action details for ${action.action_type} ${action.target}`);
    row.addEventListener("click", () => showActionDetail(action));
    row.addEventListener("keydown", (event) => {
      if (event.target === row && event.key === "Enter") showActionDetail(action);
    });
    cell(row, action.action_id.slice(0, 8), "id-cell");
    const description = cell(row, `${action.action_type} · ${action.target}`);
    description.title = `${action.action_type} · ${action.target}`;
    cell(row, action.requested_by);
    cell(row, `${action.approvals.length} / ${action.required_approvals}`);
    cell(row, action.status, "action-status");
    const controls = cell(row, "", "action-cell");
    if (action.status === "proposed" && canDecideAction(action)) {
      controls.append(makeButton("Approve", () => decide(action, "approve")));
      controls.append(makeButton("Reject", () => decide(action, "reject"), "secondary"));
    } else if (action.status === "approved" && canExecuteAction()) {
      controls.append(makeButton("Execute", () => decide(action, "execute")));
    } else if (["executed", "verified"].includes(action.status) && canDecideAction(action)) {
      controls.append(makeButton("Reverse", () => decide(action, "reverse"), "secondary"));
    }
    body.appendChild(row);
  }
}

function canDecideAction(action) {
  if (!currentPrincipal || action.requested_by === currentPrincipal.principal_id) return false;
  if (currentPrincipal.role === "senior_approver") return true;
  if (currentPrincipal.role !== "approver") return false;
  return action.action_type !== "representment" &&
    !(action.action_type === "refund" && Number(action.amount) >= 5000);
}

function canExecuteAction() {
  return currentPrincipal && ["analyst", "approver", "senior_approver"].includes(currentPrincipal.role);
}

function makeButton(label, onClick, variant = "") {
  const button = document.createElement("button");
  button.type = "button";
  button.className = `mini-button${variant ? ` ${variant}` : ""}`;
  button.textContent = label;
  button.addEventListener("click", (event) => {
    event.stopPropagation();
    onClick();
  });
  return button;
}

function openProposalDialog() {
  if (!currentPrincipal || !["analyst", "approver", "senior_approver"].includes(currentPrincipal.role)) return;
  const form = $("proposal-form");
  form.reset();
  proposalKey = null;
  $("proposal-message").textContent = "";
  $("proposal-message").classList.remove("success");
  $("proposal-case").value = $("chat-case").value || "";
  if (latestDraft && latestDraft.dispute_id === currentDispute) {
    $("proposal-type").value = "representment";
    $("proposal-target").value = latestDraft.dispute_id;
    $("proposal-draft-id").value = latestDraft.draft_id;
  }
  updateProposalFields();
  $("proposal-dialog").showModal();
  $("proposal-type").focus();
}

function updateProposalFields() {
  const type = $("proposal-type").value;
  const target = $("proposal-target");
  const amountFields = $("proposal-amount-fields");
  const amount = $("proposal-amount"), currency = $("proposal-currency");
  const draftField = $("proposal-draft-field"), draftId = $("proposal-draft-id");
  const targetLabel = $("proposal-target-label");

  amountFields.hidden = type !== "refund";
  amount.required = type === "refund";
  currency.required = type === "refund";
  draftField.hidden = type !== "representment";
  draftId.required = type === "representment";
  draftId.pattern = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
  $("proposal-case").pattern = "CASE-[0-9A-F]{16}";

  if (type === "payout_hold") {
    targetLabel.textContent = "Merchant ID";
    target.placeholder = "M-123";
    target.pattern = "M-[0-9]{1,12}";
  } else if (type === "refund") {
    targetLabel.textContent = "Transaction ID";
    target.placeholder = "TXN-…";
    target.pattern = "TXN-[A-Za-z0-9]{1,32}";
  } else {
    targetLabel.textContent = "Dispute ID";
    target.placeholder = "DISP-123";
    target.pattern = "DISP-[0-9]{1,12}";
    if (currentDispute && !target.value) target.value = currentDispute;
    if (latestDraft && latestDraft.dispute_id === target.value) draftId.value = latestDraft.draft_id;
  }
}

async function submitProposal(event) {
  event.preventDefault();
  const form = $("proposal-form");
  if (!form.reportValidity()) return;
  const actionType = $("proposal-type").value;
  proposalKey ||= idempotencyKey();
  const payload = {
    action_type: actionType,
    target: $("proposal-target").value.trim(),
    reason: $("proposal-reason").value.trim(),
    expected_impact: $("proposal-impact").value.trim(),
    rollback_plan: $("proposal-rollback").value.trim(),
    evidence_refs: $("proposal-evidence").value.split(",").map((value) => value.trim().toUpperCase()).filter(Boolean),
    idempotency_key: proposalKey,
  };
  if (payload.evidence_refs.length > 10 || payload.evidence_refs.some((ref) => !/^[A-Z]+-[A-Z0-9-]+(?:#\d{3})?$/.test(ref))) {
    $("proposal-message").textContent = "Enter up to 10 valid evidence references, such as EVID-000001.";
    return;
  }
  if (actionType === "refund") {
    payload.amount = $("proposal-amount").value;
    payload.currency = $("proposal-currency").value.trim().toUpperCase();
  }
  if (actionType === "representment") payload.draft_id = $("proposal-draft-id").value.trim();
  const caseId = $("proposal-case").value.trim();
  if (caseId) payload.case_id = caseId;

  const submit = $("proposal-submit"), message = $("proposal-message");
  submit.disabled = true;
  submit.textContent = "Submitting…";
  message.textContent = "";
  const result = await api("POST", "/v1/actions", payload, { "Idempotency-Key": proposalKey });
  submit.disabled = false;
  submit.textContent = "Submit proposal";
  if (!result.ok) {
    message.textContent = describeError(result);
    return;
  }
  const actionId = result.data.action_id;
  $("proposal-dialog").close();
  form.reset();
  proposalKey = null;
  $("approval-message").classList.remove("error");
  $("approval-message").textContent = `Proposal submitted · ${actionId}. It is waiting for an authorized reviewer.`;
  $("approval-status").value = "proposed";
  await loadApprovals();
}

function updateLookupLabel() {
  const tool = $("lookup-kind").value;
  const label = {
    lookup_transaction: ["Transaction ID", "TXN-…"],
    get_dispute: ["Dispute ID", "DISP-123"],
    merchant_profile: ["Merchant ID", "M-123"],
    device_history: ["Device ID", "device token"],
  }[tool];
  $("lookup-id-label").textContent = label[0];
  $("lookup-id").placeholder = label[1];
}

async function lookupRecord(event) {
  event.preventDefault();
  const tool = $("lookup-kind").value;
  const value = $("lookup-id").value.trim();
  if (!value) return;
  const keyByTool = {
    lookup_transaction: "txn_id",
    get_dispute: "dispute_id",
    merchant_profile: "merchant_id",
    device_history: "device_id",
  };
  const submit = $("lookup-form").querySelector("button[type=submit]");
  submit.disabled = true;
  submit.textContent = "Loading…";
  $("lookup-output").textContent = "Checking authorization and retrieving the record…";
  const result = await api("POST", `/v1/tools/${tool}`, { [keyByTool[tool]]: value });
  $("lookup-output").textContent = result.ok
    ? JSON.stringify(result.data.result ?? result.data, null, 2)
    : `Lookup refused: ${describeError(result)}`;
  $("lookup-output").classList.add("has-content");
  submit.disabled = false;
  submit.textContent = "Look up";
}

function detailItem(grid, label, value, wide = false) {
  const wrapper = document.createElement("div");
  wrapper.className = `detail-item${wide ? " wide" : ""}`;
  const term = document.createElement("dt");
  term.textContent = label;
  const description = document.createElement("dd");
  description.textContent = value === undefined || value === null || value === "" ? "—" :
    typeof value === "object" ? JSON.stringify(value, null, 2) : String(value);
  wrapper.append(term, description);
  grid.appendChild(wrapper);
}

function showActionDetail(action) {
  $("action-detail-title").textContent = `${action.action_type.replaceAll("_", " ")} · ${action.action_id.slice(0, 8)}`;
  $("action-detail-subtitle").textContent = `${action.target} · ${action.status}`;
  const content = $("action-detail-content");
  content.replaceChildren();
  const grid = document.createElement("dl");
  grid.className = "detail-grid";
  detailItem(grid, "Action ID", action.action_id, true);
  detailItem(grid, "Status", action.status);
  detailItem(grid, "Requested by", `${action.requested_by} (${action.requested_role})`);
  detailItem(grid, "Approval count", `${(action.approvals || []).length} of ${action.required_approvals}`);
  detailItem(grid, "Amount", action.amount ? `${action.amount} ${action.currency || ""}` : "Not applicable");
  detailItem(grid, "Related case", action.case_id);
  detailItem(grid, "Evidence references", action.evidence_refs || [], true);
  detailItem(grid, "Reason", action.reason, true);
  detailItem(grid, "Expected impact", action.expected_impact, true);
  detailItem(grid, "Impact summary", action.impact_summary, true);
  detailItem(grid, "Rollback plan", action.rollback_plan, true);
  if (action.draft_id) detailItem(grid, "Draft ID", action.draft_id, true);
  detailItem(grid, "Created", action.created_at);
  detailItem(grid, "Updated", action.updated_at);
  if (action.rejection_reason) detailItem(grid, "Rejection reason", action.rejection_reason, true);
  if (action.reversal_reason) detailItem(grid, "Reversal reason", action.reversal_reason, true);
  content.appendChild(grid);

  const events = Array.isArray(action.events) ? action.events : [];
  const title = document.createElement("h3");
  title.className = "detail-section-title";
  title.textContent = `Audit history · ${events.length} events`;
  content.appendChild(title);
  const list = document.createElement("ol");
  list.className = "event-list";
  for (const event of events) {
    const item = document.createElement("li");
    item.textContent = `${event.event_type.replaceAll("_", " ")} · ${event.outcome} · ${event.actor_id} (${event.actor_role})`;
    if (event.detail && Object.keys(event.detail).length) item.append(` · ${JSON.stringify(event.detail)}`);
    const time = document.createElement("time");
    time.textContent = event.created_at;
    item.appendChild(time);
    list.appendChild(item);
  }
  if (!events.length) {
    const empty = document.createElement("li");
    empty.textContent = "No audit events recorded.";
    list.appendChild(empty);
  }
  content.appendChild(list);
  $("action-detail-dialog").showModal();
}

function decide(action, decision) {
  pendingDecision = { action, decision };
  const label = decision.charAt(0).toUpperCase() + decision.slice(1);
  $("decision-title").textContent = `${label} action`;
  $("decision-subtitle").textContent = `${action.action_type.replaceAll("_", " ")} · ${action.target}`;
  const needsReason = decision === "reject" || decision === "reverse";
  $("decision-reason-field").hidden = !needsReason;
  $("decision-reason").required = needsReason;
  $("decision-reason").value = "";
  $("decision-message").textContent = "";
  $("decision-copy").textContent = {
    approve: "Record your approval. The service checks your role, approval tier, and separation of duties.",
    reject: "Reject this proposal. Enter a concise reason; sensitive values are refused by the service.",
    execute: "Run the approved action in the local simulator. No external payment or network system is called.",
    reverse: "Reverse the simulated action. Enter a concise reason; the change and reason are audited.",
  }[decision];
  $("decision-submit").textContent = decision === "execute" ? "Execute in simulator" : label;
  $("decision-dialog").showModal();
  if (needsReason) $("decision-reason").focus();
  else $("decision-submit").focus();
}

async function submitDecision(event) {
  event.preventDefault();
  if (!pendingDecision) return;
  const { action, decision } = pendingDecision;
  const reason = $("decision-reason").value.trim();
  const payload = decision === "reject" || decision === "reverse" ? { reason } : undefined;
  const bodyFingerprint = JSON.stringify(payload ?? {});
  const cacheId = `${action.action_id}:${decision}`;
  let cached = decisionKeys.get(cacheId);
  if (!cached || cached.body !== bodyFingerprint) {
    cached = { body: bodyFingerprint, key: idempotencyKey() };
    decisionKeys.set(cacheId, cached);
  }

  const submit = $("decision-submit");
  submit.disabled = true;
  const result = await api(
    "POST", `/v1/actions/${action.action_id}/${decision}`, payload,
    { "Idempotency-Key": cached.key },
  );
  submit.disabled = false;
  if (!result.ok) {
    $("decision-message").textContent = `${decision} refused: ${describeError(result)}`;
    return;
  }
  decisionKeys.delete(cacheId);
  $("decision-dialog").close();
  const message = `${decision} recorded: ${result.data.status}.`;
  $("approval-message").textContent = message;
  $("approval-message").classList.remove("error");
  await loadApprovals();
}

function logLine(text, kind) {
  const log = $("chat-log");
  log.querySelector(".chat-empty")?.remove();
  const item = document.createElement("li");
  item.className = kind;
  item.textContent = text;
  log.appendChild(item);
  log.scrollTop = log.scrollHeight;
}

async function sendChat(event) {
  event.preventDefault();
  const input = $("chat-input");
  const message = input.value.trim();
  if (!message) return;
  const caseId = $("chat-case").value;
  logLine(message, "user");
  input.value = "";
  const payload = { message };
  if (caseId) payload.case_id = caseId;
  const sendButton = $("chat-form").querySelector("button[type=submit]");
  sendButton.disabled = true;
  const result = await api("POST", "/v1/chat", payload, { "Idempotency-Key": idempotencyKey() });
  if (!result.ok) logLine(`Request refused: ${describeError(result)}`, "denied");
  else logLine(result.data.reply, result.data.outcome === "denied" ? "denied" : "copilot");
  if (caseId) await loadCaseMemory(caseId);
  sendButton.disabled = false;
  input.focus();
}

async function refreshAll() {
  if (!(await whoami())) {
    setDisconnectedState();
    return;
  }
  if (!STAFF_ROLES.includes(currentPrincipal.role)) return;
  await Promise.all([loadCases(), loadQueue(), loadApprovals()]);
}

function wire() {
  $("session").addEventListener("input", () => {
    const saved = sessionStorage.getItem("copilotSession") || "";
    if (saved && session() !== saved) {
      setDisconnectedState();
      setSessionState("Reconnect to continue", "error");
    }
  });
  $("session-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const previousSession = sessionStorage.getItem("copilotSession") || "";
    if (previousSession !== session()) setDisconnectedState();
    if (session()) sessionStorage.setItem("copilotSession", session());
    else sessionStorage.removeItem("copilotSession");
    await refreshAll();
  });
  $("refresh-button").addEventListener("click", refreshAll);
  $("chat-form").addEventListener("submit", sendChat);
  $("chat-case").addEventListener("change", () => loadCaseMemory($("chat-case").value));
  $("approval-status").addEventListener("change", loadApprovals);
  $("bench-evidence").addEventListener("click", () => benchCall("dispute_evidence"));
  $("bench-draft").addEventListener("click", () => benchCall("draft_dispute"));
  $("bench-propose").addEventListener("click", openProposalDialog);
  $("proposal-open").addEventListener("click", openProposalDialog);
  $("proposal-form").addEventListener("submit", submitProposal);
  $("proposal-type").addEventListener("change", updateProposalFields);
  $("proposal-form").addEventListener("input", () => { proposalKey = null; });
  $("proposal-form").addEventListener("change", () => { proposalKey = null; });
  $("proposal-dialog").addEventListener("close", () => { proposalKey = null; });
  $("decision-form").addEventListener("submit", submitDecision);
  $("decision-dialog").addEventListener("close", () => { pendingDecision = null; });
  $("lookup-form").addEventListener("submit", lookupRecord);
  $("lookup-kind").addEventListener("change", updateLookupLabel);
  document.querySelectorAll("[data-close-dialog]").forEach((button) => {
    button.addEventListener("click", () => $(button.dataset.closeDialog).close());
  });
  document.querySelectorAll(".suggestion").forEach((button) => {
    button.addEventListener("click", () => {
      $("chat-input").value = button.dataset.prompt || "";
      $("chat-input").focus();
    });
  });
  document.querySelectorAll(".nav-link").forEach((link) => {
    link.addEventListener("click", () => {
      document.querySelectorAll(".nav-link").forEach((item) => item.classList.remove("active"));
      link.classList.add("active");
    });
  });
  const saved = sessionStorage.getItem("copilotSession");
  if (saved) {
    $("session").value = saved;
    refreshAll();
  } else {
    setDisconnectedState();
  }
}

wire();
