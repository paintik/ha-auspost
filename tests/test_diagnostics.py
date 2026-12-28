"""Tests for AusPost diagnostics redaction."""

from __future__ import annotations

import json
import unittest
from unittest.mock import AsyncMock

from tests.conftest import load_fixture
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.auspost.const import (
    CONF_FOLDER,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_SERVER,
    CONF_USERNAME,
)
from custom_components.auspost.coordinator import AusPostCoordinator
from custom_components.auspost.diagnostics import async_get_config_entry_diagnostics
from custom_components.auspost.parser import parse_auspost_email


class TestDiagnostics(unittest.IsolatedAsyncioTestCase):
    """Ensure credentials and sensitive parcel identifiers are redacted."""

    async def test_redacts_secrets_and_tracking(self) -> None:
        hass = HomeAssistant()
        entry = ConfigEntry(
            data={
                CONF_SERVER: "imap.secretmail.example",
                CONF_PORT: 993,
                CONF_USERNAME: "private@example.com",
                CONF_PASSWORD: "SUPER_SECRET_APP_PASSWORD",
                CONF_FOLDER: "INBOX",
            }
        )
        coordinator = AusPostCoordinator(hass, entry, client=AsyncMock())
        update = parse_auspost_email(load_fixture("auspost_on_its_way.eml"))
        assert update is not None
        coordinator.apply_parcel_update(update, fire_event=False)
        entry.runtime_data = coordinator

        diag = await async_get_config_entry_diagnostics(hass, entry)
        serialized = json.dumps(diag, default=str)

        for secret in (
            "SUPER_SECRET_APP_PASSWORD",
            "private@example.com",
            "imap.secretmail.example",
            "99ABC1234567",
            "NSW 2000",
        ):
            self.assertNotIn(secret, serialized)

        self.assertEqual(diag["state"]["parcel_count"], 1)
        self.assertEqual(diag["state"]["parcels"]["parcel_1"]["status"], "in_transit")
