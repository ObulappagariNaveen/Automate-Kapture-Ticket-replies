const $ = (id) => document.getElementById(id);
const MATCHED_TICKET_IDS_KEY = "kaptureMatchedTicketIds";

function today() {
  return new Date().toISOString().slice(0, 10);
}

function log(message, activityId = "activity") {
  const activity = $(activityId);
  if (!activity) return;
  const stamp = new Date().toLocaleTimeString();
  activity.textContent = `[${stamp}] ${message}\n` + activity.textContent;
}

async function api(path, payload) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.error || "Request failed");
  }
  return data;
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function csvEscape(value) {
  const text = String(value ?? "");
  if (/[",\n\r]/.test(text)) {
    return `"${text.replaceAll('"', '""')}"`;
  }
  return text;
}

function downloadCsv(filename, rows) {
  const headers = [
    "ticket_id",
    "task_id",
    "folder_id",
    "status",
    "substatus",
    "substatus_key",
    "title",
    "customer_email",
    "date",
    "age_days",
    "matched_keywords",
    "matched_fields",
    "url",
  ];
  const csv = [
    headers.join(","),
    ...rows.map((row) =>
      headers
        .map((key) => {
          const value = Array.isArray(row[key]) ? row[key].join("; ") : row[key];
          return csvEscape(value);
        })
        .join(",")
    ),
  ].join("\n");

  const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

function readConfigForm() {
  return {
    KAPTURE_TICKET_GET_AUTHORIZATION: $("getToken")?.value || "",
    KAPTURE_TICKET_PULL_AUTHORIZATION: $("pullToken")?.value || "",
    KAPTURE_TICKET_UPDATE_AUTHORIZATION: $("updateToken")?.value || "",
    KAPTURE_USERNAME: $("username")?.value || "",
    KAPTURE_PASSWORD: $("password")?.value || "",
  };
}

async function loadEnv() {
  try {
    const res = await fetch("/api/env");
    const data = await res.json();
    const missing = Object.entries(data.env)
      .filter(([, present]) => !present)
      .map(([key]) => key);
    $("envStatus").textContent = missing.length
      ? `Missing config: ${missing.join(", ")}`
      : "Config ready";
  } catch (err) {
    $("envStatus").textContent = "Config check failed";
  }
}

async function saveConfig() {
  const response = await fetch("/api/config", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(readConfigForm()),
  });
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.error || "Config save failed");
  }
  await loadEnv();
  return data;
}

function wireConfigSave() {
  const button = $("saveConfigBtn");
  if (!button) return;
  button.addEventListener("click", async () => {
    try {
      const data = await saveConfig();
      log(`Config saved for this session: ${data.updated.join(", ") || "nothing changed"}`);
    } catch (err) {
      log(`Config save failed: ${err.message}`);
    }
  });
}
