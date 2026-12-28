"""The Australia Post (AusPost) integration."""

from __future__ import annotations

import logging

from aiohttp import web

from homeassistant.components import webhook
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import CONF_WEBHOOK_ID, DOMAIN
from .coordinator import AusPostConfigEntry, AusPostCoordinator
from .ship24 import verify_ship24_webhook_auth

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR]


async def async_setup_entry(
    hass: HomeAssistant, entry: AusPostConfigEntry
) -> bool:
    """Set up Australia Post from a config entry."""
    # Ensure a stable, cryptographically random webhook_id exists on the entry
    webhook_id = entry.data.get(CONF_WEBHOOK_ID)
    if not webhook_id:
        webhook_id = webhook.async_generate_id()
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_WEBHOOK_ID: webhook_id}
        )

    coordinator = AusPostCoordinator(hass, entry)
    await coordinator.async_load_storage()

    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Register Ship24 webhook endpoint if Ship24 API key or webhook secret is configured
    if coordinator.ship24_webhook_enabled:
        async def _async_handle_ship24_webhook(
            hass: HomeAssistant, hook_id: str, request: web.Request
        ) -> web.Response:
            auth_header = request.headers.get("Authorization")
            if not verify_ship24_webhook_auth(
                auth_header, coordinator.ship24_webhook_secret
            ):
                _LOGGER.warning("Rejected Ship24 webhook with invalid Authorization header")
                return web.Response(status=401, text="Unauthorized")

            try:
                payload = await request.json()
            except Exception:  # noqa: BLE001
                _LOGGER.warning("Rejected Ship24 webhook with non-JSON body")
                return web.Response(status=400, text="Invalid JSON payload")

            updated = await coordinator.async_handle_ship24_webhook(payload)
            return web.json_response({"status": "ok", "updated": updated})

        webhook.async_register(
            hass,
            domain=DOMAIN,
            name=f"{entry.title} Ship24",
            webhook_id=webhook_id,
            handler=_async_handle_ship24_webhook,
            local_only=False,
            allowed_methods=["POST"],
        )
        coordinator.webhook_registered = True
        _LOGGER.debug(
            "Registered Ship24 webhook at %s",
            webhook.async_generate_url(hass, webhook_id),
        )

    # Start the push-based IMAP IDLE listener in the background
    entry.async_create_background_task(
        hass,
        coordinator.async_run_idle_loop(),
        name=f"{DOMAIN}_{entry.entry_id}_idle",
    )

    # Start conditional Ship24 REST polling loop when Ship24 API key is configured
    if coordinator.ship24_enabled:
        entry.async_create_background_task(
            hass,
            coordinator.async_run_ship24_poll_loop(),
            name=f"{DOMAIN}_{entry.entry_id}_ship24",
        )

    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: AusPostConfigEntry
) -> bool:
    """Unload an Australia Post config entry."""
    coordinator = entry.runtime_data
    if coordinator.webhook_registered:
        webhook_id = entry.data.get(CONF_WEBHOOK_ID)
        if webhook_id:
            webhook.async_unregister(hass, webhook_id)
        coordinator.webhook_registered = False

    await coordinator.async_stop()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_update_listener(
    hass: HomeAssistant, entry: AusPostConfigEntry
) -> None:
    """Reload the integration when options change."""
    await hass.config_entries.async_reload(entry.entry_id)
