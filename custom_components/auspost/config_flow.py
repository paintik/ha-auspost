"""Config, reauth, reconfigure, and options flows for Australia Post (AusPost)."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_ALLOW_FORWARDED,
    CONF_DELIVERED_RETENTION_DAYS,
    CONF_FOLDER,
    CONF_LOOKBACK_DAYS,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_SERVER,
    CONF_USERNAME,
    DEFAULT_ALLOW_FORWARDED,
    DEFAULT_DELIVERED_RETENTION_DAYS,
    DEFAULT_FOLDER,
    DEFAULT_LOOKBACK_DAYS,
    DEFAULT_PORT,
    DOMAIN,
    MAX_DELIVERED_RETENTION_DAYS,
    MAX_LOOKBACK_DAYS,
    MIN_DELIVERED_RETENTION_DAYS,
    MIN_LOOKBACK_DAYS,
)
from .coordinator import AusPostConfigEntry
from .imap_client import (
    AusPostAuthError,
    AusPostFolderError,
    AusPostImapError,
    async_validate_imap_connection,
)

_LOGGER = logging.getLogger(__name__)

_PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
_TEXT_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT))
_PORT_SELECTOR = NumberSelector(
    NumberSelectorConfig(min=1, max=65535, step=1, mode=NumberSelectorMode.BOX)
)


def _make_unique_id(server: str, port: int, username: str, folder: str) -> str:
    return f"{server.lower()}:{port}:{username.lower()}:{folder}"


def _map_imap_error(err: Exception) -> dict[str, str]:
    if isinstance(err, AusPostAuthError):
        return {"base": "invalid_auth"}
    if isinstance(err, AusPostFolderError):
        return {CONF_FOLDER: "invalid_folder"}
    if isinstance(err, (AusPostImapError, OSError, TimeoutError)):
        return {"base": "cannot_connect"}
    _LOGGER.exception("Unexpected error validating AusPost IMAP settings")
    return {"base": "unknown"}


class AusPostConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Australia Post (AusPost)."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: AusPostConfigEntry,
    ) -> AusPostOptionsFlow:
        """Return the options flow handler."""
        return AusPostOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle initial mailbox configuration."""
        errors: dict[str, str] = {}

        if user_input is not None:
            server = user_input[CONF_SERVER].strip()
            port = int(user_input[CONF_PORT])
            username = user_input[CONF_USERNAME].strip()
            password = user_input[CONF_PASSWORD]
            folder = user_input[CONF_FOLDER].strip() or DEFAULT_FOLDER

            unique_id = _make_unique_id(server, port, username, folder)
            await self.async_set_unique_id(unique_id)
            self._abort_if_unique_id_configured()

            try:
                await async_validate_imap_connection(
                    server, port, username, password, folder
                )
            except Exception as err:  # noqa: BLE001
                errors = _map_imap_error(err)
            else:
                return self.async_create_entry(
                    title=f"AusPost ({username})",
                    data={
                        CONF_SERVER: server,
                        CONF_PORT: port,
                        CONF_USERNAME: username,
                        CONF_PASSWORD: password,
                        CONF_FOLDER: folder,
                    },
                )

        defaults = user_input or {}
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SERVER, default=defaults.get(CONF_SERVER, "imap.gmail.com")
                ): _TEXT_SELECTOR,
                vol.Required(
                    CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT)
                ): _PORT_SELECTOR,
                vol.Required(
                    CONF_USERNAME, default=defaults.get(CONF_USERNAME, "")
                ): _TEXT_SELECTOR,
                vol.Required(CONF_PASSWORD): _PASSWORD_SELECTOR,
                vol.Required(
                    CONF_FOLDER, default=defaults.get(CONF_FOLDER, DEFAULT_FOLDER)
                ): _TEXT_SELECTOR,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Initiate re-authentication when IMAP credentials fail."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Prompt for an updated mailbox password / App Password."""
        errors: dict[str, str] = {}
        reauth_entry = self._get_reauth_entry()

        if user_input is not None:
            new_password = user_input[CONF_PASSWORD]
            try:
                await async_validate_imap_connection(
                    reauth_entry.data[CONF_SERVER],
                    int(reauth_entry.data[CONF_PORT]),
                    reauth_entry.data[CONF_USERNAME],
                    new_password,
                    reauth_entry.data.get(CONF_FOLDER, DEFAULT_FOLDER),
                )
            except Exception as err:  # noqa: BLE001
                errors = _map_imap_error(err)
            else:
                return self.async_update_reload_and_abort(
                    reauth_entry,
                    data_updates={CONF_PASSWORD: new_password},
                )

        schema = vol.Schema({vol.Required(CONF_PASSWORD): _PASSWORD_SELECTOR})
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "username": reauth_entry.data[CONF_USERNAME],
            },
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Allow updating IMAP server, folder, username, or password from the UI."""
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()

        if user_input is not None:
            server = user_input[CONF_SERVER].strip()
            port = int(user_input[CONF_PORT])
            username = user_input[CONF_USERNAME].strip()
            password = user_input.get(CONF_PASSWORD) or entry.data[CONF_PASSWORD]
            folder = user_input[CONF_FOLDER].strip() or DEFAULT_FOLDER

            unique_id = _make_unique_id(server, port, username, folder)
            if unique_id != entry.unique_id:
                await self.async_set_unique_id(unique_id)
                self._abort_if_unique_id_configured()

            try:
                await async_validate_imap_connection(
                    server, port, username, password, folder
                )
            except Exception as err:  # noqa: BLE001
                errors = _map_imap_error(err)
            else:
                return self.async_update_reload_and_abort(
                    entry,
                    unique_id=unique_id,
                    data_updates={
                        CONF_SERVER: server,
                        CONF_PORT: port,
                        CONF_USERNAME: username,
                        CONF_PASSWORD: password,
                        CONF_FOLDER: folder,
                    },
                )

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SERVER, default=entry.data[CONF_SERVER]
                ): _TEXT_SELECTOR,
                vol.Required(
                    CONF_PORT, default=entry.data[CONF_PORT]
                ): _PORT_SELECTOR,
                vol.Required(
                    CONF_USERNAME, default=entry.data[CONF_USERNAME]
                ): _TEXT_SELECTOR,
                vol.Optional(CONF_PASSWORD, default=""): _PASSWORD_SELECTOR,
                vol.Required(
                    CONF_FOLDER, default=entry.data.get(CONF_FOLDER, DEFAULT_FOLDER)
                ): _TEXT_SELECTOR,
            }
        )
        return self.async_show_form(
            step_id="reconfigure", data_schema=schema, errors=errors
        )


class AusPostOptionsFlow(OptionsFlow):
    """Handle runtime options for Australia Post (AusPost)."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure forwarded-email acceptance, lookback window, and retention."""
        if user_input is not None:
            return self.async_create_entry(
                title="",
                data={
                    CONF_ALLOW_FORWARDED: bool(user_input[CONF_ALLOW_FORWARDED]),
                    CONF_LOOKBACK_DAYS: int(user_input[CONF_LOOKBACK_DAYS]),
                    CONF_DELIVERED_RETENTION_DAYS: int(
                        user_input[CONF_DELIVERED_RETENTION_DAYS]
                    ),
                },
            )

        opts = self.config_entry.options
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_ALLOW_FORWARDED,
                    default=opts.get(CONF_ALLOW_FORWARDED, DEFAULT_ALLOW_FORWARDED),
                ): bool,
                vol.Required(
                    CONF_LOOKBACK_DAYS,
                    default=opts.get(CONF_LOOKBACK_DAYS, DEFAULT_LOOKBACK_DAYS),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_LOOKBACK_DAYS,
                        max=MAX_LOOKBACK_DAYS,
                        step=1,
                        mode=NumberSelectorMode.BOX,
                        unit_of_measurement="days",
                    )
                ),
                vol.Required(
                    CONF_DELIVERED_RETENTION_DAYS,
                    default=opts.get(
                        CONF_DELIVERED_RETENTION_DAYS,
                        DEFAULT_DELIVERED_RETENTION_DAYS,
                    ),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_DELIVERED_RETENTION_DAYS,
                        max=MAX_DELIVERED_RETENTION_DAYS,
                        step=1,
                        mode=NumberSelectorMode.BOX,
                        unit_of_measurement="days",
                    )
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
