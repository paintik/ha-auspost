"""Constants for the Australia Post (AusPost) integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "auspost"
MANUFACTURER: Final = "Australia Post"

# Config & options keys
CONF_SERVER: Final = "server"
CONF_PORT: Final = "port"
CONF_USERNAME: Final = "username"
CONF_PASSWORD: Final = "password"
CONF_FOLDER: Final = "folder"
CONF_ALLOW_FORWARDED: Final = "allow_forwarded"
CONF_LOOKBACK_DAYS: Final = "lookback_days"
CONF_DELIVERED_RETENTION_DAYS: Final = "delivered_retention_days"
CONF_SHIP24_API_KEY: Final = "ship24_api_key"
CONF_SHIP24_WEBHOOK_ENABLED: Final = "ship24_webhook_enabled"
CONF_SHIP24_WEBHOOK_SECRET: Final = "ship24_webhook_secret"
CONF_SHIP24_POLL_INTERVAL: Final = "ship24_poll_interval"
CONF_WEBHOOK_ID: Final = "webhook_id"

# Defaults & bounds
DEFAULT_PORT: Final = 993
DEFAULT_FOLDER: Final = "INBOX"
DEFAULT_ALLOW_FORWARDED: Final = True
DEFAULT_LOOKBACK_DAYS: Final = 30
MIN_LOOKBACK_DAYS: Final = 0
MAX_LOOKBACK_DAYS: Final = 90
DEFAULT_DELIVERED_RETENTION_DAYS: Final = 7
MIN_DELIVERED_RETENTION_DAYS: Final = 1
MAX_DELIVERED_RETENTION_DAYS: Final = 60
DEFAULT_SHIP24_WEBHOOK_ENABLED: Final = False
DEFAULT_SHIP24_POLL_INTERVAL: Final = 60
MIN_SHIP24_POLL_INTERVAL: Final = 0
MAX_SHIP24_POLL_INTERVAL: Final = 1440

# Ship24 REST API settings
SHIP24_API_BASE_URL: Final = "https://api.ship24.com/public/v1"
SHIP24_COURIER_AUSPOST: Final = "au-post"
SHIP24_REQUEST_TIMEOUT: Final = 30
SHIP24_MIN_POLL_SPACING_SECONDS: Final = 1.0

# IMAP IDLE settings (RFC 2177 recommends refreshing IDLE < 29 min)
IMAP_CONNECT_TIMEOUT: Final = 30
IMAP_IDLE_TIMEOUT_SECONDS: Final = 1500
IMAP_RECONNECT_INITIAL_SECONDS: Final = 5
IMAP_RECONNECT_MAX_SECONDS: Final = 60

# Persistent storage
STORAGE_VERSION: Final = 1
STORAGE_KEY_PREFIX: Final = "auspost"

# Home Assistant event fired on live parcel updates
EVENT_PARCEL_UPDATE: Final = "auspost_parcel_update"

# Canonical parcel status values
STATUS_LABEL_CREATED: Final = "label_created"
STATUS_WEVE_GOT_IT: Final = "weve_got_it"
STATUS_IN_TRANSIT: Final = "in_transit"
STATUS_OUT_FOR_DELIVERY: Final = "out_for_delivery"
STATUS_AWAITING_COLLECTION: Final = "awaiting_collection"
STATUS_ATTEMPTED_DELIVERY: Final = "attempted_delivery"
STATUS_DELAYED: Final = "delayed"
STATUS_DELIVERED: Final = "delivered"
STATUS_UNKNOWN: Final = "unknown"

PARCEL_STATUSES: Final[list[str]] = [
    STATUS_LABEL_CREATED,
    STATUS_WEVE_GOT_IT,
    STATUS_IN_TRANSIT,
    STATUS_OUT_FOR_DELIVERY,
    STATUS_AWAITING_COLLECTION,
    STATUS_ATTEMPTED_DELIVERY,
    STATUS_DELAYED,
    STATUS_DELIVERED,
    STATUS_UNKNOWN,
]

# Trusted Australia Post email domains
AUSPOST_DOMAINS: Final[tuple[str, ...]] = (
    "auspost.com.au",
    "startrack.com.au",
)

# Max history events kept per parcel in attributes
MAX_PARCEL_HISTORY: Final = 30
MAX_SUMMARY_PARCELS: Final = 25
