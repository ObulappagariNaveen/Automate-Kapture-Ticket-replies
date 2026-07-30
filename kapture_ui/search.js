let lastSearchResults = [];
let lastCategoryRows = [];
let lastAgedResults = [];

function searchPayload() {
  return {
    ...readConfigForm(),
    start_date: $("searchStartDate").value,
    end_date: $("searchEndDate").value,
    status: $("searchStatus").value,
    keywords: $("keywords").value,
    match_mode: $("matchMode").value,
    max_results: Number($("maxResults").value || 1000),
  };
}

function renderSearchResults(data) {
  lastSearchResults = data.results || [];
  const tbody = $("searchResultsBody");
  tbody.innerHTML = "";
  if (!lastSearchResults.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty">No matching tickets found.</td></tr>`;
  } else {
    for (const row of lastSearchResults) {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td><strong>${escapeHtml(row.ticket_id || "")}</strong></td>
        <td>${escapeHtml(row.status || "")}</td>
        <td>${escapeHtml(row.substatus || "")}</td>
        <td>${escapeHtml(row.title || "")}</td>
        <td>${escapeHtml((row.matched_keywords || []).join(", "))}</td>
        <td>${escapeHtml((row.matched_fields || []).join(", "))}</td>
      `;
      tbody.appendChild(tr);
    }
  }

  $("searchMeta").textContent = `Scanned ${data.scanned || 0} ticket(s), matched ${lastSearchResults.length}.`;
  $("scannedMetric").textContent = data.scanned || 0;
  $("matchedMetric").textContent = lastSearchResults.length;
  $("useMatchesBtn").disabled = lastSearchResults.length === 0;
  $("downloadSearchBtn").disabled = lastSearchResults.length === 0;
}

async function runKeywordSearch() {
  try {
    log("Running keyword search...");
    const data = await api("/api/search", searchPayload());
    renderSearchResults(data);
    log(`Keyword search complete. Matches: ${data.results.length}`);
  } catch (err) {
    log(`Keyword search failed: ${err.message}`);
  }
}

async function runCount() {
  try {
    const date = $("countDate").value;
    log(`Counting tickets for ${date}...`);
    const data = await api("/api/count", {
      ...readConfigForm(),
      date,
      limit: 500,
    });
    $("countResult").textContent = JSON.stringify(
      {
        total: data.total,
        status_breakdown: data.status_breakdown,
        substatus_breakdown: data.substatus_breakdown,
      },
      null,
      2
    );
    $("countMetric").textContent = data.total || 0;
    log(`Count complete. Total: ${data.total}`);
  } catch (err) {
    log(`Count failed: ${err.message}`);
  }
}

function useMatchedTickets() {
  const ids = lastSearchResults.map((row) => row.ticket_id).filter(Boolean);
  localStorage.setItem(MATCHED_TICKET_IDS_KEY, JSON.stringify(ids));
  log(`Saved ${ids.length} matched ticket ID(s) for reply page.`);
  window.location.href = "/reply.html";
}

function downloadSearchResults() {
  if (!lastSearchResults.length) return;
  const stamp = new Date().toISOString().replaceAll(":", "-").slice(0, 19);
  downloadCsv(`kapture-keyword-search-${stamp}.csv`, lastSearchResults);
  log(`Downloaded ${lastSearchResults.length} keyword search result(s).`);
}

function agedPayload() {
  return {
    ...readConfigForm(),
    start_date: $("agedStartDate").value,
    older_than_days: Number($("olderThanDays").value || 10),
    substatus_keys: $("agedSubstatuses").value,
    max_results: Number($("agedMaxResults").value || 1000),
  };
}

function renderAgedResults(data) {
  lastAgedResults = data.results || [];
  const tbody = $("agedResultsBody");
  tbody.innerHTML = "";
  if (!lastAgedResults.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty">No aged pending tickets matched this filter.</td></tr>`;
  } else {
    for (const row of lastAgedResults) {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td><strong>${escapeHtml(row.ticket_id || "")}</strong></td>
        <td>${escapeHtml(row.age_days ?? "")} days</td>
        <td>${escapeHtml(row.status || "")}</td>
        <td>${escapeHtml(row.substatus || "")}</td>
        <td><span class="key-pill">${escapeHtml(row.substatus_key || "")}</span></td>
        <td>${escapeHtml(row.title || "")}</td>
      `;
      tbody.appendChild(tr);
    }
  }
  $("agedMetric").textContent = lastAgedResults.length;
  $("downloadAgedBtn").disabled = lastAgedResults.length === 0;
  $("useAgedBtn").disabled = lastAgedResults.length === 0;
}

async function runAgedPending() {
  try {
    log("Finding aged pending tickets...");
    const data = await api("/api/aged-pending", agedPayload());
    renderAgedResults(data);
    log(
      `Aged pending complete. Scanned ${data.scanned || 0}, matched ${lastAgedResults.length}. Cutoff: ${
        data.cutoff_date || "-"
      }`
    );
  } catch (err) {
    log(`Aged pending failed: ${err.message}`);
  }
}

function useAgedTickets() {
  const ids = lastAgedResults.map((row) => row.ticket_id).filter(Boolean);
  localStorage.setItem(MATCHED_TICKET_IDS_KEY, JSON.stringify(ids));
  log(`Saved ${ids.length} aged pending ticket ID(s) for reply page.`);
  window.location.href = "/reply.html";
}

function downloadAgedResults() {
  if (!lastAgedResults.length) return;
  const stamp = new Date().toISOString().replaceAll(":", "-").slice(0, 19);
  downloadCsv(`kapture-aged-pending-${stamp}.csv`, lastAgedResults);
  log(`Downloaded ${lastAgedResults.length} aged pending ticket(s).`);
}

function readFileAsBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const value = String(reader.result || "");
      resolve(value.includes(",") ? value.split(",", 2)[1] : value);
    };
    reader.onerror = () => reject(reader.error || new Error("File read failed"));
    reader.readAsDataURL(file);
  });
}

async function runOcrTest() {
  try {
    const file = $("ocrImage").files[0];
    if (!file) {
      throw new Error("Select one screenshot image first");
    }
    log(`Running OCR test for ${file.name}...`);
    $("ocrResult").textContent = "Reading screenshot...";
    $("ocrMatchedKeywords").textContent = "Checking...";
    const data = await api("/api/ocr-test", {
      filename: file.name,
      content_type: file.type,
      data_base64: await readFileAsBase64(file),
      keywords: $("ocrKeywords").value,
      pattern: $("ocrPattern").value,
    });
    $("ocrResult").textContent = data.text || "No text detected.";
    const keywordStatus = data.keywords.length
      ? data.matched_keywords.length
        ? `Keywords: ${data.matched_keywords.join(", ")}`
        : "Keywords: no match"
      : "Keywords: none entered";
    const patternStatus = data.pattern
      ? `Pattern: ${data.pattern_matched ? "matched" : "not matched"}`
      : "Pattern: none entered";
    $("ocrMatchedKeywords").textContent = `${patternStatus}. ${keywordStatus}.`;
    log(`OCR test complete. Extracted ${data.text_length || 0} character(s).`);
  } catch (err) {
    $("ocrResult").textContent = "";
    $("ocrMatchedKeywords").textContent = "Failed.";
    log(`OCR test failed: ${err.message}`);
  }
}

function categoryPayload() {
  return {
    ...readConfigForm(),
    start_date: $("categoryStartDate").value,
    end_date: $("categoryEndDate").value,
    status: $("categoryStatus").value,
    categories: $("categories").value,
  };
}

function renderCategoryReport(data) {
  lastCategoryRows = data.rows || [];
  const tbody = $("categoryReportBody");
  tbody.innerHTML = "";
  if (!lastCategoryRows.length) {
    tbody.innerHTML = `<tr><td colspan="4" class="empty">No category counts returned.</td></tr>`;
  } else {
    for (const row of lastCategoryRows) {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${escapeHtml(row.date || "")}</td>
        <td>${escapeHtml(row.status || "")}</td>
        <td><strong>${escapeHtml(row.category || "")}</strong></td>
        <td>${escapeHtml(row.count ?? 0)}</td>
      `;
      tbody.appendChild(tr);
    }
  }

  const totals = Object.entries(data.total_by_category || {})
    .map(([category, count]) => `${category}: ${count}`)
    .join(", ");
  $("categoryReportMeta").textContent = `Scanned ${data.scanned || 0} ticket(s). ${totals || "No totals."}`;
  $("downloadCategoryReportBtn").disabled = lastCategoryRows.length === 0;
}

async function runCategoryReport() {
  try {
    log("Generating category report...");
    const data = await api("/api/category-report", categoryPayload());
    renderCategoryReport(data);
    log(`Category report complete. Rows: ${data.rows.length}`);
  } catch (err) {
    const help = err.message === "Unknown endpoint"
      ? "Unknown endpoint. Restart the local server to activate the latest backend."
      : err.message;
    log(`Category report failed: ${help}`);
  }
}

function downloadCategoryReport() {
  if (!lastCategoryRows.length) return;
  const headers = ["date", "status", "category", "count"];
  const csv = [
    headers.join(","),
    ...lastCategoryRows.map((row) => headers.map((key) => csvEscape(row[key])).join(",")),
  ].join("\n");
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  const stamp = new Date().toISOString().replaceAll(":", "-").slice(0, 19);
  link.href = url;
  link.download = `kapture-category-report-${stamp}.csv`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
  log(`Downloaded ${lastCategoryRows.length} category report row(s).`);
}

$("searchBtn").addEventListener("click", runKeywordSearch);
$("countBtn").addEventListener("click", runCount);
$("useMatchesBtn").addEventListener("click", useMatchedTickets);
$("downloadSearchBtn").addEventListener("click", downloadSearchResults);
$("agedPendingBtn").addEventListener("click", runAgedPending);
$("downloadAgedBtn").addEventListener("click", downloadAgedResults);
$("useAgedBtn").addEventListener("click", useAgedTickets);
$("ocrTestBtn").addEventListener("click", runOcrTest);
$("categoryReportBtn").addEventListener("click", runCategoryReport);
$("downloadCategoryReportBtn").addEventListener("click", downloadCategoryReport);

const todayValue = today();
$("countDate").value = todayValue;
$("searchStartDate").value = "2026-06-14";
$("searchEndDate").value = todayValue;
$("agedStartDate").value = "2026-06-14";
$("categoryStartDate").value = "2026-06-14";
$("categoryEndDate").value = todayValue;
wireConfigSave();
loadEnv();
