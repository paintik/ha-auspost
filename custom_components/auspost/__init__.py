"""The Australia Post (AusPost) integration."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .coordinator import AusPostConfigEntry, AusPostCoordinator

PLATFORMS: list[Platform] = [Platform.SENSOR]


async def async_setup_entry(
    hass: HomeAssistant, entry: AusPostConfigEntry
) -> bool:
    """Set up Australia Post from a config entry."""
    coordinator = AusPostCoordinator(hass, entry)
    await coordinator.async_load_storage()

    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Start the push-based IMAP IDLE listener in the background
    entry.async_create_background_task(
        hass,
        coordinator.async_run_idle_loop(),
        name=f"{DOMAIN}_{entry.entry_id}_idle",
    )
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: AusPostConfigEntry
) -> bool:
    """Unload an Australia Post config entry."""
    await entry.runtime_data.async_stop()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_update_listener(
    hass: HomeAssistant, entry: AusPostConfigEntry
) -> None:
    """Reload the integration when options change."""
    await hass.config_entries.async_reload(entry.entry_id)
