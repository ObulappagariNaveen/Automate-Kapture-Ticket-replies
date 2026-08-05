const $ = (id) => document.getElementById(id);
const MATCHED_TICKET_IDS_KEY = "kaptureMatchedTicketIds";
const THEME_KEY = "kaptureTheme";

/*
 * Every POST carries this header. A browser cannot add a custom header to a
 * cross-origin request without a CORS preflight, and the local server never
 * answers a preflight, so no other page in this browser can drive /api/send
 * using the credentials the server already holds. The server rejects any POST
 * that arrives without it.
 */
const UI_REQUEST_HEADERS = {
  "Content-Type": "application/json",
  "X-Kapture-UI": "1",
};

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
    headers: UI_REQUEST_HEADERS,
    body: JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.error || "Request failed");
  }
  return data;
}

/*
 * Wire a click handler that spins the button and blocks re-entry until the work
 * settles, so a slow bulk run cannot be fired twice by an impatient click.
 */
function onClick(id, handler) {
  const button = $(id);
  if (!button) return;
  button.addEventListener("click", async (event) => {
    if (button.getAttribute("aria-busy") === "true") return;
    button.setAttribute("aria-busy", "true");
    try {
      await handler(event);
    } finally {
      button.removeAttribute("aria-busy");
    }
  });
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

function setEnvChip(state, text) {
  const chip = $("envStatus");
  if (!chip) return;
  chip.dataset.state = state;
  chip.textContent = text;
}

async function loadEnv() {
  try {
    const res = await fetch("/api/env");
    const data = await res.json();
    const missing = Object.entries(data.env)
      .filter(([, present]) => !present)
      .map(([key]) => key.replace("KAPTURE_", "").replaceAll("_", " ").toLowerCase());
    if (missing.length) {
      setEnvChip("missing", `Missing: ${missing.join(", ")}`);
    } else {
      setEnvChip("ready", "Config ready");
    }
  } catch (err) {
    setEnvChip("error", "Config check failed");
  }
}

async function saveConfig() {
  const response = await fetch("/api/config", {
    method: "POST",
    headers: UI_REQUEST_HEADERS,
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
  onClick("saveConfigBtn", async () => {
    try {
      const data = await saveConfig();
      log(`Config saved for this session: ${data.updated.join(", ") || "nothing changed"}`);
    } catch (err) {
      log(`Config save failed: ${err.message}`);
    }
  });
}

function currentTheme() {
  const explicit = document.documentElement.getAttribute("data-theme");
  if (explicit) return explicit;
  return window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
}

function wireThemeToggle() {
  const button = $("themeToggle");
  if (!button) return;
  button.addEventListener("click", () => {
    const next = currentTheme() === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    try {
      localStorage.setItem(THEME_KEY, next);
    } catch (err) {
      /* Non-fatal: the theme just will not persist across reloads. */
    }
  });
}

wireThemeToggle();
