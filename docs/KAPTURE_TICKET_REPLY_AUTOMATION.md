# Kapture Ticket Reply Automation

This document explains what was built, how it works, which APIs are used, and how to operate the local UI safely.

For a more polished visual version, open:

```text
docs/KAPTURE_TICKET_REPLY_AUTOMATION_VISUAL.html
```

For a ready-to-share PDF, open:

```text
docs/KAPTURE_TICKET_REPLY_AUTOMATION.pdf
```

## Purpose

The tool was created to help the Valmo Tech Support team handle Kapture tickets in bulk after moving from Freshdesk to Kapture.

Current capabilities:

- Search pending Kapture tickets by one or more keywords.
- Download keyword-search results as CSV.
- Generate daily category reports for keywords such as DRS and BTS.
- Dry run selected ticket IDs before sending any reply.
- Send a manually entered reply message to eligible tickets.
- Attach screenshots or files to the reply.
- Optionally move the ticket back to pending or mark it completed after a successful reply.
- Track how many replies were sent and how many tickets were resolved.

The tool does not automatically close every ticket. It only sends replies and performs the status action selected in the UI.

## Project Location

Primary project (git checkout, tracks `origin/main`):

```text
/Users/obulappagari.naveen/Documents/Projects/Automate-Kapture-Ticket-replies
```

Live local service copy:

```text
/Users/obulappagari.naveen/Library/KaptureReplyUI
```

The local UI runs here:

```text
http://127.0.0.1:8765/search.html
http://127.0.0.1:8765/reply.html
```

## Main Files

| File | Purpose |
| --- | --- |
| `kapture_ui_server.py` | Local backend server. Serves the UI and exposes local `/api/...` routes. |
| `kapture_reply_system.py` | Kapture API client. Handles login, ticket fetch, eligibility checks, reply formatting, and send-email calls. |
| `kapture_ui/search.html` | Keyword search and category report page. |
| `kapture_ui/search.js` | Browser logic for keyword search, counts, report generation, and CSV downloads. |
| `kapture_ui/reply.html` | Dry run and send replies page. |
| `kapture_ui/reply.js` | Browser logic for compose, attachments, dry run, send, and tracker display. |
| `kapture_ui/common.js` | Shared UI helpers, config save, API calls, CSV helpers, theme toggle. |
| `kapture_ui/theme.js` | Applies the saved light/dark theme before first paint. Loaded synchronously in `<head>`. |
| `kapture_ui/styles.css` | Design system: theme tokens, layout, cards, tables, buttons. |
| `kapture.env` | Local runtime credentials/tokens. Do not share this file. |
| `kapture.env.example` | Safe placeholder template for required config keys. |
| `kapture_ticket_stats.json` | Local tracker for sent/resolved counts. |

## Configuration Keys

These keys are loaded from `kapture.env` or pasted into the UI Config panel.

| Key | Used For | Required When |
| --- | --- | --- |
| `KAPTURE_USERNAME` | Portal login session for sending replies. | Sending replies. Also used as fallback for ticket pull if pull token is missing. |
| `KAPTURE_PASSWORD` | Portal login password. | Same as username. |
| `KAPTURE_TICKET_GET_AUTHORIZATION` | Basic auth token for fetching one ticket by ticket ID. | Dry run and send replies. |
| `KAPTURE_TICKET_PULL_AUTHORIZATION` | Basic auth token for pulling tickets by date range. | Keyword search, daily count, category report. If missing, the app tries portal-login fallback. |
| `KAPTURE_TICKET_UPDATE_AUTHORIZATION` | Basic auth token for updating ticket status/substatus. | Only required if status action is `Put to Pending` or `Mark Completed`. |

Important: Real credential values should not be pasted into documents or chat messages. Keep them only in local config or a secure secret manager.

## UI Pages

### Keyword Search Page

URL:

```text
http://127.0.0.1:8765/search.html
```

Used for:

- Fetching tickets by date range.
- Searching comma-separated keywords across all returned ticket fields.
- Searching pending tickets by default.
- Switching to all tickets if needed.
- Selecting `Any keyword` or `All keywords`.
- Downloading matched rows as CSV.
- Loading matched ticket IDs into the Send Replies page.
- Running category reports for pending, completed, pending + completed, or all tickets.

Default search start date is June 14 because the pending backlog starts from that date.

### Send Replies Page

URL:

```text
http://127.0.0.1:8765/reply.html
```

Used for:

- Pasting ticket IDs manually.
- Loading matched ticket IDs from the keyword search page.
- Running a dry run.
- Reviewing eligibility before sending.
- Entering the reply message manually.
- Pasting screenshots directly into the message box.
- Uploading screenshots/files as attachments.
- Selecting a post-send status action.
- Tracking replies sent and tickets resolved.

## Reply Flow

The send flow is intentionally conservative:

1. User enters ticket IDs and reply message.
2. User clicks `Run Dry Run`.
3. Backend fetches each ticket by ID.
4. Backend evaluates whether each ticket is eligible.
5. User reviews the result table.
6. User clicks `Send Eligible`.
7. Backend logs in to Kapture portal using username/password.
8. Backend sends reply only for eligible tickets.
9. If the reply succeeds and a status action is selected, backend calls the status update API.
10. Local tracker records sent/resolved counts.

## Eligibility Checks

A ticket is skipped if any of these checks fail:

- Ticket details could not be fetched.
- `Pending only` is enabled and the ticket status is not pending.
- No customer email is available.
- `Skip replied` is enabled and substatus is `Replied` or substatus key is `RES`.
- The customer email is a Valmo support email, to avoid replying to internal/support mailboxes.

These checks are shown in the dry-run result table under `Reason / Response`.

## Greeting and Signature Logic

The UI default greeting is:

```text
Hi {name},
```

If a customer/requester name is detected from the Kapture ticket data, the reply uses that name. If no usable name is found, it falls back to:

```text
Hi Team,
```

The reply signature remains:

```text
Regards,
Valmo Tech Support
```

The agent name field is used for status comments only, not for the email signature.

## Status Actions

After a successful reply, the UI can optionally update the Kapture ticket status.

| UI Option | Status Update Behavior |
| --- | --- |
| `No status change` | Sends reply only. |
| `Put to Pending` | Calls update API using pending substatus key. Default key is `US`. |
| `Mark Completed` | Calls update API using the selected disposition/current-substatus key. Default key is `WOC` (`Waiting On Customer`). |

Discovered Kapture substatus keys:

| UI Label | Key |
| --- | --- |
| Waiting on Customer | `WOC` |
| Resolved | `RS` |
| Closed | `CL` |
| Pending | `PS` |
| Unattended | `US` |
| Customer Replied | `CRS` |
| Replied | `RES` |

Default comments:

```text
Moved to pending by Obulappagari Naveen Kumar.
Resolved by Obulappagari Naveen Kumar.
```

If `Status Comment` is entered, that custom text is sent as the update comment.

Current behavior note: Kapture records this update as a `System` activity because the status update is done through the external update API. We intentionally removed the separate Kapture Notes creation, so the timeline keeps the simpler format:

```text
System
Resolved by Obulappagari Naveen Kumar.
```

## Attachments and Screenshots

There are two attachment paths:

- Paste screenshots directly into the reply editor.
- Select files using `Attachments / Screenshots`.

Limits implemented in the backend:

- Maximum 5 files.
- Maximum total attachment size is 8 MB.

Attachments are sent as multipart form-data using Kapture's send-email API.

## External Kapture APIs Used

Base URL:

```text
https://meeshovalmotech.int.kapturecrm.com
```

### 1. Login Page

```text
GET /nui/login
```

Purpose:

- Opens/initializes the Kapture portal session before login.
- Allows the cookie jar to receive initial portal cookies.

Used by:

- `login_to_portal()` in `kapture_reply_system.py`.

### 2. Portal Login API

```text
POST /api/version3/employee/kapture-employee-login.html?_uri=<encoded login URL>
```

Purpose:

- Logs in using Kapture username and password.
- Creates the authenticated portal session required for sending replies through the portal API.

Payload fields:

| Field | Meaning |
| --- | --- |
| `username` | Kapture username. |
| `pass` | Kapture password. |
| `session_create_key` | Static key observed from Kapture portal login flow. |

Used by:

- Reply sending.
- Pull-token fallback for search/report if Kapture accepts portal-session auth.

### 3. Get Ticket By Ticket ID

```text
POST /search-ticket-by-ticket-id.html/v.2.0
```

Purpose:

- Fetches full details for a specific Kapture ticket ID.
- Used during dry run to build the send-email payload safely.

Authentication:

```text
Authorization: Basic <KAPTURE_TICKET_GET_AUTHORIZATION>
```

Payload:

```json
{
  "ticket_ids": "4781001540055"
}
```

Important fields extracted:

| Field | Used For |
| --- | --- |
| `ticketId` | Ticket identifier. |
| `taskId` | Required by send-email API. |
| `folderId` | Required by send-email API. |
| `lastConversationId` | Used as message ID. |
| `customerEmail` / `ticketEmail` / `email` | Reply recipient. |
| `customerName` / requester/contact/name fields | Greeting name. |
| `status` | Pending-only validation. |
| `substatus`, `substatusKey` | Skip already replied tickets. |
| `taskTitle` / `title` | Reply subject fallback. |
| `url` | Referer for portal-style calls. |

### 4. Pull Tickets By Date Range

```text
POST /select-ticket-between-start-and-end-dates.html/v.2.0
```

Purpose:

- Fetches many tickets by date range, status, limit, and offset.
- Used for keyword search, daily count, and category report.

Authentication:

Preferred:

```text
Authorization: Basic <KAPTURE_TICKET_PULL_AUTHORIZATION>
```

Fallback:

- Portal login session using `KAPTURE_USERNAME` and `KAPTURE_PASSWORD`.
- Some Kapture setups may reject the fallback and require the pull token.

Payload shape:

```json
[
  {
    "start_date": "2026-06-14",
    "end_date": "2026-06-14",
    "limit": "500",
    "offset": "0",
    "phone": "",
    "status": "P",
    "fd_ticket_detail": [{}],
    "fd_custom_ticket_detail": [{}],
    "valmo_tech_support": [{}]
  }
]
```

Status values used:

| Value | Meaning |
| --- | --- |
| `P` | Pending tickets. |
| `C` | Completed tickets. |
| empty string | All tickets. |

Implementation details:

- Page size is capped at 500.
- Search/report date ranges are capped at 32 days per run.
- Pagination continues until Kapture returns fewer tickets than the page limit.

### 5. Send Email Reply

```text
POST /api/version3/ticket/send-email
```

Purpose:

- Sends the actual customer-facing reply in the Kapture ticket.

Authentication:

- Uses portal login session cookies from `KAPTURE_USERNAME` and `KAPTURE_PASSWORD`.
- Sends browser-like headers including `Origin`, `Referer`, `X-KapTrace-ID`, `X-Request-Time`, and `X-Ticket-Id`.

Content type:

```text
multipart/form-data
```

Important form fields:

| Field | Meaning |
| --- | --- |
| `task_id` | Kapture task ID. |
| `ticket_id` | Kapture ticket ID. |
| `folder_id` | Ticket folder ID. |
| `message_id` | Last conversation/message ID. |
| `type` | Set to `T`. |
| `draft_id` | Draft ID, defaults to `0` in this implementation. |
| `from_email` | Defaults to `tech-support@valmo.in`. |
| `to_email` | Customer email from ticket details. |
| `cc_email` | Optional CC. |
| `bcc_email` | Blank by default. |
| `subject_email` | Existing ticket subject, prefixed with `Re:` when needed. |
| `email_content` | Final HTML reply body with greeting, message, and signature. |
| `attachment_file` | Optional uploaded file/screenshot payload. |
| `skip_ticket_id_to_prepend_in_body` | Sent as `false`. |

### 6. Update Ticket From Other Source

```text
POST /update-ticket-from-other-source.html/v.2.0
```

Purpose:

- Updates the ticket after the reply is sent.
- Used to move the ticket to pending or completed.

Authentication:

```text
Authorization: Basic <KAPTURE_TICKET_UPDATE_AUTHORIZATION>
```

Payload:

```json
[
  {
    "comment": "Resolved by Obulappagari Naveen Kumar.",
    "ticket_id": "4781001540055",
    "callback_time": "",
    "sub_status": "WOC",
    "queue": "",
    "disposition": "Valmo Tech Support"
  }
]
```

Current default substatus keys:

| Action | Default Key |
| --- | --- |
| Put to Pending | `US` |
| Mark Completed | selected in UI; default `WOC` (`Waiting On Customer`) |

## Kapture API Not Currently Used

The Kapture portal also has:

```text
POST /api/version3/ticket/add-note
```

This was tested conceptually to create a real Kapture note card. It was removed from the send flow because the desired behavior is the simpler system status activity:

```text
System
Resolved by Obulappagari Naveen Kumar.
```

## Local Backend APIs

These are internal APIs exposed only by the local Python server.

| Local Endpoint | Method | Purpose |
| --- | --- | --- |
| `/api/env` | GET | Returns whether required config keys are currently loaded. Does not return secret values. |
| `/api/stats` | GET | Returns sent/resolved tracker summary. |
| `/api/config` | POST | Saves pasted config values into the running server process. |
| `/api/dry-run` | POST | Fetches ticket details and evaluates eligibility without sending. |
| `/api/send` | POST | Runs dry run again, sends replies for eligible rows, optionally updates status, updates tracker. |
| `/api/count` | POST | Counts tickets for one date and status filter. |
| `/api/search` | POST | Pulls tickets by date range and filters by keywords. |
| `/api/category-report` | POST | Generates daily category counts for selected statuses and keywords. |
| `/api/aged-pending` | POST | Lists pending tickets older than N days whose substatus key is still in the allowed set (default `US,PS`). |
| `/api/ocr-test` | POST | Runs Tesseract over one uploaded screenshot and reports keyword/pattern matches. Requires `tesseract` on PATH. |
| `/api/stats/reset` | POST | Clears the local tracker file. |

### Request Requirements

Every `POST` above must satisfy all three checks or the server answers `403`:

| Check | Rule |
| --- | --- |
| Client address | Must be loopback. The server also refuses to start on a non-loopback `--host`. |
| `Origin` header | Must be absent, or point at a loopback host. |
| `X-Kapture-UI` header | Must be present. `common.js` sends `X-Kapture-UI: 1` on every POST. |

The header is the important one. A browser cannot attach a custom header to a
cross-origin request without a CORS preflight, and `OPTIONS` always returns `405`
with no CORS headers, so a preflight can never succeed. That closes the hole where
any other page open in the same browser could have driven `/api/send` using the
credentials this server already holds in memory.

Request bodies are capped at 64 MB. Unhandled exceptions log the traceback to the
server terminal and return only a generic message to the browser.

If you call these endpoints yourself, for example with `curl`, include the header:

```bash
curl -X POST http://127.0.0.1:8765/api/dry-run \
  -H 'Content-Type: application/json' \
  -H 'X-Kapture-UI: 1' \
  -d '{"ticket_ids": "4781001540055", "limit": 1}'
```

## Keyword Search Logic

Keyword search:

- Accepts comma-separated keywords.
- Lowercases keywords and ticket text before matching.
- Flattens all returned Kapture ticket fields recursively.
- Supports `Any keyword` and `All keywords`.
- Returns matched ticket ID, task ID, folder ID, status, substatus, title, customer email, date, matched keywords, and matched fields.
- Can export results as CSV.
- Can pass matched ticket IDs to the Send Replies page.

## Category Report Logic

Category report:

- Accepts comma-separated categories such as `DRS,BTS`.
- Scans tickets day by day.
- Supports pending, completed, pending + completed, and all statuses.
- Counts a category when the category keyword appears anywhere in the flattened ticket data.
- Produces daily rows with date, status, category, and count.
- Can export report rows as CSV.

The report date range is limited to 32 days to avoid very large Kapture pulls in one request.

## Resolution Tracker

Tracker file:

```text
kapture_ticket_stats.json
```

Tracks:

- Total unique tickets replied to.
- Total unique tickets marked completed.
- Replies sent today.
- Tickets resolved today.
- Recent send runs.

What counts as resolved:

- Status action must be `Mark Completed`.
- Kapture update API response must be HTTP 2xx.

The tracker is local only. It is not pulled from Kapture and can be reset from the UI.

## Safety Controls

Implemented safety controls:

- Dry run is required before reviewing send eligibility.
- Send only applies to eligible rows.
- Pending-only validation is enabled by default.
- Already replied tickets are skipped by default.
- Internal Valmo recipient emails are skipped.
- Send action shows browser confirmation before sending.
- Attachment count and size are limited.
- Search/report ranges are capped at 32 days.
- Config panel hides token/password values.
- Bulk sends are paced one second apart so Kapture does not see a burst.
- Mutating endpoints reject anything that is not this UI on this machine. See
  [Request Requirements](#request-requirements).
- Send and Dry Run buttons lock while a run is in flight, so a second click cannot
  start an overlapping send.
- Responses carry `nosniff`, `X-Frame-Options: DENY`, and a `script-src 'self'` CSP.

Recommended operating process:

1. Run keyword search or paste ticket IDs manually.
2. Run dry run.
3. Review skipped and eligible rows.
4. Send to a small sample first.
5. Confirm result in Kapture.
6. Increase limit gradually for bulk sends.
7. Download CSV/report when needed for audit.

## Known Limitations

- This is a local automation tool, not an official Kapture product integration.
- Kapture API response shapes may change because some endpoints were discovered from browser Network calls.
- Status updates appear as `System` activity in Kapture because they use the external update API.
- The tool depends on valid Kapture tokens and/or portal login credentials.
- Pull-token fallback through portal login may not work in all Kapture environments.
- The tracker is local and may not match Kapture if tickets are changed manually elsewhere.
- The current bulk limit in the reply UI is capped at 300 ticket IDs per send run.

## Current Final Behavior

For a normal completed-ticket send:

1. Customer receives the reply email with the selected message and `Valmo Tech Support` signature.
2. Kapture ticket is updated to completed with substatus key `WOC` (`Waiting On Customer`).
3. Kapture timeline shows the status update as a `System` activity with the configured comment, for example:

```text
System
Resolved by Obulappagari Naveen Kumar.
```

No separate green Kapture Notes card is created by the current flow.
