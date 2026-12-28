"""Tests for AusPost config, reauth, reconfigure, and options flows."""

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

import tests.conftest  # noqa: F401
from homeassistant.config_entries import AbortFlow, ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.auspost.config_flow import (
    AusPostConfigFlow,
    AusPostOptionsFlow,
)
from custom_components.auspost.const import (
    CONF_ALLOW_FORWARDED,
    CONF_DELIVERED_RETENTION_DAYS,
    CONF_FOLDER,
    CONF_LOOKBACK_DAYS,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_SERVER,
    CONF_SHIP24_API_KEY,
    CONF_SHIP24_POLL_INTERVAL,
    CONF_SHIP24_WEBHOOK_ENABLED,
    CONF_SHIP24_WEBHOOK_SECRET,
    CONF_USERNAME,
    CONF_WEBHOOK_ID,
)
from custom_components.auspost.imap_client import (
    AusPostAuthError,
    AusPostFolderError,
    AusPostImapError,
)


class TestConfigFlow(unittest.IsolatedAsyncioTestCase):
    """Verify config flow validation, reauth, reconfigure, and options."""

    async def test_user_flow_success(self) -> None:
        flow = AusPostConfigFlow()
        flow.hass = HomeAssistant()

        with patch(
            "custom_components.auspost.config_flow.async_validate_imap_connection",
            new=AsyncMock(),
        ):
            res = await flow.async_step_user(
                {
                    CONF_SERVER: "imap.gmail.com",
                    CONF_PORT: 993,
                    CONF_USERNAME: "parcels@example.com",
                    CONF_PASSWORD: "app-password",
                    CONF_FOLDER: "INBOX",
                }
            )

        self.assertEqual(res["type"], "create_entry")
        self.assertEqual(res["title"], "AusPost (parcels@example.com)")
        self.assertEqual(res["data"][CONF_PASSWORD], "app-password")

    async def test_user_flow_error_mapping(self) -> None:
        flow = AusPostConfigFlow()
        flow.hass = HomeAssistant()
        payload = {
            CONF_SERVER: "imap.gmail.com",
            CONF_PORT: 993,
            CONF_USERNAME: "parcels@example.com",
            CONF_PASSWORD: "bad",
            CONF_FOLDER: "AusPost",
        }

        for exc, expected in (
            (AusPostAuthError("bad"), {"base": "invalid_auth"}),
            (AusPostFolderError("missing"), {CONF_FOLDER: "invalid_folder"}),
            (AusPostImapError("down"), {"base": "cannot_connect"}),
        ):
            with patch(
                "custom_components.auspost.config_flow.async_validate_imap_connection",
                side_effect=exc,
            ):
                res = await flow.async_step_user(payload)
            self.assertEqual(res["type"], "form")
            self.assertEqual(res["errors"], expected)

    async def test_duplicate_aborts(self) -> None:
        flow = AusPostConfigFlow()
        flow.hass = HomeAssistant()
        flow._existing_unique_ids.add("imap.gmail.com:993:parcels@example.com:INBOX")

        with self.assertRaises(AbortFlow) as ctx:
            await flow.async_step_user(
                {
                    CONF_SERVER: "imap.gmail.com",
                    CONF_PORT: 993,
                    CONF_USERNAME: "parcels@example.com",
                    CONF_PASSWORD: "pw",
                    CONF_FOLDER: "INBOX",
                }
            )
        self.assertEqual(ctx.exception.reason, "already_configured")

    async def test_reauth_and_reconfigure(self) -> None:
        entry = ConfigEntry(
            data={
                CONF_SERVER: "imap.gmail.com",
                CONF_PORT: 993,
                CONF_USERNAME: "parcels@example.com",
                CONF_PASSWORD: "old",
                CONF_FOLDER: "INBOX",
            },
            unique_id="imap.gmail.com:993:parcels@example.com:INBOX",
        )
        flow = AusPostConfigFlow()
        flow.hass = HomeAssistant()
        flow._reauth_entry = entry
        flow._reconfigure_entry = entry

        with patch(
            "custom_components.auspost.config_flow.async_validate_imap_connection",
            new=AsyncMock(),
        ):
            res = await flow.async_step_reauth_confirm({CONF_PASSWORD: "new-pw"})
        self.assertEqual(res["type"], "abort")
        self.assertEqual(entry.data[CONF_PASSWORD], "new-pw")

        with patch(
            "custom_components.auspost.config_flow.async_validate_imap_connection",
            new=AsyncMock(),
        ) as validate_mock:
            res = await flow.async_step_reconfigure(
                {
                    CONF_SERVER: "imap.gmail.com",
                    CONF_PORT: 993,
                    CONF_USERNAME: "parcels@example.com",
                    CONF_PASSWORD: "",
                    CONF_FOLDER: "AusPost",
                }
            )
        validate_mock.assert_awaited_once_with(
            "imap.gmail.com", 993, "parcels@example.com", "new-pw", "AusPost"
        )
        self.assertEqual(res["type"], "abort")
        self.assertEqual(entry.data[CONF_FOLDER], "AusPost")

    async def test_options_flow(self) -> None:
        entry = ConfigEntry(data={CONF_WEBHOOK_ID: "hook_123"})
        flow = AusPostOptionsFlow()
        flow.hass = HomeAssistant()
        flow.config_entry = entry

        form = await flow.async_step_init()
        self.assertEqual(form["type"], "form")
        self.assertIn("hook_123", form["description_placeholders"]["webhook_url"])
        self.assertEqual(
            form["description_placeholders"]["webhook_path"], "/api/webhook/hook_123"
        )

        res = await flow.async_step_init(
            {
                CONF_ALLOW_FORWARDED: False,
                CONF_LOOKBACK_DAYS: 14,
                CONF_DELIVERED_RETENTION_DAYS: 10,
                CONF_SHIP24_API_KEY: "s24_api_key_abc",
                CONF_SHIP24_WEBHOOK_ENABLED: True,
                CONF_SHIP24_WEBHOOK_SECRET: "s24_wh_secret_xyz",
                CONF_SHIP24_POLL_INTERVAL: 60,
            }
        )
        self.assertEqual(res["type"], "create_entry")
        self.assertEqual(
            res["data"],
            {
                CONF_ALLOW_FORWARDED: False,
                CONF_LOOKBACK_DAYS: 14,
                CONF_DELIVERED_RETENTION_DAYS: 10,
                CONF_SHIP24_API_KEY: "s24_api_key_abc",
                CONF_SHIP24_WEBHOOK_ENABLED: True,
                CONF_SHIP24_WEBHOOK_SECRET: "s24_wh_secret_xyz",
                CONF_SHIP24_POLL_INTERVAL: 60,
            },
        )
