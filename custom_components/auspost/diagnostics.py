"""Diagnostics support for Australia Post (AusPost) with strict redaction."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_PASSWORD, CONF_SERVER, CONF_USERNAME
from .coordinator import AusPostConfigEntry

TO_REDACT: set[str] = {
    CONF_PASSWORD,
    CONF_USERNAME,
    CONF_SERVER,
    "tracking_number",
    "destination",
    "seen_message_ids",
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
            "options": dict(entry.options),
        },
        "state": {
            "connected": coordinator.data.connected,
            "last_update": (
                coordinator.data.last_update.isoformat()
                if coordinator.data.last_update
                else None
            ),
            "parcel_count": len(parcels),
            "parcels": parcels,
        },
    }
