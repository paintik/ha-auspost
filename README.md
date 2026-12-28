<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/paintik/ha-auspost/main/custom_components/auspost/brand/dark_logo.png" />
    <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/paintik/ha-auspost/main/custom_components/auspost/brand/logo.png" />
    <img alt="Australia Post" src="https://raw.githubusercontent.com/paintik/ha-auspost/main/custom_components/auspost/brand/logo.png" width="320" />
  </picture>
</p>

<h1 align="center">Australia Post (<code>ha-auspost</code>) for Home Assistant</h1>

<p align="center">
  Event-driven Home Assistant integration for tracking Australia Post parcels via real-time <strong>IMAP IDLE</strong> email push and optional <strong>Ship24 REST API &amp; Webhooks</strong> for granular facility-by-facility scan updates.
</p>

<p align="center">
  <a href="https://github.com/paintik/ha-auspost/actions/workflows/validate.yml">
    <img src="https://github.com/paintik/ha-auspost/actions/workflows/validate.yml/badge.svg" alt="Validate" />
  </a>
  <a href="https://github.com/paintik/ha-auspost/releases">
    <img src="https://img.shields.io/github/v/release/paintik/ha-auspost" alt="Latest Release" />
  </a>
  <a href="https://github.com/paintik/ha-auspost/blob/main/LICENSE">
    <img src="https://img.shields.io/github/license/paintik/ha-auspost" alt="License" />
  </a>
</p>

---

## Features

- **Real-time IMAP IDLE push**: Maintains a persistent `aioimaplib` connection (`cloud_push`) that wakes instantly when Australia Post emails arrive, pre-filtering via header-only peeks (`BODY.PEEK`) without ever marking emails as read.
- **Optional Ship24 REST API & Webhooks (`au-post`)**:
  - Automatically registers active Australia Post tracking numbers discovered via IMAP with Ship24.
  - **Real-time Webhook** (`/api/webhook/<id>`) with constant-time `Authorization: Bearer <secret>` verification for instant facility scan updates.
  - **Conditional REST polling** (default: every 60 minutes, or `0` for webhook-only) that **only polls while active (non-delivered) parcels exist** — zero API calls when idle, and stops polling each parcel once delivered.
  - Fires `auspost_parcel_update` for **every new scan stage** (sorting facilities, in transit, local processing, onboard for delivery, delivered) with `event_description` and `location`, deduplicated by `eventId`.
- **Direct & forwarded email support**: Works with direct `@notifications.auspost.com.au` emails or forwarded emails in a dedicated mailbox/folder, filtering out non-tracking promotional emails.
- **Persistent state & auto-pruning**: One-time startup lookback (default 30 days) saved to HA `.storage` across restarts, with configurable delivered-parcel retention (default 7 days).
- **Native Home Assistant experience**:
  - Local Australia Post brand icons & logos (light & dark mode) for Home Assistant 2026.3+.
  - Masked credential storage, automatic **Reauth Flow**, **Reconfigure Flow**, and redacted diagnostics.

## Entities & Events

| Entity / Event | Description |
| --- | --- |
| `sensor.auspost_*_active_parcels` | Count of in-progress parcels (attributes include parcel list with status, `last_event`, `last_location`, and ETA) |
| `sensor.auspost_*_out_for_delivery` | Count of parcels currently out for delivery |
| `sensor.auspost_*_awaiting_collection` | Count of parcels ready for pickup / awaiting collection |
| `sensor.auspost_*_delivered_today` | Count of parcels delivered today |
| `sensor.auspost_*_last_update` | Diagnostic timestamp of the most recent parcel update |
| Dynamic per-parcel `ENUM` sensors | One sensor per tracked parcel (`label_created`, `weve_got_it`, `in_transit`, `out_for_delivery`, `awaiting_collection`, `attempted_delivery`, `delayed`, `delivered`) with sender, destination, expected delivery, `last_event`, `last_location`, `courier`, and scan `history` |
| `auspost_parcel_update` event | Fired on the HA event bus for live status transitions and every new Ship24 scan stage |

## Installation (HACS)

1. In Home Assistant, open **HACS → ⋮ → Custom repositories**.
2. Add `https://github.com/paintik/ha-auspost` with category **Integration**.
3. Install **Australia Post (AusPost)** and restart Home Assistant.

## Configuration

### 1. IMAP Mailbox Setup

1. Go to **Settings → Devices & Services → + Add Integration** → search **Australia Post (AusPost)**.
2. Enter your IMAP details:
   - **IMAP server**: e.g. `imap.gmail.com`, `imap.mail.me.com`, `imap.fastmail.com`
   - **Port**: `993` (SSL/TLS)
   - **Username & Password**: For Gmail / iCloud, use an **App Password**.
   - **Folder**: `INBOX` (or a dedicated label/folder where AusPost emails are filtered).

### 2. Optional Ship24 Setup (Granular Scan Updates)

Open **Configure** on the integration card to enable Ship24:

- **REST Polling Only (No Public URL Needed — e.g. Tailscale / LAN-only):**
  1. Enter your **Ship24 API key**.
  2. Leave **Enable Ship24 webhook endpoint** unchecked.
  3. Set **Ship24 REST poll interval** in minutes (default `60`). Outbound polling runs only while active parcels exist and makes zero API calls when idle.

- **Instant Webhooks (Public URL or Tailscale Funnel):**
  1. Enter your **Ship24 API key**, enable **Enable Ship24 webhook endpoint**, and set your **Ship24 Webhook secret** (enforces `Authorization: Bearer <secret>`).
  2. *(Optional)* Set **Ship24 REST poll interval** to `0` for webhook-only, or keep `60` as a fallback.
  3. Copy the **Ship24 Webhook URL** (or **Webhook path** `/api/webhook/<id>`) shown at the top of the options dialog into your Ship24 dashboard webhook settings.
  4. **Using Tailscale?** You can expose **only** the single webhook path via **Tailscale Funnel** while keeping the rest of Home Assistant private on your tailnet:
     ```bash
     tailscale funnel --bg --set-path /api/webhook/<your_webhook_id> http://127.0.0.1:8123/api/webhook/<your_webhook_id>
     ```
     Then paste `https://<your-node>.<tailnet>.ts.net/api/webhook/<your_webhook_id>` into Ship24's webhook URL field.

## Example Automation (Stage Notifications)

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

## Development & Tests

```bash
python3 -m unittest discover -s tests -v
# or
pytest -v
```

---

## Disclaimer

This is an independent, unofficial community project and is **not affiliated with, endorsed by, sponsored by, or associated with Australia Post (Australian Postal Corporation) or Ship24**. All product names, logos, and trademarks are the property of their respective owners.

*Notice: AI tools were used to assist in the development of this project.*
