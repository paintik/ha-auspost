# Australia Post (`ha-auspost`) for Home Assistant

Event-driven Home Assistant custom integration that monitors an IMAP mailbox in real time using **IMAP IDLE** (RFC 2177) for Australia Post parcel notifications, and optionally pairs with the **Ship24 REST API & Webhooks** (`au-post`) to deliver granular facility-by-facility scan updates and per-stage notifications.

## Features

- **Real-time IMAP IDLE push**: Persistent `aioimaplib` connection (`cloud_push`) wakes immediately when Australia Post emails arrive, pre-filtering via header-only peeks (`BODY.PEEK`) without ever marking emails as read.
- **Optional Ship24 REST API + Webhook integration (Australia Post `au-post`)**:
  - Automatically registers active tracking numbers discovered via IMAP with Ship24.
  - **Real-time Ship24 Webhook** (`/api/webhook/<id>`) with constant-time `Authorization: Bearer <secret>` verification for instant facility scan updates.
  - **Conditional REST polling** (default: every 60 minutes, configurable, or `0` for webhook-only) that **only polls while active (non-delivered) parcels exist** — zero API calls when no parcels are in progress, and stops polling each parcel once delivered.
  - Fires `auspost_parcel_update` for **every new scan stage** (e.g., sorting facility, in transit, local processing, onboard for delivery, delivered) with `event_description` and `location`, deduplicated by Ship24 `eventId`.
- **Mailbox-friendly & persistent**:
  - Works with both **direct** AusPost emails (`@notifications.auspost.com.au`) and **redirected/forwarded** emails.
  - One-time startup lookback (default 30 days) persisted via HA `.storage` across restarts.
  - Auto-prunes delivered parcels after a configurable retention period (default 7 days).
- **Clean HA entities & brand assets**:
  - Local Australia Post brand icons & logos (`custom_components/auspost/brand/`, light & dark mode) for Home Assistant 2026.3+.
  - Summary sensors: `Active parcels`, `Out for delivery`, `Awaiting collection`, `Delivered today`, and `Last update` (diagnostic).
  - Dynamic per-parcel `ENUM` sensors (`Label created`, `We've got it`, `In transit`, `Out for delivery`, `Awaiting collection`, `Attempted delivery`, `Delayed`, `Delivered`) with sender, destination, expected delivery, `last_event`, `last_location`, `courier`, and scan `history`.
- **Secure credentials**: Masked IMAP and Ship24 inputs stored in HA config storage, automatic **Reauth Flow** on IMAP auth errors, **Reconfigure Flow**, and redacted diagnostics.

## Installation (HACS)

1. In Home Assistant, open **HACS → ⋮ → Custom repositories**.
2. Add `https://github.com/paintik/ha-auspost` with category **Integration**.
3. Install **Australia Post (AusPost)** and restart Home Assistant.

## Configuration

1. Go to **Settings → Devices & Services → + Add Integration** → search **Australia Post (AusPost)**.
2. Enter your IMAP details:
   - **IMAP server**: e.g. `imap.gmail.com`, `imap.mail.me.com`, `imap.fastmail.com`
   - **Port**: `993` (SSL/TLS)
   - **Username & Password**: For Gmail / iCloud, use an **App Password**.
   - **Folder**: `INBOX` (or a dedicated label/folder where AusPost emails are filtered).
3. Click **Configure** on the integration card to adjust IMAP options and optionally enable **Ship24**:
   - **Ship24 API key**: Your Ship24 API key (used to register active parcels and poll Ship24 REST API).
   - **Ship24 Webhook secret**: Your Ship24 webhook secret (verified via `Authorization: Bearer <secret>`).
   - **Ship24 REST poll interval**: Poll interval in minutes while active parcels exist (default `60`; set to `0` for webhook-only).
   - Copy the **Ship24 Webhook URL** displayed at the top of the options form into your Ship24 dashboard webhook settings (requires Home Assistant to be reachable externally, e.g. via Nabu Casa or a reverse proxy).

## Example Automation (Notify on Every Stage of the Journey)

```yaml
alias: AusPost parcel stage notification
trigger:
  - platform: event
    event_type: auspost_parcel_update
action:
  - service: notify.mobile_app_your_phone
    data:
      title: "AusPost: {{ trigger.event.data.event_description or trigger.event.data.headline or trigger.event.data.status }}"
      message: >-
        {{ trigger.event.data.sender or 'Your parcel' }}
        ({{ trigger.event.data.tracking_number }})
        {% if trigger.event.data.location %}
        — {{ trigger.event.data.location }}
        {% endif %}
        {% if trigger.event.data.expected_delivery %}
        (Expected: {{ trigger.event.data.expected_delivery }})
        {% endif %}
```

## Running Tests

```bash
python3 -m unittest discover -s tests -v
# or
pytest -v
```
