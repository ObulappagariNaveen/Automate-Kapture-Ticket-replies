#!/usr/bin/env python3
"""
Kapture reply automation, v1.

Default mode is dry-run. It only sends replies when --send is passed.

Credentials/tokens are read from environment variables:
  KAPTURE_USERNAME
  KAPTURE_PASSWORD
  KAPTURE_TICKET_GET_AUTHORIZATION

Example:
  python3 work/kapture_reply_system.py \
    --tickets-file work/tickets.txt \
    --message "Please check now..." \
    --limit 5

  python3 work/kapture_reply_system.py \
    --tickets-file work/tickets.txt \
    --message "Please check now..." \
    --limit 5 \
    --send
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import mimetypes
import os
import re
import sys
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path
from typing import Any


BASE_URL = "https://meeshovalmotech.int.kapturecrm.com"
LOGIN_PAGE = f"{BASE_URL}/nui/login"
LOGIN_API = (
    f"{BASE_URL}/api/version3/employee/kapture-employee-login.html"
    f"?_uri={urllib.parse.quote(LOGIN_PAGE, safe='')}"
)
TICKET_GET_API = f"{BASE_URL}/search-ticket-by-ticket-id.html/v.2.0"
SEND_EMAIL_API = f"{BASE_URL}/api/version3/ticket/send-email"

FROM_EMAIL = "tech-support@valmo.in"
DEFAULT_AGENT_NAME = "Obulappagari Naveen Kumar"
VALMO_EMAILS = {
    "tech-support@valmo.in",
    "valmo-support-3@valmo.in",
}
VALMO_REPLY_NAMES = {
    DEFAULT_AGENT_NAME.casefold(),
    "valmo tech support",
    "automation",
}


def flatten_fields(value: Any, prefix: str = "") -> list[tuple[str, str]]:
    fields: list[tuple[str, str]] = []
    if isinstance(value, dict):
        for key, child in value.items():
            child_prefix = f"{prefix}.{key}" if prefix else str(key)
            fields.extend(flatten_fields(child, child_prefix))
    elif isinstance(value, list):
        for index, child in enumerate(value[:30]):
            child_prefix = f"{prefix}[{index}]"
            fields.extend(flatten_fields(child, child_prefix))
    elif value not in (None, ""):
        fields.append((prefix, str(value)))
    return fields


def latest_reply_from_valmo_evidence(task: dict[str, Any]) -> str:
    """
    Kapture ticket-detail responses differ by view/version. When sender fields are
    present, use only latest/conversation/reply/message-looking fields so generic
    group or disposition labels do not cause false skips.
    """
    timeline_keys = ("last", "latest", "recent", "conversation", "reply", "message", "mail", "email")
    sender_keys = (
        "from",
        "sender",
        "agent",
        "employee",
        "responder",
        "createdby",
        "created_by",
        "updatedby",
        "updated_by",
        "user",
        "name",
    )
    blocked_recipient_keys = ("customer", "requester", "requestor", "to", "cc", "bcc")
    valmo_emails = {email.casefold() for email in VALMO_EMAILS | {FROM_EMAIL}}

    for field, raw_value in flatten_fields(task):
        normalized_field = field.replace("-", "_").casefold()
        if not any(marker in normalized_field for marker in timeline_keys):
            continue
        if any(marker in normalized_field for marker in blocked_recipient_keys):
            continue
        if not any(marker in normalized_field for marker in sender_keys):
            continue

        normalized_value = " ".join(raw_value.replace("\u00a0", " ").split()).casefold()
        if not normalized_value:
            continue
        if any(email in normalized_value for email in valmo_emails) or "@valmo.in" in normalized_value:
            return f"{field}={raw_value[:120]}"
        if any(name in normalized_value for name in VALMO_REPLY_NAMES):
            return f"{field}={raw_value[:120]}"
    return ""


def strip_standard_acknowledgement(value: str) -> str:
    normalized = " ".join(value.replace("\u00a0", " ").split()).casefold()
    patterns = (
        r"thanks for raising a ticket to valmo tech support\.?",
        r"your ticket reference number is\s*[0-9]+\.?",
        r"we are looking into your request and will provide an update soon\.?",
        r"thanks and regards\s+valmo tech support",
    )
    for pattern in patterns:
        normalized = re.sub(pattern, " ", normalized, flags=re.IGNORECASE)
    return " ".join(normalized.split())


def prior_valmo_reply_evidence(task: dict[str, Any]) -> str:
    body_keys = (
        "conversation",
        "reply",
        "message",
        "mail",
        "email",
        "body",
        "content",
        "description",
        "comment",
        "note",
        "thread",
    )
    valmo_markers = tuple(email.casefold() for email in VALMO_EMAILS | {FROM_EMAIL}) + (
        "valmo tech support",
        "power mail by kapture",
    )
    reply_markers = (
        "regards",
        "wrote",
        "please",
        "check",
        "resolved",
        "closing",
        "contact support",
        "waiting on customer",
    )

    for field, raw_value in flatten_fields(task):
        normalized_field = field.replace("-", "_").casefold()
        if not any(marker in normalized_field for marker in body_keys):
            continue

        cleaned_value = strip_standard_acknowledgement(raw_value)
        if not cleaned_value:
            continue
        has_valmo_marker = any(marker in cleaned_value for marker in valmo_markers)
        has_reply_marker = any(marker in cleaned_value for marker in reply_markers)
        if has_valmo_marker and has_reply_marker:
            return f"{field} contains previous Valmo reply"
    return ""


def already_sent_by_automation(ticket_id: str, args: argparse.Namespace) -> bool:
    sent_ids = getattr(args, "already_sent_ticket_ids", set()) or set()
    return str(ticket_id) in {str(value) for value in sent_ids}


def manually_marked_already_replied(ticket_id: str, args: argparse.Namespace) -> bool:
    skip_ids = getattr(args, "manual_skip_ticket_ids", set()) or set()
    return str(ticket_id) in {str(value) for value in skip_ids}


def env_required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"Missing required environment variable: {name}")
    return value


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def request_text(
    opener: urllib.request.OpenerDirector,
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    timeout: int = 60,
) -> tuple[int, dict[str, str], str]:
    request = urllib.request.Request(
        url,
        data=body,
        headers=headers or {},
        method=method,
    )
    try:
        with opener.open(request, timeout=timeout) as response:
            text = response.read().decode("utf-8", errors="replace")
            return response.status, dict(response.headers), text
    except urllib.error.HTTPError as err:
        text = err.read().decode("utf-8", errors="replace")
        return err.code, dict(err.headers), text


def request_json(
    opener: urllib.request.OpenerDirector,
    url: str,
    *,
    method: str = "POST",
    headers: dict[str, str] | None = None,
    payload: Any = None,
    timeout: int = 60,
) -> tuple[int, dict[str, str], Any, str]:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    merged_headers = {"Content-Type": "application/json"}
    merged_headers.update(headers or {})
    status, response_headers, text = request_text(
        opener,
        url,
        method=method,
        headers=merged_headers,
        body=body,
        timeout=timeout,
    )
    try:
        return status, response_headers, json.loads(text), text
    except json.JSONDecodeError:
        return status, response_headers, None, text


def urlencode_body(data: dict[str, str]) -> bytes:
    return urllib.parse.urlencode(data).encode("utf-8")


def make_multipart(
    fields: dict[str, str],
    files: list[dict[str, Any]] | None = None,
) -> tuple[str, bytes]:
    boundary = f"----CodexFormBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8")
        )
        chunks.append(str(value).encode("utf-8"))
        chunks.append(b"\r\n")
    for file_item in files or []:
        field_name = str(file_item.get("field_name") or "attachment_file")
        filename = str(file_item.get("filename") or "attachment")
        content_type = str(file_item.get("content_type") or "application/octet-stream")
        content = file_item.get("content") or b""
        if isinstance(content, str):
            content = content.encode("utf-8")
        safe_filename = filename.replace('"', "")
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(
            (
                f'Content-Disposition: form-data; name="{field_name}"; '
                f'filename="{safe_filename}"\r\n'
                f"Content-Type: {content_type}\r\n\r\n"
            ).encode("utf-8")
        )
        chunks.append(content)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return boundary, b"".join(chunks)


def browser_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-IN,en-GB;q=0.9,en-US;q=0.8,en;q=0.7",
        "Origin": BASE_URL,
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/149.0.0.0 Safari/537.36"
        ),
    }
    headers.update(extra or {})
    return headers


def login_to_portal(opener: urllib.request.OpenerDirector) -> None:
    username = env_required("KAPTURE_USERNAME")
    password = env_required("KAPTURE_PASSWORD")
    headers = {
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Accept-Language": "en-US,en;q=0.9",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "Origin": BASE_URL,
        "Referer": LOGIN_PAGE,
        "User-Agent": browser_headers()["User-Agent"],
        "X-Requested-With": "XMLHttpRequest",
    }
    payload = {
        "username": username,
        "pass": password,
        "session_create_key": "Bae8DJGt76xrgiavA50woBSFbLk1/SkW2ZlJBKOu",
    }
    request_text(opener, LOGIN_PAGE, headers=headers, timeout=30)
    status, _headers, text = request_text(
        opener,
        LOGIN_API,
        method="POST",
        headers=headers,
        body=urlencode_body(payload),
        timeout=30,
    )
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        raise SystemExit(f"Login returned non-JSON HTTP {status}: {text[:500]}")
    if data.get("success") is not True:
        raise SystemExit(f"Login failed: {json.dumps(data, ensure_ascii=False)[:500]}")


def read_ticket_ids(args: argparse.Namespace) -> list[str]:
    ids: list[str] = []
    if args.ticket:
        ids.extend(args.ticket)
    if args.tickets_file:
        path = Path(args.tickets_file)
        for line in path.read_text(encoding="utf-8").splitlines():
            value = line.strip()
            if value and not value.startswith("#"):
                ids.append(value.split(",")[0].strip())
    seen = set()
    unique = []
    for ticket_id in ids:
        if ticket_id not in seen:
            seen.add(ticket_id)
            unique.append(ticket_id)
    return unique


def get_ticket_details(
    opener: urllib.request.OpenerDirector,
    ticket_id: str,
    get_authorization: str,
) -> tuple[dict[str, Any] | None, str]:
    status, _headers, data, raw = request_json(
        opener,
        TICKET_GET_API,
        headers={
            "Authorization": f"Basic {get_authorization}",
            "Accept": "application/json",
        },
        payload={"ticket_ids": ticket_id},
    )
    if status >= 400 or data is None:
        return None, f"get_api_http_{status}: {raw[:300]}"
    if isinstance(data, dict) and data.get("status") == "failed":
        return None, data.get("message", "get_api_failed")
    if not isinstance(data, list) or not data:
        return None, "get_api_empty_response"
    first = data[0]
    if not isinstance(first, dict) or not isinstance(first.get("task_details"), dict):
        return None, f"unexpected_get_api_response: {raw[:300]}"
    return first, ""


def normalized_email_list(value: str) -> list[str]:
    return [item.strip().lower() for item in value.split(",") if item.strip()]


def derive_to_email(task: dict[str, Any]) -> str:
    for key in ("customerEmail", "ticketEmail", "email"):
        value = str(task.get(key) or "").strip()
        if value:
            return value
    return ""


def clean_person_name(value: str) -> str:
    name = " ".join(str(value or "").replace("\u00a0", " ").split())
    if not name or "@" in name:
        return ""
    blocked = {"na", "n/a", "none", "null", "-", "--"}
    if name.strip().lower() in blocked:
        return ""
    return name[:80]


def find_name_value(value: Any) -> str:
    preferred_keys = {
        "customername",
        "customer_name",
        "requestername",
        "requester_name",
        "requestorname",
        "requestor_name",
        "contactname",
        "contact_name",
        "username",
        "user_name",
        "name",
    }
    ignored_fragments = (
        "status",
        "priority",
        "source",
        "group",
        "product",
        "responder",
        "folder",
        "queue",
        "substatus",
        "category",
        "disposition",
    )
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = str(key).replace("-", "_").lower()
            if normalized in preferred_keys and not any(fragment in normalized for fragment in ignored_fragments):
                name = clean_person_name(str(child or ""))
                if name:
                    return name
        for child in value.values():
            name = find_name_value(child)
            if name:
                return name
    elif isinstance(value, list):
        for child in value[:20]:
            name = find_name_value(child)
            if name:
                return name
    return ""


def derive_customer_name(task: dict[str, Any]) -> str:
    name = find_name_value(task)
    if name:
        return name
    return derive_name_from_email(derive_to_email(task))


def derive_name_from_email(email: str) -> str:
    local_part = str(email or "").split("@", 1)[0].strip()
    if not local_part:
        return ""
    blocked = {"no-reply", "noreply", "support", "help", "admin", "info", "team"}
    normalized = local_part.lower().replace("_", ".").replace("-", ".")
    if normalized in blocked or normalized.startswith("no.reply"):
        return ""
    parts = [part for part in normalized.split(".") if part and not part.isdigit()]
    if not parts:
        return ""
    return " ".join(part.capitalize() for part in parts[:3])[:80]


def derive_subject(task: dict[str, Any]) -> str:
    title = str(task.get("title") or "").strip()
    if not title:
        return "Re:Kapture Ticket"
    return title if title.lower().startswith("re:") else f"Re:{title}"


def format_greeting(greeting: str, customer_name: str = "") -> str:
    base = str(greeting or "").strip() or "Hi {name},"
    fallback_name = customer_name or "Team"
    if "{name}" in base:
        return base.replace("{name}", fallback_name)
    if customer_name and base.lower() in {"hi team", "hi team,"}:
        return f"Hi {customer_name},"
    return base


def build_email_content(
    message: str,
    greeting: str,
    message_html: str = "",
    customer_name: str = "",
) -> str:
    escaped_message = (
        message.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\n", "<br />")
    )
    greeting = format_greeting(greeting, customer_name)
    escaped_greeting = greeting.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    body_html = message_html.strip() if message_html.strip() else escaped_message
    return (
        f"<div>{escaped_greeting}</div>"
        "<div><br /></div>"
        f"<div>{body_html}<br /> &nbsp;&nbsp;<br /></div>"
        "<div><br /><p>Regards,<br />Valmo Tech Support<br /></p></div>"
    )


def evaluate_ticket(
    ticket_id: str,
    details: dict[str, Any] | None,
    error: str,
    args: argparse.Namespace,
) -> dict[str, Any]:
    if details is None:
        return {
            "ticket_id": ticket_id,
            "eligible": False,
            "reason": error,
        }

    task = details["task_details"]
    status = str(task.get("status") or "")
    substatus = str(task.get("substatus") or "")
    substatus_key = str(task.get("substatusKey") or "")
    to_email = derive_to_email(task)
    customer_name = derive_customer_name(task)
    valmo_reply_evidence = latest_reply_from_valmo_evidence(task)
    prior_valmo_evidence = prior_valmo_reply_evidence(task)

    reasons = []
    if args.only_pending and status.lower() != "pending":
        reasons.append(f"status_is_{status or 'blank'}")
    if not to_email:
        reasons.append("missing_to_email")
    if args.skip_replied_substatus and (
        substatus.lower() == "replied" or substatus_key.upper() == "RES"
    ):
        reasons.append("substatus_indicates_already_replied")
    if args.skip_replied_substatus and already_sent_by_automation(ticket_id, args):
        reasons.append("already_sent_by_this_automation")
    if args.skip_replied_substatus and manually_marked_already_replied(ticket_id, args):
        reasons.append("manually_marked_already_replied")
    if args.skip_replied_substatus and valmo_reply_evidence:
        reasons.append("latest_reply_looks_from_valmo")
    if args.skip_replied_substatus and prior_valmo_evidence:
        reasons.append("conversation_contains_prior_valmo_reply")
    if any(email in VALMO_EMAILS for email in normalized_email_list(to_email)):
        reasons.append("to_email_is_valmo")

    return {
        "ticket_id": str(task.get("ticketId") or ticket_id),
        "task_id": str(task.get("taskId") or ""),
        "folder_id": str(task.get("folderId") or ""),
        "message_id": str(task.get("lastConversationId") or ""),
        "draft_id": args.draft_id,
        "assigned_to": str(task.get("assignedToId") or ""),
        "creator": str(task.get("creatorId") or ""),
        "customer_id": str(task.get("referenceId") or task.get("customerId") or ""),
        "from_email": args.from_email,
        "to_email": to_email,
        "customer_name": customer_name,
        "cc_email": args.cc_email,
        "bcc_email": "",
        "subject_email": derive_subject(task),
        "status": status,
        "substatus": substatus,
        "substatus_key": substatus_key,
        "last_source": str(task.get("lastSource") or ""),
        "last_conversation_time": str(task.get("lastConvesationTime") or ""),
        "valmo_reply_evidence": valmo_reply_evidence,
        "prior_valmo_reply_evidence": prior_valmo_evidence,
        "url": str(task.get("url") or ""),
        "eligible": not reasons,
        "reason": ";".join(reasons),
    }


def send_reply(
    opener: urllib.request.OpenerDirector,
    row: dict[str, Any],
    message: str,
    greeting: str,
    attachments: list[dict[str, Any]] | None = None,
    message_html: str = "",
) -> tuple[int, str]:
    has_attachments = bool(attachments)
    fields = {
        "task_id": row["task_id"],
        "ticket_id": row["ticket_id"],
        "folder_id": row["folder_id"],
        "message_id": row["message_id"],
        "type": "T",
        "draft_id": row["draft_id"],
        "attachment_file_urls": "",
        "existing_attachment_file_urls": "",
        "existing_attachment_file": "",
        "from_email": row["from_email"],
        "to_email": row["to_email"],
        "cc_email": row["cc_email"],
        "bcc_email": row["bcc_email"],
        "subject_email": row["subject_email"],
        "email_content": build_email_content(message, greeting, message_html, row.get("customer_name", "")),
        "skip_ticket_id_to_prepend_in_body": "false",
    }
    if not has_attachments:
        fields["attachment_file"] = ""
    boundary, body = make_multipart(fields, attachments)
    headers = browser_headers(
        {
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Referer": row.get("url") or f"{BASE_URL}/nui/tickets/detail/{row['task_id']}/{row['ticket_id']}",
            "X-KapTrace-ID": str(uuid.uuid4()),
            "X-Request-Time": str(int(time.time() * 1000)),
            "X-Ticket-Id": row["ticket_id"],
        }
    )
    status, _headers, text = request_text(
        opener,
        SEND_EMAIL_API,
        method="POST",
        headers=headers,
        body=body,
        timeout=60,
    )
    return status, text


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "ticket_id",
        "eligible",
        "reason",
        "status",
        "substatus",
        "substatus_key",
        "task_id",
        "folder_id",
        "message_id",
        "draft_id",
        "assigned_to",
        "creator",
        "customer_id",
        "from_email",
        "to_email",
        "customer_name",
        "cc_email",
        "subject_email",
        "last_source",
        "last_conversation_time",
        "url",
        "send_http_status",
        "send_response",
        "checked_at",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ticket", action="append", help="Ticket ID. Can be repeated.")
    parser.add_argument("--tickets-file", help="Text/CSV file with ticket IDs in the first column.")
    parser.add_argument("--message", required=True, help="Reply message text.")
    parser.add_argument("--greeting", default="Hi Team,")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--output", default="work/kapture_dry_run.csv")
    parser.add_argument("--send", action="store_true")
    parser.add_argument("--only-pending", action="store_true", default=True)
    parser.add_argument(
        "--allow-non-pending",
        action="store_false",
        dest="only_pending",
        help="Disable pending-only validation.",
    )
    parser.add_argument(
        "--skip-replied-substatus",
        action="store_true",
        default=True,
        help="Conservatively skip tickets whose substatus says Replied/RES.",
    )
    parser.add_argument(
        "--allow-replied-substatus",
        action="store_false",
        dest="skip_replied_substatus",
        help="Disable Replied/RES substatus skip.",
    )
    parser.add_argument("--draft-id", default="0")
    parser.add_argument("--from-email", default=FROM_EMAIL)
    parser.add_argument("--cc-email", default="")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    ticket_ids = read_ticket_ids(args)
    if not ticket_ids:
        raise SystemExit("Provide --ticket or --tickets-file")
    ticket_ids = ticket_ids[: args.limit]

    get_authorization = env_required("KAPTURE_TICKET_GET_AUTHORIZATION")
    cookie_jar = CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookie_jar))

    if args.send:
        login_to_portal(opener)
        print("Portal login successful")

    rows: list[dict[str, Any]] = []
    for ticket_id in ticket_ids:
        details, error = get_ticket_details(opener, ticket_id, get_authorization)
        row = evaluate_ticket(ticket_id, details, error, args)
        row["checked_at"] = now_iso()
        row["send_http_status"] = ""
        row["send_response"] = ""
        print(
            f"{row['ticket_id']}: eligible={row['eligible']} "
            f"status={row.get('status', '')} substatus={row.get('substatus', '')} "
            f"reason={row.get('reason', '')}"
        )

        if args.send and row["eligible"]:
            status, text = send_reply(opener, row, args.message, args.greeting)
            row["send_http_status"] = status
            row["send_response"] = text[:500]
            print(f"  send_http_status={status} response={text[:200]}")
            time.sleep(1)
        rows.append(row)

    output_path = Path(args.output)
    write_csv(output_path, rows)
    print(f"Wrote report: {output_path}")
    if not args.send:
        print("Dry run only. Re-run with --send after reviewing the CSV.")


if __name__ == "__main__":
    main()
