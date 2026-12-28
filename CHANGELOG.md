# Changelog

## v0.2.1

- Added explicit **Enable Ship24 webhook endpoint** toggle (off by default) so the HA webhook is only registered when opted in — leaving REST-only polling completely private for LAN/Tailscale setups.
- Displayed the exact **Webhook path** (`/api/webhook/<id>`) in the options dialog alongside the full webhook URL for Tailscale Funnel / reverse proxy setups.
- Documented **Tailscale Funnel** single-path webhook configuration and REST-only setup in `README.md`.

---
*Disclaimer: This project is not affiliated with, endorsed by, or associated with Australia Post or Ship24.*  
*Notice: AI tools were used to assist in the development of this project.*

## v0.2.0

- Added optional **Ship24 REST API** integration (`au-post`) to retrieve granular facility-by-facility scan details for active parcels discovered via IMAP.
- Added **Ship24 Webhook** support (`/api/webhook/<id>`) with constant-time `Authorization: Bearer` secret verification and a copy-pasteable webhook URL in the integration's **Configure** dialog.
- Added **conditional REST polling** (default 60 minutes, or `0` for webhook-only) that makes zero API calls when no active parcels exist and stops polling each parcel once delivered.
- Fired `auspost_parcel_update` for every new scan stage (with `event_description` and `location`), deduplicated by Ship24 `eventId`.
- Added local **Australia Post brand icons & logos** (`icon.png`, `logo.png`, `dark_logo.png`, and `@2x` variants) for Home Assistant 2026.3+.
- Exposed `last_event`, `last_location`, `courier`, and `ship24_tracker_id` attributes on parcel sensors and redacted all Ship24 secrets/IDs in diagnostics.
- Tidied `README.md` with the Australia Post logo, an unofficial/non-affiliation disclaimer, and updated automation examples.

---
*Disclaimer: This project is not affiliated with, endorsed by, or associated with Australia Post or Ship24.*  
*Notice: AI tools were used to assist in the development of this project.*

## v0.1.0

- Initial release of `ha-auspost` with real-time IMAP IDLE parcel monitoring, summary & per-parcel sensors, config/reauth/reconfigure flows, and redacted diagnostics.
