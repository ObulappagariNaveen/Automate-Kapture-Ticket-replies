let lastRows = [];
let selectedAttachments = [];
const DEFAULT_AGENT_NAME = "Obulappagari Naveen Kumar";
const SUBSTATUS_PRESETS = {
  WOC: "WOC",
  RS: "RS",
  CL: "CL",
  PS: "PS",
  US: "US",
  CRS: "CRS",
  RES: "RES",
};

function payload() {
  const messageData = messagePayload();
  const agentName = ($("statusAgentName").value || DEFAULT_AGENT_NAME).trim();
  const statusComment = $("statusComment").value.trim();
  return {
    ticket_ids: $("ticketIds").value,
    message: messageData.text,
    message_html: messageData.html,
    greeting: $("greeting").value,
    limit: Number($("limit").value || 5),
    only_pending: $("onlyPending").checked,
    skip_replied_substatus: $("skipReplied").checked,
    manual_skip_ticket_ids: $("manualSkipTicketIds").value,
    ...readConfigForm(),
    status_action: $("statusAction").value,
    pending_sub_status: $("pendingSubStatus").value,
    completed_sub_status: $("completedSubStatus").value,
    agent_name: agentName,
    pending_comment: statusComment || `Moved to pending by ${agentName}.`,
    completed_comment: statusComment || `Resolved by ${agentName}.`,
    attachments: selectedAttachments,
  };
}

function messagePayload() {
  const editor = $("message");
  return {
    text: editor.innerText.replace(/\u00a0/g, " ").trim(),
    html: sanitizeEditorHtml(editor.innerHTML),
  };
}

function syncCompletedSubstatusPreset() {
  const value = $("completedSubStatusPreset").value;
  if (value !== "custom") {
    $("completedSubStatus").value = SUBSTATUS_PRESETS[value] || value;
  }
}

function sanitizeEditorHtml(html) {
  const template = document.createElement("template");
  template.innerHTML = html;
  for (const node of template.content.querySelectorAll("script, style, meta, link")) {
    node.remove();
  }
  for (const element of template.content.querySelectorAll("*")) {
    for (const attr of Array.from(element.attributes)) {
      const name = attr.name.toLowerCase();
      const value = attr.value || "";
      if (name.startsWith("on")) {
        element.removeAttribute(attr.name);
      }
      if ((name === "href" || name === "src") && /^javascript:/i.test(value)) {
        element.removeAttribute(attr.name);
      }
    }
  }
  return template.innerHTML.trim();
}

function renderRows(rows) {
  lastRows = rows || [];
  const tbody = $("resultsBody");
  tbody.innerHTML = "";
  if (!lastRows.length) {
    tbody.innerHTML = `<tr><td colspan="9" class="empty">No rows returned.</td></tr>`;
  } else {
    for (const row of lastRows) {
      const tr = document.createElement("tr");
      const evidence = [row.valmo_reply_evidence, row.prior_valmo_reply_evidence]
        .filter(Boolean)
        .join(" | ");
      const reason = formatReason(row.reason || "", evidence);
      const response = row.send_response ? `HTTP ${row.send_http_status}: ${row.send_response}` : reason;
      const updateResponse = row.update_response
        ? `HTTP ${row.update_http_status}: ${row.update_response}`
        : "";
      tr.innerHTML = `
        <td><strong>${escapeHtml(row.ticket_id || "")}</strong></td>
        <td><span class="badge ${row.eligible ? "yes" : "no"}">${row.eligible ? "Yes" : "No"}</span></td>
        <td>${escapeHtml(row.status || "")}</td>
        <td>${escapeHtml(row.substatus || "")}</td>
        <td>${escapeHtml(row.customer_name || "")}</td>
        <td>${escapeHtml(row.to_email || "")}</td>
        <td>${escapeHtml(row.subject_email || "")}</td>
        <td>${escapeHtml(response)}</td>
        <td>${escapeHtml(updateResponse)}</td>
      `;
      tbody.appendChild(tr);
    }
  }

  const total = lastRows.length;
  const eligible = lastRows.filter((row) => row.eligible).length;
  $("totalMetric").textContent = total;
  $("eligibleMetric").textContent = eligible;
  $("skippedMetric").textContent = total - eligible;
  $("sendBtn").disabled = eligible === 0;
}

function formatReason(reason, evidence = "") {
  const labels = {
    manually_marked_already_replied: "Already replied / skipped from skip list",
    already_sent_by_this_automation: "Already replied / sent earlier by this automation",
    conversation_contains_prior_valmo_reply: "Already replied / Valmo reply found in conversation",
    latest_reply_looks_from_valmo: "Already replied / latest sender looks like Valmo",
    substatus_indicates_already_replied: "Already replied / Kapture substatus is Replied",
    missing_to_email: "Skipped / missing customer email",
    to_email_is_valmo: "Skipped / recipient is Valmo support email",
  };
  const parts = String(reason || "")
    .split(";")
    .filter(Boolean)
    .map((part) => labels[part] || part);
  const text = parts.join("; ") || "";
  return evidence ? `${text} (${evidence})` : text;
}

function bytesToBase64(bytes) {
  let binary = "";
  const chunkSize = 0x8000;
  for (let index = 0; index < bytes.length; index += chunkSize) {
    const chunk = bytes.subarray(index, index + chunkSize);
    binary += String.fromCharCode(...chunk);
  }
  return btoa(binary);
}

function formatBytes(value) {
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

function renderAttachments() {
  if (!selectedAttachments.length) {
    $("attachmentList").textContent = "No attachments selected.";
    return;
  }
  const size = selectedAttachments.reduce((sum, item) => sum + item.size, 0);
  const names = selectedAttachments.map((item) => `${item.filename} (${formatBytes(item.size)})`).join(", ");
  $("attachmentList").textContent = `${selectedAttachments.length} file(s), ${formatBytes(size)}: ${names}`;
}

async function readSelectedFiles(files) {
  const picked = Array.from(files || []);
  if (picked.length > 5) {
    throw new Error("Attach at most 5 files");
  }
  const totalSize = picked.reduce((sum, file) => sum + file.size, 0);
  if (totalSize > 8 * 1024 * 1024) {
    throw new Error("Attachments exceed 8 MB total");
  }
  const attachments = [];
  for (const file of picked) {
    const buffer = await file.arrayBuffer();
    attachments.push({
      filename: file.name,
      content_type: file.type || "application/octet-stream",
      size: file.size,
      data_base64: bytesToBase64(new Uint8Array(buffer)),
    });
  }
  return attachments;
}

function insertHtmlAtCursor(html) {
  const selection = window.getSelection();
  if (!selection || selection.rangeCount === 0) {
    $("message").insertAdjacentHTML("beforeend", html);
    return;
  }
  const range = selection.getRangeAt(0);
  range.deleteContents();
  const template = document.createElement("template");
  template.innerHTML = html;
  const fragment = template.content;
  const lastNode = fragment.lastChild;
  range.insertNode(fragment);
  if (lastNode) {
    range.setStartAfter(lastNode);
    range.collapse(true);
    selection.removeAllRanges();
    selection.addRange(range);
  }
}

function loadMatchedTickets() {
  const raw = localStorage.getItem(MATCHED_TICKET_IDS_KEY);
  const ids = raw ? JSON.parse(raw) : [];
  $("ticketIds").value = ids.join("\n");
  $("limit").value = String(ids.length || 5);
  renderRows([]);
  log(ids.length ? `Loaded ${ids.length} ticket ID(s) from keyword search.` : "No keyword-search matches found.");
}

async function loadTracker() {
  try {
    const response = await fetch("/api/stats");
    const data = await response.json();
    if (!response.ok || !data.ok) {
      throw new Error(data.error || "Tracker load failed");
    }
    renderTracker(data);
  } catch (err) {
    log(`Tracker load failed: ${err.message}`);
  }
}

function renderTracker(data) {
  $("todayResolvedMetric").textContent = data.today_resolved || 0;
  $("todaySentMetric").textContent = data.today_sent || 0;
  $("totalResolvedMetric").textContent = data.total_resolved || 0;
  $("totalSentMetric").textContent = data.total_sent || 0;
  const last = data.last_run;
  const manualSkip = data.manual_skip_total ? ` Manual skip IDs: ${data.manual_skip_total}.` : "";
  $("lastRunText").textContent = last
    ? `Last run: ${last.sent_count || 0} sent, ${last.resolved_count || 0} resolved at ${last.timestamp || ""}.${manualSkip}`
    : `No send run recorded yet.${manualSkip}`;
}

$("dryRunBtn").addEventListener("click", async () => {
  try {
    log("Running dry run...");
    const data = await api("/api/dry-run", payload());
    renderRows(data.rows);
    const eligible = data.rows.filter((row) => row.eligible).length;
    log(`Dry run complete. Total: ${data.rows.length}, Eligible: ${eligible}, Skipped: ${data.rows.length - eligible}`);
  } catch (err) {
    log(`Dry run failed: ${err.message}`);
  }
});

$("sendBtn").addEventListener("click", async () => {
  const eligible = lastRows.filter((row) => row.eligible).length;
  if (!eligible) return;
  const attachmentNote = selectedAttachments.length
    ? ` with ${selectedAttachments.length} attachment(s)`
    : "";
  const ok = window.confirm(`Send replies for ${eligible} eligible ticket(s)${attachmentNote}?`);
  if (!ok) return;
  try {
    log(`Sending ${eligible} eligible ticket(s)...`);
    const data = await api("/api/send", payload());
    renderRows(data.rows);
    if (data.tracker) {
      renderTracker(data.tracker);
    } else {
      await loadTracker();
    }
    log("Send run complete. Check response column.");
  } catch (err) {
    log(`Send failed: ${err.message}`);
  }
});

$("message").addEventListener("paste", (event) => {
  const items = Array.from(event.clipboardData?.items || []);
  const imageItems = items.filter((item) => item.type.startsWith("image/"));
  if (!imageItems.length) return;
  event.preventDefault();
  for (const item of imageItems) {
    const file = item.getAsFile();
    if (!file) continue;
    if (file.size > 4 * 1024 * 1024) {
      log("Pasted image skipped: inline image is larger than 4 MB.");
      continue;
    }
    const reader = new FileReader();
    reader.onload = () => {
      const src = String(reader.result || "");
      insertHtmlAtCursor(`<img src="${src}" alt="Pasted screenshot" />`);
      insertHtmlAtCursor("<div><br /></div>");
      log("Pasted screenshot into reply message.");
    };
    reader.readAsDataURL(file);
  }
});

$("attachments").addEventListener("change", async (event) => {
  try {
    selectedAttachments = await readSelectedFiles(event.target.files);
    renderAttachments();
    log(`Selected ${selectedAttachments.length} attachment(s).`);
  } catch (err) {
    selectedAttachments = [];
    $("attachments").value = "";
    renderAttachments();
    log(`Attachment selection failed: ${err.message}`);
  }
});

$("clearAttachmentsBtn").addEventListener("click", () => {
  selectedAttachments = [];
  $("attachments").value = "";
  renderAttachments();
  log("Cleared attachments.");
});

$("clearBtn").addEventListener("click", () => {
  $("ticketIds").value = "";
  renderRows([]);
  log("Cleared ticket list.");
});

$("loadMatchesBtn").addEventListener("click", loadMatchedTickets);
$("completedSubStatusPreset").addEventListener("change", syncCompletedSubstatusPreset);

$("resetTrackerBtn").addEventListener("click", async () => {
  const ok = window.confirm("Reset local sent/resolved ticket tracker?");
  if (!ok) return;
  try {
    const data = await api("/api/stats/reset", {});
    renderTracker(data);
    log("Resolution tracker reset.");
  } catch (err) {
    log(`Tracker reset failed: ${err.message}`);
  }
});

wireConfigSave();
renderAttachments();
loadEnv();
loadTracker();

if (localStorage.getItem(MATCHED_TICKET_IDS_KEY)) {
  loadMatchedTickets();
}
