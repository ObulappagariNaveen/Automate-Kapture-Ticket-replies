#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import binascii
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from difflib import SequenceMatcher
from http.cookiejar import CookieJar
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
import urllib.request


ROOT = Path(__file__).resolve().parent
UI_ROOT = ROOT / "kapture_ui"
ENV_FILE = ROOT / "kapture.env"
STATS_FILE = ROOT / "kapture_ticket_stats.json"
SKIP_TICKET_IDS_FILE = ROOT / "kapture_skip_ticket_ids.txt"

# A browser cannot set a custom header on a cross-origin request without a CORS
# preflight, and this server never answers a preflight with CORS headers. Requiring
# the header is what stops any random page in the same browser from driving
# /api/send with the credentials this process already holds in memory.
UI_REQUEST_HEADER = "X-Kapture-UI"
LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "[::1]"}
MAX_REQUEST_BYTES = 64 * 1024 * 1024
SEND_DELAY_SECONDS = 1.0

sys.path.insert(0, str(ROOT))

import kapture_reply_system as kapture  # noqa: E402


def load_env_file() -> None:
    if not ENV_FILE.exists():
        return
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def json_bytes(payload: Any, status: int = 200) -> tuple[int, bytes]:
    return status, json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")


def now_local() -> dt.datetime:
    return dt.datetime.now().astimezone()


def load_stats() -> dict[str, Any]:
    if not STATS_FILE.exists():
        return {"sent_ticket_ids": [], "resolved_ticket_ids": [], "runs": []}
    try:
        data = json.loads(STATS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"sent_ticket_ids": [], "resolved_ticket_ids": [], "runs": []}
    return {
        "sent_ticket_ids": list(dict.fromkeys(data.get("sent_ticket_ids") or [])),
        "resolved_ticket_ids": list(dict.fromkeys(data.get("resolved_ticket_ids") or [])),
        "runs": list(data.get("runs") or [])[-100:],
    }


def save_stats(stats: dict[str, Any]) -> None:
    STATS_FILE.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")


def parse_id_text(value: Any) -> list[str]:
    if isinstance(value, list):
        items = value
    else:
        items = str(value or "").replace(",", "\n").splitlines()
    seen = set()
    ids = []
    for item in items:
        ticket_id = str(item).strip()
        if not ticket_id or ticket_id.startswith("#"):
            continue
        ticket_id = ticket_id.split("#", 1)[0].strip()
        if ticket_id and ticket_id not in seen:
            seen.add(ticket_id)
            ids.append(ticket_id)
    return ids


def load_manual_skip_ticket_ids() -> set[str]:
    if not SKIP_TICKET_IDS_FILE.exists():
        return set()
    try:
        return set(parse_id_text(SKIP_TICKET_IDS_FILE.read_text(encoding="utf-8")))
    except OSError:
        return set()


def stats_summary() -> dict[str, Any]:
    stats = load_stats()
    today = now_local().date().isoformat()
    runs = stats.get("runs") or []
    today_runs = [run for run in runs if str(run.get("date") or "") == today]
    return {
        "ok": True,
        "total_sent": len(stats.get("sent_ticket_ids") or []),
        "total_resolved": len(stats.get("resolved_ticket_ids") or []),
        "manual_skip_total": len(load_manual_skip_ticket_ids()),
        "today_sent": sum(int(run.get("sent_count") or 0) for run in today_runs),
        "today_resolved": sum(int(run.get("resolved_count") or 0) for run in today_runs),
        "last_run": runs[-1] if runs else None,
        "recent_runs": runs[-10:],
    }


def record_run_stats(rows: list[dict[str, Any]], status_action: str) -> dict[str, Any]:
    stats = load_stats()
    sent_ids = set(stats.get("sent_ticket_ids") or [])
    resolved_ids = set(stats.get("resolved_ticket_ids") or [])
    sent_this_run = []
    resolved_this_run = []

    for row in rows:
        ticket_id = str(row.get("ticket_id") or "")
        if not ticket_id:
            continue
        try:
            send_status = int(row.get("send_http_status") or 0)
        except ValueError:
            send_status = 0
        try:
            update_status = int(row.get("update_http_status") or 0)
        except ValueError:
            update_status = 0

        if 200 <= send_status < 300:
            sent_ids.add(ticket_id)
            sent_this_run.append(ticket_id)
        if status_action == "completed" and 200 <= update_status < 300:
            resolved_ids.add(ticket_id)
            resolved_this_run.append(ticket_id)

    timestamp = now_local()
    run = {
        "timestamp": timestamp.isoformat(timespec="seconds"),
        "date": timestamp.date().isoformat(),
        "attempted_count": len([row for row in rows if row.get("eligible")]),
        "sent_count": len(sent_this_run),
        "resolved_count": len(resolved_this_run),
        "status_action": status_action,
        "sent_ticket_ids": sent_this_run,
        "resolved_ticket_ids": resolved_this_run,
    }
    stats["sent_ticket_ids"] = sorted(sent_ids)
    stats["resolved_ticket_ids"] = sorted(resolved_ids)
    stats["runs"] = (stats.get("runs") or [])[-99:] + [run]
    save_stats(stats)
    return stats_summary()


def reset_stats() -> dict[str, Any]:
    save_stats({"sent_ticket_ids": [], "resolved_ticket_ids": [], "runs": []})
    return stats_summary()


def missing_env() -> dict[str, bool]:
    return {
        "KAPTURE_TICKET_GET_AUTHORIZATION": bool(os.environ.get("KAPTURE_TICKET_GET_AUTHORIZATION")),
        "KAPTURE_TICKET_PULL_AUTHORIZATION": bool(os.environ.get("KAPTURE_TICKET_PULL_AUTHORIZATION")),
        "KAPTURE_TICKET_UPDATE_AUTHORIZATION": bool(os.environ.get("KAPTURE_TICKET_UPDATE_AUTHORIZATION")),
        "KAPTURE_USERNAME": bool(os.environ.get("KAPTURE_USERNAME")),
        "KAPTURE_PASSWORD": bool(os.environ.get("KAPTURE_PASSWORD")),
    }


def set_config(body: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "KAPTURE_TICKET_GET_AUTHORIZATION",
        "KAPTURE_TICKET_PULL_AUTHORIZATION",
        "KAPTURE_TICKET_UPDATE_AUTHORIZATION",
        "KAPTURE_USERNAME",
        "KAPTURE_PASSWORD",
    }
    updated = []
    for key in allowed:
        value = str(body.get(key) or "").strip()
        if value:
            os.environ[key] = value
            updated.append(key)
    return {"ok": True, "updated": updated, "env": missing_env()}


def config_value(body: dict[str, Any], key: str) -> str:
    return str(body.get(key) or os.environ.get(key) or "").strip()


def apply_body_config(body: dict[str, Any]) -> None:
    for key in (
        "KAPTURE_TICKET_GET_AUTHORIZATION",
        "KAPTURE_TICKET_PULL_AUTHORIZATION",
        "KAPTURE_TICKET_UPDATE_AUTHORIZATION",
        "KAPTURE_USERNAME",
        "KAPTURE_PASSWORD",
    ):
        value = str(body.get(key) or "").strip()
        if value:
            os.environ[key] = value


def make_args(body: dict[str, Any]):
    class Args:
        pass

    args = Args()
    args.only_pending = bool(body.get("only_pending", True))
    args.skip_replied_substatus = bool(body.get("skip_replied_substatus", True))
    args.draft_id = str(body.get("draft_id") or "0")
    args.from_email = str(body.get("from_email") or kapture.FROM_EMAIL)
    args.cc_email = str(body.get("cc_email") or "")
    args.already_sent_ticket_ids = set(load_stats().get("sent_ticket_ids") or [])
    args.manual_skip_ticket_ids = load_manual_skip_ticket_ids() | set(parse_id_text(body.get("manual_skip_ticket_ids") or ""))
    return args


def parse_ticket_ids(body: dict[str, Any]) -> list[str]:
    ticket_ids = parse_id_text(body.get("ticket_ids") or "")
    limit = int(body.get("limit") or 5)
    return ticket_ids[:limit]


def dry_run(body: dict[str, Any]) -> dict[str, Any]:
    token = config_value(body, "KAPTURE_TICKET_GET_AUTHORIZATION")
    if not token:
        return {"ok": False, "error": "Missing Ticket Get Authorization. Open Config and paste KAPTURE_TICKET_GET_AUTHORIZATION."}

    ticket_ids = parse_ticket_ids(body)
    if not ticket_ids:
        return {"ok": False, "error": "Add at least one ticket ID"}

    args = make_args(body)
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
    rows = []
    for ticket_id in ticket_ids:
        if args.skip_replied_substatus and ticket_id in args.manual_skip_ticket_ids:
            rows.append(
                {
                    "ticket_id": ticket_id,
                    "eligible": False,
                    "reason": "manually_marked_already_replied",
                    "checked_at": kapture.now_iso(),
                }
            )
            continue
        if args.skip_replied_substatus and ticket_id in args.already_sent_ticket_ids:
            rows.append(
                {
                    "ticket_id": ticket_id,
                    "eligible": False,
                    "reason": "already_sent_by_this_automation",
                    "checked_at": kapture.now_iso(),
                }
            )
            continue
        details, error = kapture.get_ticket_details(opener, ticket_id, token)
        row = kapture.evaluate_ticket(ticket_id, details, error, args)
        row["checked_at"] = kapture.now_iso()
        rows.append(row)
    return {"ok": True, "rows": rows}


def send(body: dict[str, Any]) -> dict[str, Any]:
    message = str(body.get("message") or "").strip()
    if not message:
        return {"ok": False, "error": "Message is required before sending"}
    message_html = str(body.get("message_html") or "").strip()

    apply_body_config(body)
    env = missing_env()
    missing = [
        key
        for key, present in env.items()
        if not present and key not in {"KAPTURE_TICKET_PULL_AUTHORIZATION", "KAPTURE_TICKET_UPDATE_AUTHORIZATION"}
    ]
    status_action = str(body.get("status_action") or "none")
    if status_action != "none" and not env.get("KAPTURE_TICKET_UPDATE_AUTHORIZATION"):
        missing.append("KAPTURE_TICKET_UPDATE_AUTHORIZATION")
    if missing:
        return {"ok": False, "error": f"Missing environment variables: {', '.join(missing)}"}

    dry = dry_run(body)
    if not dry.get("ok"):
        return dry

    rows = dry["rows"]
    eligible_rows = [row for row in rows if row.get("eligible")]
    if not eligible_rows:
        return {"ok": False, "error": "No eligible tickets to send", "rows": rows}

    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
    kapture.login_to_portal(opener)

    greeting = str(body.get("greeting") or "Hi Team,")
    attachments, attachment_error = decode_attachments(body.get("attachments") or [])
    if attachment_error:
        return {"ok": False, "error": attachment_error, "rows": rows}
    sent_any = False
    for row in rows:
        row["send_http_status"] = ""
        row["send_response"] = ""
        row["update_http_status"] = ""
        row["update_response"] = ""
        if not row.get("eligible"):
            continue
        # Pace bulk runs the same way the CLI does, so Kapture does not see a burst.
        if sent_any:
            time.sleep(SEND_DELAY_SECONDS)
        status, text = kapture.send_reply(
            opener,
            row,
            message,
            greeting,
            attachments,
            message_html,
        )
        sent_any = True
        row["send_http_status"] = status
        row["send_response"] = text[:500]
        if 200 <= status < 300 and status_action != "none":
            update_status, update_text = update_ticket_status(body, row)
            row["update_http_status"] = update_status
            row["update_response"] = update_text[:500]

    tracker = record_run_stats(rows, status_action)
    return {"ok": True, "rows": rows, "tracker": tracker}


def decode_attachments(raw_attachments: Any) -> tuple[list[dict[str, Any]], str]:
    if not isinstance(raw_attachments, list):
        return [], "Invalid attachment payload"
    if len(raw_attachments) > 5:
        return [], "Attach at most 5 files"

    decoded = []
    total_size = 0
    for item in raw_attachments:
        if not isinstance(item, dict):
            return [], "Invalid attachment item"
        filename = str(item.get("filename") or "attachment").strip()
        content_type = str(item.get("content_type") or "application/octet-stream").strip()
        data_base64 = str(item.get("data_base64") or "")
        if not data_base64:
            continue
        try:
            content = base64.b64decode(data_base64, validate=True)
        except (binascii.Error, ValueError):
            return [], f"Invalid base64 data for {filename}"
        total_size += len(content)
        if total_size > 8 * 1024 * 1024:
            return [], "Attachments exceed 8 MB total"
        decoded.append(
            {
                "field_name": "attachment_file",
                "filename": filename,
                "content_type": content_type,
                "content": content,
            }
        )
    return decoded, ""


def ocr_test(body: dict[str, Any]) -> dict[str, Any]:
    filename = str(body.get("filename") or "screenshot.png").strip() or "screenshot.png"
    content_type = str(body.get("content_type") or "").strip().lower()
    data_base64 = str(body.get("data_base64") or "")
    keywords = parse_keywords(str(body.get("keywords") or ""))
    pattern = str(body.get("pattern") or "").strip()

    if not data_base64:
        return {"ok": False, "error": "Select one screenshot image first"}
    if content_type and not content_type.startswith("image/"):
        return {"ok": False, "error": "OCR test supports image files only"}

    try:
        content = base64.b64decode(data_base64, validate=True)
    except (binascii.Error, ValueError):
        return {"ok": False, "error": "Invalid screenshot data"}
    if len(content) > 8 * 1024 * 1024:
        return {"ok": False, "error": "Screenshot exceeds 8 MB"}

    tesseract_path = (
        shutil.which("tesseract")
        or ("/opt/homebrew/bin/tesseract" if Path("/opt/homebrew/bin/tesseract").exists() else "")
        or ("/usr/local/bin/tesseract" if Path("/usr/local/bin/tesseract").exists() else "")
    )
    if not tesseract_path:
        return {"ok": False, "error": "Tesseract is not installed or not available on PATH"}

    suffix = Path(filename).suffix.lower()
    if suffix not in {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}:
        suffix = ".png"

    temp_path = ""
    try:
        with tempfile.NamedTemporaryFile(prefix="kapture-ocr-", suffix=suffix, delete=False) as handle:
            handle.write(content)
            temp_path = handle.name
        completed = subprocess.run(
            [tesseract_path, temp_path, "stdout", "--psm", "6"],
            check=False,
            capture_output=True,
            text=True,
            timeout=45,
        )
    finally:
        if temp_path:
            try:
                os.unlink(temp_path)
            except OSError:
                pass

    if completed.returncode != 0:
        error = (completed.stderr or completed.stdout or "OCR failed").strip()
        return {"ok": False, "error": error[:500]}

    text = (completed.stdout or "").strip()
    normalized = text.lower()
    matched_keywords = [keyword for keyword in keywords if keyword in normalized]
    pattern_matched, pattern_regex = match_ocr_pattern(text, pattern)
    return {
        "ok": True,
        "filename": filename,
        "content_type": content_type,
        "text": text,
        "text_length": len(text),
        "keywords": keywords,
        "matched_keywords": matched_keywords,
        "pattern": pattern,
        "pattern_regex": pattern_regex,
        "pattern_matched": pattern_matched,
        "has_match": pattern_matched or (bool(matched_keywords) if keywords else False),
    }


def normalize_ocr_text(value: str) -> str:
    return " ".join(str(value or "").lower().split())


def match_ocr_pattern(text: str, pattern: str) -> tuple[bool, str]:
    if not pattern:
        return False, ""
    normalized_text = normalize_ocr_text(text)
    text_tokens = re.findall(r"[a-z0-9]+", normalized_text)
    pattern_with_placeholder = re.sub(r"\{any\}", " __KAPTURE_ANY__ ", pattern, flags=re.IGNORECASE)
    stopwords = {"is", "in", "a", "an", "the", "of", "to"}
    parts = []
    ordered_tokens = []
    for token in re.findall(r"__kapture_any__|[a-z0-9]+", pattern_with_placeholder.lower()):
        if token == "__kapture_any__":
            parts.append(r".+?")
        elif token not in stopwords:
            parts.append(re.escape(token))
            ordered_tokens.append(token)
    if not parts:
        return False, ""
    regex = r"\s*".join(parts)
    if re.search(regex, normalized_text, flags=re.IGNORECASE):
        return True, regex

    stable_tokens = ordered_tokens[1:] if "{any}" in pattern.lower() and len(ordered_tokens) > 3 else ordered_tokens
    fuzzy_matched = tokens_match_in_order(text_tokens, stable_tokens)
    return fuzzy_matched, f"{regex} OR ordered_tokens:{','.join(stable_tokens)}"


def tokens_match_in_order(text_tokens: list[str], expected_tokens: list[str]) -> bool:
    if not expected_tokens:
        return False
    position = 0
    matched = 0
    for expected in expected_tokens:
        found = False
        for index in range(position, len(text_tokens)):
            if token_matches(text_tokens[index], expected):
                position = index + 1
                matched += 1
                found = True
                break
        if not found:
            continue
    required = len(expected_tokens)
    allowed_misses = 1 if required >= 5 else 0
    return matched >= required - allowed_misses


def token_matches(actual: str, expected: str) -> bool:
    if actual == expected:
        return True
    if expected in actual or actual in expected:
        return min(len(actual), len(expected)) >= 4
    return SequenceMatcher(None, actual, expected).ratio() >= 0.78


def update_ticket_status(body: dict[str, Any], row: dict[str, Any]) -> tuple[int, str]:
    token = config_value(body, "KAPTURE_TICKET_UPDATE_AUTHORIZATION")
    status_action = str(body.get("status_action") or "none")
    agent_name = str(body.get("agent_name") or kapture.DEFAULT_AGENT_NAME).strip() or kapture.DEFAULT_AGENT_NAME
    if status_action == "pending":
        sub_status = str(body.get("pending_sub_status") or "US")
        disposition = str(body.get("pending_disposition") or "Valmo Tech Support")
        comment = str(body.get("pending_comment") or f"Moved to pending by {agent_name}.")
    elif status_action == "completed":
        sub_status = str(body.get("completed_sub_status") or "WOC")
        disposition = str(body.get("completed_disposition") or "Valmo Tech Support")
        comment = str(body.get("completed_comment") or f"Resolved by {agent_name}.")
    else:
        return 0, "No status update requested"

    payload = [
        {
            "comment": comment,
            "ticket_id": row["ticket_id"],
            "callback_time": "",
            "sub_status": sub_status,
            "queue": "",
            "disposition": disposition,
        }
    ]
    opener = urllib.request.build_opener()
    status, _headers, _data, raw = kapture.request_json(
        opener,
        kapture.BASE_URL + "/update-ticket-from-other-source.html/v.2.0",
        headers={"Authorization": f"Basic {token}", "Accept": "application/json"},
        payload=payload,
    )
    return status, raw


def make_pull_client(body: dict[str, Any]) -> tuple[urllib.request.OpenerDirector | None, dict[str, str], str, str]:
    apply_body_config(body)
    token = config_value(body, "KAPTURE_TICKET_PULL_AUTHORIZATION")
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
    if token:
        return opener, {"Authorization": f"Basic {token}", "Accept": "application/json"}, "pull_token", ""

    username = config_value(body, "KAPTURE_USERNAME")
    password = config_value(body, "KAPTURE_PASSWORD")
    if not username or not password:
        return (
            None,
            {},
            "",
            "Missing Ticket Pull Authorization. Add KAPTURE_TICKET_PULL_AUTHORIZATION, or save Kapture username/password so the server can try portal-login fallback.",
        )

    try:
        kapture.login_to_portal(opener)
    except SystemExit as exc:
        return None, {}, "", f"Portal login fallback failed: {exc}"

    return (
        opener,
        kapture.browser_headers(
            {
                "Accept": "application/json, text/plain, */*",
                "Referer": f"{kapture.BASE_URL}/nui/tickets/all_pending/2/-1/0",
                "X-Requested-With": "XMLHttpRequest",
            }
        ),
        "portal_login",
        "",
    )


def pull_tickets_page(
    opener: urllib.request.OpenerDirector,
    headers: dict[str, str],
    payload: list[dict[str, Any]],
    auth_mode: str,
) -> tuple[int, Any, str]:
    code, _headers, data, raw = kapture.request_json(
        opener,
        kapture.BASE_URL + "/select-ticket-between-start-and-end-dates.html/v.2.0",
        headers=headers,
        payload=payload,
    )
    if code != 200 or not isinstance(data, dict) or data.get("status") != "success":
        hint = ""
        if auth_mode == "portal_login":
            hint = " Portal-login fallback was used; if Kapture rejects it, paste KAPTURE_TICKET_PULL_AUTHORIZATION in Config."
        return code, data, f"Pull failed HTTP {code}.{hint} Response: {raw[:500]}"
    return code, data, ""


def count_tickets(body: dict[str, Any]) -> dict[str, Any]:
    opener, headers, auth_mode, error = make_pull_client(body)
    if error or opener is None:
        return {"ok": False, "error": error}
    day = str(body.get("date") or "").strip()
    if not day:
        return {"ok": False, "error": "Date is required"}
    limit = int(body.get("limit") or 500)
    status_filter = str(body.get("status") or "")
    offset = 0
    total = 0
    statuses: dict[str, int] = {}
    substatuses: dict[str, int] = {}
    pages = []
    for page in range(100):
        payload = [
            {
                "start_date": day,
                "end_date": day,
                "limit": str(limit),
                "offset": str(offset),
                "phone": "",
                "status": status_filter,
                "fd_ticket_detail": [{}],
                "fd_custom_ticket_detail": [{}],
                "valmo_tech_support": [{}],
            }
        ]
        code, data, pull_error = pull_tickets_page(opener, headers, payload, auth_mode)
        if pull_error:
            return {"ok": False, "error": pull_error}
        items = data.get("message") or []
        pages.append({"offset": offset, "count": len(items)})
        for item in items:
            status = str(item.get("status") or "")
            substatus = str(item.get("substatus") or "")
            statuses[status] = statuses.get(status, 0) + 1
            substatuses[substatus] = substatuses.get(substatus, 0) + 1
        total += len(items)
        if len(items) < limit:
            break
        offset += limit
    return {
        "ok": True,
        "date": day,
        "total": total,
        "status_breakdown": statuses,
        "substatus_breakdown": substatuses,
        "pages": pages,
        "auth_mode": auth_mode,
    }


def parse_iso_date(value: str, label: str) -> dt.date:
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{label} must be YYYY-MM-DD")


def parse_keywords(value: str) -> list[str]:
    seen = set()
    keywords = []
    for item in str(value or "").split(","):
        keyword = item.strip().casefold()
        if keyword and keyword not in seen:
            seen.add(keyword)
            keywords.append(keyword)
    return keywords


SUBSTATUS_LABELS = {
    "CL": "Closed",
    "CRS": "Customer Replied",
    "PS": "Pending",
    "RES": "Replied",
    "RS": "Resolved",
    "US": "Unattended",
    "WOC": "Waiting on Customer",
}


def parse_substatus_keys(value: str) -> list[str]:
    seen = set()
    keys = []
    for item in str(value or "").split(","):
        key = item.strip().upper()
        if key and key not in seen:
            seen.add(key)
            keys.append(key)
    return keys


def item_substatus_key(item: dict[str, Any]) -> str:
    for key in ("substatusKey", "subStatusKey", "sub_status", "subStatus", "sub_status_key"):
        value = str(item.get(key) or "").strip()
        if value:
            return value.upper()

    label = str(item.get("substatus") or item.get("subStatusName") or item.get("sub_status_name") or "").strip().lower()
    for key, known_label in SUBSTATUS_LABELS.items():
        if label == known_label.lower():
            return key
    return ""


def pulled_ticket_row(item: dict[str, Any], query_date: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    row = {
        "ticket_id": str(item.get("ticketId") or ""),
        "task_id": str(item.get("taskId") or ""),
        "folder_id": str(item.get("folderId") or ""),
        "status": str(item.get("status") or ""),
        "substatus": str(item.get("substatus") or ""),
        "substatus_key": item_substatus_key(item),
        "title": str(item.get("taskTitle") or item.get("title") or ""),
        "customer_email": str(item.get("customerEmail") or item.get("email") or ""),
        "date": str(item.get("date") or item.get("createdDate") or item.get("createDate") or query_date),
        "url": str(item.get("url") or ""),
    }
    if extra:
        row.update(extra)
    return row


def flatten_search_fields(value: Any, prefix: str = "") -> list[tuple[str, str]]:
    fields: list[tuple[str, str]] = []
    if isinstance(value, dict):
        for key, child in value.items():
            child_prefix = f"{prefix}.{key}" if prefix else str(key)
            fields.extend(flatten_search_fields(child, child_prefix))
    elif isinstance(value, list):
        for index, child in enumerate(value[:20]):
            child_prefix = f"{prefix}[{index}]"
            fields.extend(flatten_search_fields(child, child_prefix))
    elif value not in (None, ""):
        fields.append((prefix, str(value)))
    return fields


def match_ticket(item: dict[str, Any], keywords: list[str], mode: str) -> tuple[bool, list[str], list[str]]:
    fields = flatten_search_fields(item)
    searchable = " ".join(text.casefold() for _field, text in fields)
    matched_keywords = [keyword for keyword in keywords if keyword in searchable]
    if mode == "all":
        matched = len(matched_keywords) == len(keywords)
    else:
        matched = bool(matched_keywords)
    matched_fields = []
    if matched:
        for field, text in fields:
            normalized_text = text.casefold()
            if any(keyword in normalized_text for keyword in matched_keywords):
                matched_fields.append(field)
            if len(matched_fields) >= 5:
                break
    return matched, matched_keywords, matched_fields


def category_report(body: dict[str, Any]) -> dict[str, Any]:
    opener, headers, auth_mode, error = make_pull_client(body)
    if error or opener is None:
        return {"ok": False, "error": error}

    start = parse_iso_date(str(body.get("start_date") or ""), "Start date")
    end = parse_iso_date(str(body.get("end_date") or ""), "End date")
    if end < start:
        return {"ok": False, "error": "End date must be after start date"}
    if (end - start).days > 31:
        return {"ok": False, "error": "Please report at most 32 days at once"}

    categories = []
    seen_categories = set()
    for item in str(body.get("categories") or "").split(","):
        label = item.strip()
        key = label.lower()
        if label and key not in seen_categories:
            seen_categories.add(key)
            categories.append({"label": label, "key": key})
    if not categories:
        return {"ok": False, "error": "Add at least one comma-separated category, e.g. DRS,BTS"}

    status_filter = str(body.get("status") or "P")
    if status_filter == "pending_completed":
        status_scopes = [
            {"label": "Pending", "code": "P"},
            {"label": "Completed", "code": "C"},
        ]
    elif status_filter == "C":
        status_scopes = [{"label": "Completed", "code": "C"}]
    elif status_filter == "":
        status_scopes = [{"label": "All", "code": ""}]
    else:
        status_scopes = [{"label": "Pending", "code": "P"}]

    limit = min(max(int(body.get("page_limit") or 500), 1), 500)
    rows = []
    daily_counts: dict[str, dict[str, dict[str, int]]] = {}
    total_by_category = {
        f"{scope['label']} - {category['label']}": 0
        for scope in status_scopes
        for category in categories
    }
    scanned = 0
    pages = []

    day = start
    while day <= end:
        day_key = day.isoformat()
        daily_counts[day_key] = {
            scope["label"]: {category["label"]: 0 for category in categories}
            for scope in status_scopes
        }
        for scope in status_scopes:
            offset = 0
            while True:
                payload = [
                    {
                        "start_date": day_key,
                        "end_date": day_key,
                        "limit": str(limit),
                        "offset": str(offset),
                        "phone": "",
                        "status": scope["code"],
                        "fd_ticket_detail": [{}],
                        "fd_custom_ticket_detail": [{}],
                        "valmo_tech_support": [{}],
                    }
                ]
                code, data, pull_error = pull_tickets_page(opener, headers, payload, auth_mode)
                if pull_error:
                    return {"ok": False, "error": pull_error}
                items = data.get("message") or []
                pages.append(
                    {
                        "date": day_key,
                        "status": scope["label"],
                        "status_code": scope["code"],
                        "offset": offset,
                        "count": len(items),
                    }
                )
                scanned += len(items)

                for ticket in items:
                    if not isinstance(ticket, dict):
                        continue
                    searchable = " ".join(text.lower() for _field, text in flatten_search_fields(ticket))
                    for category in categories:
                        if category["key"] in searchable:
                            label = category["label"]
                            daily_counts[day_key][scope["label"]][label] += 1
                            total_by_category[f"{scope['label']} - {label}"] += 1

                if len(items) < limit:
                    break
                offset += limit
        day += dt.timedelta(days=1)

    for date_value, status_counts in daily_counts.items():
        for scope in status_scopes:
            for category in categories:
                label = category["label"]
                rows.append(
                    {
                        "date": date_value,
                        "status": scope["label"],
                        "category": label,
                        "count": status_counts.get(scope["label"], {}).get(label, 0),
                    }
                )

    return {
        "ok": True,
        "rows": rows,
        "categories": [category["label"] for category in categories],
        "statuses": [scope["label"] for scope in status_scopes],
        "total_by_category": total_by_category,
        "scanned": scanned,
        "pages": pages,
        "auth_mode": auth_mode,
    }


def search_tickets(body: dict[str, Any]) -> dict[str, Any]:
    opener, headers, auth_mode, error = make_pull_client(body)
    if error or opener is None:
        return {"ok": False, "error": error}

    start = parse_iso_date(str(body.get("start_date") or ""), "Start date")
    end = parse_iso_date(str(body.get("end_date") or ""), "End date")
    if end < start:
        return {"ok": False, "error": "End date must be after start date"}
    if (end - start).days > 31:
        return {"ok": False, "error": "Please search at most 32 days at once"}

    keywords = parse_keywords(str(body.get("keywords") or ""))
    if not keywords:
        return {"ok": False, "error": "Add at least one comma-separated keyword"}

    match_mode = str(body.get("match_mode") or "any").lower()
    if match_mode not in {"any", "all"}:
        match_mode = "any"

    status_filter = str(body.get("status") or "P")
    limit = min(max(int(body.get("page_limit") or 500), 1), 500)
    max_results = min(max(int(body.get("max_results") or 200), 1), 1000)

    results = []
    scanned = 0
    pages = []
    day = start
    while day <= end and len(results) < max_results:
        offset = 0
        while len(results) < max_results:
            payload = [
                {
                    "start_date": day.isoformat(),
                    "end_date": day.isoformat(),
                    "limit": str(limit),
                    "offset": str(offset),
                    "phone": "",
                    "status": status_filter,
                    "fd_ticket_detail": [{}],
                    "fd_custom_ticket_detail": [{}],
                    "valmo_tech_support": [{}],
                }
            ]
            code, data, pull_error = pull_tickets_page(opener, headers, payload, auth_mode)
            if pull_error:
                return {"ok": False, "error": pull_error}
            items = data.get("message") or []
            pages.append({"date": day.isoformat(), "offset": offset, "count": len(items)})
            scanned += len(items)
            for item in items:
                if not isinstance(item, dict):
                    continue
                matched, matched_keywords, matched_fields = match_ticket(item, keywords, match_mode)
                if not matched:
                    continue
                results.append(
                    pulled_ticket_row(
                        item,
                        day.isoformat(),
                        {
                            "matched_keywords": matched_keywords,
                            "matched_fields": matched_fields,
                        },
                    )
                )
                if len(results) >= max_results:
                    break
            if len(items) < limit:
                break
            offset += limit
        day += dt.timedelta(days=1)

    return {
        "ok": True,
        "results": results,
        "keywords": keywords,
        "match_mode": match_mode,
        "scanned": scanned,
        "pages": pages,
        "auth_mode": auth_mode,
    }


def aged_pending_tickets(body: dict[str, Any]) -> dict[str, Any]:
    opener, headers, auth_mode, error = make_pull_client(body)
    if error or opener is None:
        return {"ok": False, "error": error}

    start = parse_iso_date(str(body.get("start_date") or ""), "Start date")
    older_than_days = min(max(int(body.get("older_than_days") or 10), 1), 365)
    today_value = now_local().date()
    cutoff = today_value - dt.timedelta(days=older_than_days)
    explicit_end = str(body.get("end_date") or "").strip()
    if explicit_end:
        requested_end = parse_iso_date(explicit_end, "End date")
        if requested_end < cutoff:
            cutoff = requested_end
    if cutoff < start:
        return {
            "ok": False,
            "error": f"No date range to scan. Start date is after the older-than cutoff ({cutoff.isoformat()}).",
        }
    if (cutoff - start).days > 180:
        return {"ok": False, "error": "Please scan at most 180 backlog days at once"}

    allowed_keys = parse_substatus_keys(str(body.get("substatus_keys") or "US,PS"))
    if not allowed_keys:
        return {"ok": False, "error": "Add at least one substatus key, e.g. US,PS"}

    status_filter = str(body.get("status") or "P")
    limit = min(max(int(body.get("page_limit") or 500), 1), 500)
    max_results = min(max(int(body.get("max_results") or 1000), 1), 3000)
    allowed_labels = {SUBSTATUS_LABELS.get(key, key).lower() for key in allowed_keys}

    results = []
    scanned = 0
    pages = []
    daily_counts: dict[str, int] = {}

    day = start
    while day <= cutoff and len(results) < max_results:
        day_key = day.isoformat()
        offset = 0
        daily_counts[day_key] = 0
        while len(results) < max_results:
            payload = [
                {
                    "start_date": day_key,
                    "end_date": day_key,
                    "limit": str(limit),
                    "offset": str(offset),
                    "phone": "",
                    "status": status_filter,
                    "fd_ticket_detail": [{}],
                    "fd_custom_ticket_detail": [{}],
                    "valmo_tech_support": [{}],
                }
            ]
            code, data, pull_error = pull_tickets_page(opener, headers, payload, auth_mode)
            if pull_error:
                return {"ok": False, "error": pull_error}
            items = data.get("message") or []
            pages.append({"date": day_key, "offset": offset, "count": len(items)})
            scanned += len(items)
            for item in items:
                if not isinstance(item, dict):
                    continue
                substatus_key = item_substatus_key(item)
                substatus_label = str(item.get("substatus") or "").strip()
                if substatus_key not in allowed_keys and substatus_label.lower() not in allowed_labels:
                    continue
                age_days = (today_value - day).days
                daily_counts[day_key] += 1
                results.append(
                    pulled_ticket_row(
                        item,
                        day_key,
                        {
                            "age_days": age_days,
                            "matched_keywords": [f"older than {older_than_days} days"],
                            "matched_fields": ["created_date", "substatus"],
                        },
                    )
                )
                if len(results) >= max_results:
                    break
            if len(items) < limit:
                break
            offset += limit
        day += dt.timedelta(days=1)

    return {
        "ok": True,
        "results": results,
        "scanned": scanned,
        "cutoff_date": cutoff.isoformat(),
        "older_than_days": older_than_days,
        "included_substatus_keys": allowed_keys,
        "daily_counts": daily_counts,
        "pages": pages,
        "auth_mode": auth_mode,
    }


def is_loopback_client(client_host: str) -> bool:
    host = str(client_host or "").strip().lower()
    return host in LOOPBACK_HOSTS or host.startswith("127.")


def origin_is_local(origin: str) -> bool:
    """Blank Origin means a same-origin/non-browser call, which is fine here."""
    if not origin:
        return True
    hostname = urlparse(origin).hostname or ""
    return hostname.lower() in LOOPBACK_HOSTS


class Handler(BaseHTTPRequestHandler):
    server_version = "KaptureReplyUI"
    sys_version = ""

    def log_message(self, format: str, *args: Any) -> None:
        return

    def send_content(self, status: int, content: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; "
            "style-src 'self' 'unsafe-inline'; script-src 'self'; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",
        )
        self.end_headers()
        self.wfile.write(content)

    def send_error_json(self, status: int, message: str) -> None:
        _status, content = json_bytes({"ok": False, "error": message}, status)
        self.send_content(status, content, "application/json")

    def reject_reason(self) -> str:
        """Return a rejection message for an untrusted request, else ''."""
        if not is_loopback_client(self.client_address[0] if self.client_address else ""):
            return "This server only accepts requests from this machine."
        if not origin_is_local(self.headers.get("Origin") or ""):
            return "Cross-origin requests are not allowed."
        if not self.headers.get(UI_REQUEST_HEADER):
            return (
                f"Missing {UI_REQUEST_HEADER} header. Open the tool at "
                "http://127.0.0.1:8765/ instead of calling this endpoint directly."
            )
        return ""

    def do_OPTIONS(self) -> None:
        # Never answer a CORS preflight, so cross-origin callers cannot get permission
        # to send the header required above.
        self.send_error_json(405, "Preflight is not supported")

    def do_GET(self) -> None:
        if not is_loopback_client(self.client_address[0] if self.client_address else ""):
            self.send_content(403, b"Forbidden", "text/plain")
            return
        parsed = urlparse(self.path)
        if parsed.path == "/api/env":
            status, content = json_bytes({"ok": True, "env": missing_env()})
            self.send_content(status, content, "application/json")
            return
        if parsed.path == "/api/stats":
            status, content = json_bytes(stats_summary())
            self.send_content(status, content, "application/json")
            return

        file_path = UI_ROOT / "index.html" if parsed.path == "/" else UI_ROOT / parsed.path.lstrip("/")
        if not file_path.resolve().is_relative_to(UI_ROOT.resolve()) or not file_path.exists():
            self.send_content(404, b"Not found", "text/plain")
            return
        content_type = mimetype(file_path)
        self.send_content(200, file_path.read_bytes(), content_type)

    def do_POST(self) -> None:
        rejection = self.reject_reason()
        if rejection:
            self.send_error_json(403, rejection)
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
            if length > MAX_REQUEST_BYTES:
                self.send_error_json(413, "Request body is too large")
                return
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            if not isinstance(body, dict):
                self.send_error_json(400, "Request body must be a JSON object")
                return
            path = urlparse(self.path).path
            if path == "/api/dry-run":
                result = dry_run(body)
            elif path == "/api/send":
                result = send(body)
            elif path == "/api/count":
                result = count_tickets(body)
            elif path == "/api/search":
                result = search_tickets(body)
            elif path == "/api/category-report":
                result = category_report(body)
            elif path == "/api/aged-pending":
                result = aged_pending_tickets(body)
            elif path == "/api/ocr-test":
                result = ocr_test(body)
            elif path == "/api/config":
                result = set_config(body)
            elif path == "/api/stats/reset":
                result = reset_stats()
            else:
                result = {"ok": False, "error": "Unknown endpoint"}
                status, content = json_bytes(result, 404)
                self.send_content(status, content, "application/json")
                return
            status, content = json_bytes(result, 200 if result.get("ok") else 400)
            self.send_content(status, content, "application/json")
        except Exception as exc:
            # Keep the stack trace in the terminal running the server; the browser
            # response stays generic so internals are not handed to a caller.
            print(f"[error] {urlparse(self.path).path}: {exc}", file=sys.stderr)
            traceback.print_exc(file=sys.stderr)
            self.send_error_json(500, f"Server error: {type(exc).__name__}. See the server terminal for details.")


def mimetype(path: Path) -> str:
    if path.suffix == ".html":
        return "text/html; charset=utf-8"
    if path.suffix == ".css":
        return "text/css; charset=utf-8"
    if path.suffix == ".js":
        return "text/javascript; charset=utf-8"
    if path.suffix == ".svg":
        return "image/svg+xml"
    if path.suffix == ".ico":
        return "image/x-icon"
    if path.suffix == ".png":
        return "image/png"
    if path.suffix == ".woff2":
        return "font/woff2"
    return "application/octet-stream"


def main() -> None:
    load_env_file()
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not is_loopback_client(args.host):
        print(
            f"Refusing to bind {args.host}: this tool holds Kapture credentials in memory "
            "and must stay on 127.0.0.1.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Kapture UI running at http://{args.host}:{args.port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
