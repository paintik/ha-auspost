"""Diagnostics support for Australia Post (AusPost) with strict redaction."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import (
    CONF_PASSWORD,
    CONF_SERVER,
    CONF_SHIP24_API_KEY,
    CONF_SHIP24_WEBHOOK_SECRET,
    CONF_USERNAME,
    CONF_WEBHOOK_ID,
)
from .coordinator import AusPostConfigEntry

TO_REDACT: set[str] = {
    CONF_PASSWORD,
    CONF_USERNAME,
    CONF_SERVER,
    CONF_SHIP24_API_KEY,
    CONF_SHIP24_WEBHOOK_SECRET,
    CONF_WEBHOOK_ID,
    "tracking_number",
    "destination",
    "seen_message_ids",
    "seen_event_ids",
    "ship24_tracker_id",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: AusPostConfigEntry
) -> dict[str, Any]:
    """Return redacted diagnostics for a config entry."""
    coordinator = entry.runtime_data
    parcels = {
        f"parcel_{idx + 1}": async_redact_data(parcel.to_dict(), TO_REDACT)
        for idx, parcel in enumerate(coordinator.data.parcels.values())
    }

    return {
        "entry": {
            "entry_id": entry.entry_id,
            "version": entry.version,
            "domain": entry.domain,
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": async_redact_data(dict(entry.options), TO_REDACT),
        },
        "state": {
            "connected": coordinator.data.connected,
            "ship24_enabled": coordinator.ship24_enabled,
            "webhook_registered": coordinator.webhook_registered,
            "last_update": (
                coordinator.data.last_update.isoformat()
                if coordinator.data.last_update
                else None
            ),
            "parcel_count": len(parcels),
            "parcels": parcels,
        },
    }
