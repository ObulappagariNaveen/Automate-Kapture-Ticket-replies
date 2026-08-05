# Automate Kapture Ticket Replies

Local UI for searching Kapture tickets by keyword, dry-running reply eligibility, and sending controlled ticket replies.

## Documentation

Read the full implementation and API document here:

- [Downloadable PDF](docs/KAPTURE_TICKET_REPLY_AUTOMATION.pdf)
- [Colorful visual document](docs/KAPTURE_TICKET_REPLY_AUTOMATION_VISUAL.html)
- [Kapture Ticket Reply Automation](docs/KAPTURE_TICKET_REPLY_AUTOMATION.md)

## Run

```bash
python3 kapture_ui_server.py --host 127.0.0.1 --port 8765
```

Open:

- Keyword Search: http://127.0.0.1:8765/search.html
- Send Replies: http://127.0.0.1:8765/reply.html

The UI follows your system light/dark setting, and the **Switch theme** button in the
sidebar overrides it per browser.

To push this checkout to the launchd service that serves port 8765:

```bash
./sync_live_runtime.sh
```

## Security

The server binds loopback only and refuses to start on any other host, because the
running process holds your Kapture credentials in memory.

Every mutating `POST` must carry an `X-Kapture-UI` header, must come from a loopback
client, and must not carry a foreign `Origin`. The UI sends this automatically. This
stops any other page open in your browser from silently driving `/api/send` with the
credentials the server already holds. If you call the API by hand, add
`-H 'X-Kapture-UI: 1'`.

## Config

Use the Config panel in the UI to paste the Kapture tokens, username, and password for the current server session.

Keep real credentials out of source files. `kapture.env.example` is only a placeholder template.

`KAPTURE_TICKET_PULL_AUTHORIZATION` is the Basic authorization value used by Kapture's ticket pull endpoint. You can get it from Kapture/API team credentials or from the browser Network tab on the `select-ticket-between-start-and-end-dates.html/v.2.0` request.

If the pull token is blank, the server will try to log in with `KAPTURE_USERNAME` and `KAPTURE_PASSWORD` and call the pull endpoint using the portal session. Some Kapture API setups still require the pull token; in that case the fallback response will say the pull request was rejected.

## Resolution Tracker

The Send Replies page tracks:

- replies sent today
- tickets marked completed today
- total unique replies sent
- total unique tickets marked completed

The tracker is stored locally in `kapture_ticket_stats.json`, which is ignored by git/source control.
