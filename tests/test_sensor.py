"""Tests for AusPost sensor entities, dynamic discovery, and integration setup."""

from __future__ import annotations

from datetime import datetime, timezone
import unittest
from unittest.mock import AsyncMock

from tests.conftest import load_fixture
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from custom_components.auspost import async_setup_entry, async_unload_entry
from custom_components.auspost.const import (
    CONF_FOLDER,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_SERVER,
    CONF_USERNAME,
    STATUS_DELIVERED,
    STATUS_IN_TRANSIT,
    STATUS_OUT_FOR_DELIVERY,
)
from custom_components.auspost.coordinator import AusPostCoordinator
from custom_components.auspost.models import ParcelUpdate
from custom_components.auspost.parser import parse_auspost_email
from custom_components.auspost.sensor import (
    AusPostParcelSensor,
    AusPostSummarySensor,
    async_setup_entry as async_setup_sensors,
)


class TestSensorsAndLifecycle(unittest.IsolatedAsyncioTestCase):
    """Verify summary sensors, dynamic parcel sensors, and setup/unload."""

    def _entry(self) -> ConfigEntry:
        return ConfigEntry(
            data={
                CONF_SERVER: "imap.example.com",
                CONF_PORT: 993,
                CONF_USERNAME: "parcels@example.com",
                CONF_PASSWORD: "pw",
                CONF_FOLDER: "INBOX",
            }
        )

    async def test_summary_and_dynamic_parcel_sensors(self) -> None:
        hass = HomeAssistant()
        entry = self._entry()
        coordinator = AusPostCoordinator(hass, entry, client=AsyncMock())
        entry.runtime_data = coordinator

        added = []
        await async_setup_sensors(hass, entry, added.extend)

        # 5 static summary sensors created immediately
        summaries = {
            e.entity_description.key: e
            for e in added
            if isinstance(e, AusPostSummarySensor)
        }
        self.assertEqual(
            set(summaries),
            {
                "active_parcels",
                "out_for_delivery",
                "awaiting_collection",
                "delivered_today",
                "last_update",
            },
        )
        self.assertEqual(summaries["active_parcels"].native_value, 0)

        # Simulate push of a new parcel ("It's on its way")
        upd = parse_auspost_email(load_fixture("auspost_on_its_way.eml"))
        assert upd is not None
        coordinator.apply_parcel_update(upd, fire_event=True)
        coordinator.async_set_updated_data(coordinator.data)

        parcel_sensors = [e for e in added if isinstance(e, AusPostParcelSensor)]
        self.assertEqual(len(parcel_sensors), 1)
        sensor = parcel_sensors[0]
        self.assertEqual(sensor.name, "Acme Gadgets Pty Ltd (99ABC1234567)")
        self.assertEqual(sensor.device_class, SensorDeviceClass.ENUM)
        self.assertEqual(sensor.native_value, STATUS_IN_TRANSIT)
        self.assertEqual(
            sensor.extra_state_attributes["expected_delivery"], "By Friday 04 Dec 2026"
        )
        self.assertEqual(summaries["active_parcels"].native_value, 1)

        # Simulate push advancing parcel to out_for_delivery
        today_upd = parse_auspost_email(load_fixture("auspost_coming_today.eml"))
        assert today_upd is not None
        coordinator.apply_parcel_update(today_upd, fire_event=True)
        coordinator.async_set_updated_data(coordinator.data)
        self.assertEqual(sensor.native_value, STATUS_OUT_FOR_DELIVERY)
        self.assertEqual(summaries["out_for_delivery"].native_value, 1)

        # Simulate delivered today
        delivered_today = ParcelUpdate(
            tracking_number="99ABC1234567",
            status=STATUS_DELIVERED,
            timestamp=datetime.now(timezone.utc),
            headline="Delivered",
        )
        coordinator.apply_parcel_update(delivered_today, fire_event=True)
        coordinator.async_set_updated_data(coordinator.data)
        self.assertEqual(summaries["active_parcels"].native_value, 0)
        self.assertEqual(summaries["delivered_today"].native_value, 1)

    async def test_setup_and_unload_entry(self) -> None:
        hass = HomeAssistant()
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
        entry = self._entry()

        self.assertTrue(await async_setup_entry(hass, entry))
        self.assertIsInstance(entry.runtime_data, AusPostCoordinator)
        self.assertEqual(len(entry.background_tasks), 1)
        hass.config_entries.async_forward_entry_setups.assert_awaited_once_with(
            entry, [Platform.SENSOR]
        )

        self.assertTrue(await async_unload_entry(hass, entry))
        hass.config_entries.async_unload_platforms.assert_awaited_once_with(
            entry, [Platform.SENSOR]
        )
