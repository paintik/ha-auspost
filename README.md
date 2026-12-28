# Australia Post (`ha-auspost`) for Home Assistant

Event-driven Home Assistant custom integration that monitors an IMAP mailbox in real time using **IMAP IDLE** (RFC 2177) for Australia Post parcel notifications and exposes parcel statuses as Home Assistant entities and events.

## Features

- **Real-time push (no fixed polling)**: Uses a persistent `aioimaplib` **IMAP IDLE** connection (`cloud_push`), waking immediately when new mail arrives.
- **Mailbox-friendly & efficient**:
  - Pre-filters each newly arrived email using lightweight header-only peeks (`BODY.PEEK[HEADER.FIELDS ...]`) before downloading full bodies.
  - Never marks your emails as read.
  - Works with both **direct** AusPost emails (`@notifications.auspost.com.au`) and **redirected/forwarded** emails sent to a dedicated mailbox.
  - Rejects non-AusPost emails and AusPost promotional emails without tracking numbers.
- **Persistent state + startup lookback**:
  - One-time lookback scan on initial setup (default 30 days) to seed active parcels, persisted via HA `.storage` across restarts.
  - Catches up any missed UIDs automatically after restarts or brief network drops.
- **Clean HA entities & events**:
  - Summary sensors: `Active parcels`, `Out for delivery`, `Awaiting collection`, `Delivered today`, and `Last update` (diagnostic).
  - Dynamic per-parcel `ENUM` sensors (`Label created`, `We've got it`, `In transit`, `Out for delivery`, `Awaiting collection`, `Attempted delivery`, `Delayed`, `Delivered`) with sender, destination, expected delivery, and transition history as attributes.
  - Fires `auspost_parcel_update` on the Home Assistant event bus for live parcel changes.
  - Auto-prunes delivered parcels after a configurable retention period (default 7 days).
- **Secure credentials**: Masked password input stored in HA config storage, automatic **Reauth Flow** on IMAP auth errors, **Reconfigure Flow**, and redacted diagnostics.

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
3. Use **Configure** on the integration card to adjust:
   - **Accept redirected/forwarded AusPost emails** (default: enabled)
   - **Initial lookback scan window** (default: `30` days)
   - **Keep delivered parcels for** (default: `7` days)

## Example Automation (Instant Delivery Notification)

```yaml
alias: AusPost parcel notification
trigger:
  - platform: event
    event_type: auspost_parcel_update
action:
  - service: notify.mobile_app_your_phone
    data:
      title: "AusPost: {{ trigger.event.data.headline or trigger.event.data.status }}"
      message: >-
        {{ trigger.event.data.sender or 'Your parcel' }}
        ({{ trigger.event.data.tracking_number }})
        {% if trigger.event.data.expected_delivery %}
        — Expected: {{ trigger.event.data.expected_delivery }}
        {% endif %}
```

## Running Tests

```bash
python3 -m unittest discover -s tests -v
# or
pytest -v
```
