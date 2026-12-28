"""Tests for Ship24 REST API client, webhook handler, and conditional polling."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import unittest
from unittest.mock import AsyncMock

import tests.conftest  # noqa: F401
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.auspost import async_setup_entry, async_unload_entry
from custom_components.auspost.const import (
    CONF_FOLDER,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_SERVER,
    CONF_SHIP24_API_KEY,
    CONF_SHIP24_POLL_INTERVAL,
    CONF_SHIP24_WEBHOOK_ENABLED,
    CONF_SHIP24_WEBHOOK_SECRET,
    CONF_USERNAME,
    CONF_WEBHOOK_ID,
    EVENT_PARCEL_UPDATE,
    STATUS_DELIVERED,
    STATUS_IN_TRANSIT,
    STATUS_LABEL_CREATED,
    STATUS_OUT_FOR_DELIVERY,
    STATUS_WEVE_GOT_IT,
)
from custom_components.auspost.coordinator import AusPostCoordinator
from custom_components.auspost.models import Parcel, Ship24TrackingResult, TrackingEvent
from custom_components.auspost.ship24 import (
    Ship24AuthError,
    Ship24Client,
    Ship24RateLimitError,
    extract_au_postcode,
    map_ship24_status,
    parse_ship24_payload,
    verify_ship24_webhook_auth,
)


class _FakeResponse:
    def __init__(self, status: int, data: object) -> None:
        self.status = status
        self._data = data

    async def __aenter__(self) -> _FakeResponse:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def json(self, content_type: str | None = None) -> object:
        return self._data

    async def text(self) -> str:
        return json.dumps(self._data)


class _FakeSession:
    def __init__(self, responses: list[tuple[int, object]]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, str, dict | None]] = []

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict | None = None,
        json: dict | None = None,
        timeout: object = None,
    ) -> _FakeResponse:
        self.calls.append((method, url, json))
        status, data = self._responses.pop(0)
        return _FakeResponse(status, data)


class _FakeRequest:
    def __init__(self, headers: dict[str, str], payload: object) -> None:
        self.headers = headers
        self._payload = payload

    async def json(self) -> object:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def _sample_ship24_payload(
    *,
    tracking_number: str = "36YPJ281714601000931506",
    tracker_id: str = "trk-uuid-001",
    events: list[dict] | None = None,
    milestone: str = "in_transit",
    webhook_root: bool = False,
) -> dict:
    item = {
        "tracker": {
            "trackerId": tracker_id,
            "trackingNumber": tracking_number,
            "isSubscribed": True,
        },
        "shipment": {
            "shipmentId": "shp-001",
            "trackingNumber": tracking_number,
            "statusMilestone": milestone,
            "statusCode": f"delivery_{milestone}",
            "courierCode": ["au-post"],
            "delivery": {"estimatedDeliveryDate": "2026-12-03T00:00:00Z"},
        },
        "events": events
        if events is not None
        else [
            {
                "eventId": "ev-2",
                "occurrenceDatetime": "2026-12-01T19:41:51+11:00",
                "status": "In transit to next facility",
                "location": "GRANVILLE NSW",
                "courierCode": "au-post",
                "statusMilestone": "in_transit",
                "statusCode": "transit_in_transit",
            },
            {
                "eventId": "ev-1",
                "occurrenceDatetime": "2026-12-01T16:40:57+11:00",
                "status": "Item processed at sorting facility",
                "location": "SYDNEY WEST NSW",
                "courierCode": "au-post",
                "statusMilestone": "in_transit",
                "statusCode": "transit_arrived_at_facility",
            },
        ],
    }
    if webhook_root:
        return {"trackings": [item]}
    return {"data": {"trackings": [item]}}


class TestShip24ParserAndClient(unittest.IsolatedAsyncioTestCase):
    """Test Ship24 status mapping, webhook auth, payload parsing, and REST client."""

    def test_status_mapping_and_postcode(self) -> None:
        self.assertEqual(map_ship24_status("info_received"), STATUS_LABEL_CREATED)
        self.assertEqual(
            map_ship24_status("in_transit", None, "Received by Australia Post"),
            STATUS_WEVE_GOT_IT,
        )
        self.assertEqual(map_ship24_status("in_transit"), STATUS_IN_TRANSIT)
        self.assertEqual(map_ship24_status("out_for_delivery"), STATUS_OUT_FOR_DELIVERY)
        self.assertEqual(map_ship24_status("delivered"), STATUS_DELIVERED)
        self.assertEqual(extract_au_postcode("NEW LAMBTON NSW 2305"), "2305")
        self.assertIsNone(extract_au_postcode("Melbourne VIC"))

    def test_webhook_auth_verification(self) -> None:
        self.assertTrue(verify_ship24_webhook_auth("Bearer s24_secret", "s24_secret"))
        self.assertTrue(verify_ship24_webhook_auth("bearer s24_secret", "s24_secret"))
        self.assertFalse(verify_ship24_webhook_auth("Bearer wrong", "s24_secret"))
        self.assertFalse(verify_ship24_webhook_auth("Basic s24_secret", "s24_secret"))
        self.assertFalse(verify_ship24_webhook_auth(None, "s24_secret"))
        # Empty secret disables bearer check (relying on HA unguessable webhook_id)
        self.assertTrue(verify_ship24_webhook_auth(None, ""))

    def test_parse_rest_and_webhook_payloads(self) -> None:
        results = parse_ship24_payload(_sample_ship24_payload(webhook_root=True))
        self.assertEqual(len(results), 1)
        res = results[0]
        self.assertEqual(res.tracking_number, "36YPJ281714601000931506")
        self.assertEqual(res.tracker_id, "trk-uuid-001")
        self.assertEqual(res.courier, "au-post")
        self.assertEqual(res.expected_delivery, "2026-12-03")
        # Events sorted chronologically (oldest -> newest)
        self.assertEqual([e.event_id for e in res.events], ["ev-1", "ev-2"])
        self.assertEqual(res.events[0].location, "SYDNEY WEST NSW")
        self.assertEqual(res.events[1].location, "GRANVILLE NSW")

    async def test_rest_client_create_then_poll_by_tracker_id(self) -> None:
        session = _FakeSession(
            [
                (200, _sample_ship24_payload()),
                (200, _sample_ship24_payload()),
            ]
        )
        client = Ship24Client("s24_live_key", session)  # type: ignore[arg-type]

        # First call creates tracker via POST /trackers/track with au-post courier
        first = await client.async_track_parcel(
            "36YPJ281714601000931506", destination_postcode="2305"
        )
        assert first is not None
        self.assertEqual(session.calls[0][0], "POST")
        self.assertTrue(session.calls[0][1].endswith("/trackers/track"))
        self.assertEqual(session.calls[0][2]["courierCode"], ["au-post"])
        self.assertEqual(session.calls[0][2]["destinationPostCode"], "2305")

        # Second call uses GET /trackers/{trackerId}/results
        second = await client.async_track_parcel(
            "36YPJ281714601000931506", tracker_id=first.tracker_id
        )
        assert second is not None
        self.assertEqual(session.calls[1][0], "GET")
        self.assertTrue(session.calls[1][1].endswith("/trackers/trk-uuid-001/results"))

    async def test_rest_client_falls_back_to_search_on_duplicate_tracker(self) -> None:
        session = _FakeSession(
            [
                (400, {"errors": [{"code": "tracker_already_exists"}]}),
                (200, _sample_ship24_payload()),
            ]
        )
        client = Ship24Client("s24_live_key", session)  # type: ignore[arg-type]
        res = await client.async_track_parcel("36YPJ281714601000931506")
        assert res is not None
        self.assertEqual(session.calls[1][0], "GET")
        self.assertIn("/trackers/search/36YPJ281714601000931506/results", session.calls[1][1])

    async def test_rest_client_error_mapping(self) -> None:
        auth_client = Ship24Client("bad", _FakeSession([(401, {"error": "unauth"})]))  # type: ignore[arg-type]
        with self.assertRaises(Ship24AuthError):
            await auth_client.async_track_parcel("99ABC1234567")

        rate_client = Ship24Client("key", _FakeSession([(429, {"error": "limit"})]))  # type: ignore[arg-type]
        with self.assertRaises(Ship24RateLimitError):
            await rate_client.async_track_parcel("99ABC1234567")


class TestShip24CoordinatorAndWebhook(unittest.IsolatedAsyncioTestCase):
    """Test conditional polling, per-stage HA event firing, and HA webhook endpoint."""

    def _entry(self, **options: object) -> ConfigEntry:
        return ConfigEntry(
            data={
                CONF_SERVER: "imap.example.com",
                CONF_PORT: 993,
                CONF_USERNAME: "user@example.com",
                CONF_PASSWORD: "secret",
                CONF_FOLDER: "INBOX",
                CONF_WEBHOOK_ID: "hook_auspost_test",
            },
            options={
                CONF_SHIP24_API_KEY: "s24_test_api_key",
                CONF_SHIP24_WEBHOOK_ENABLED: True,
                CONF_SHIP24_WEBHOOK_SECRET: "s24_test_wh_secret",
                CONF_SHIP24_POLL_INTERVAL: 60,
                **options,
            },
        )

    async def test_no_poll_when_no_active_parcels(self) -> None:
        hass = HomeAssistant()
        entry = self._entry()
        ship24 = AsyncMock()
        coordinator = AusPostCoordinator(
            hass, entry, client=AsyncMock(), ship24_client=ship24
        )

        # Empty parcel list -> zero API calls
        self.assertEqual(await coordinator.async_poll_ship24_once(), 0)
        ship24.async_track_parcel.assert_not_awaited()

        # Only delivered parcels -> still zero API calls!
        coordinator.data.parcels["DELIV001"] = Parcel(
            tracking_number="DELIV001",
            status=STATUS_DELIVERED,
            last_updated=datetime.now(timezone.utc),
            delivered_at=datetime.now(timezone.utc),
        )
        self.assertEqual(await coordinator.async_poll_ship24_once(), 0)
        ship24.async_track_parcel.assert_not_awaited()

    async def test_poll_fires_event_for_every_intermediary_stage_and_stops_on_delivery(
        self,
    ) -> None:
        hass = HomeAssistant()
        entry = self._entry()
        ship24 = AsyncMock()
        coordinator = AusPostCoordinator(
            hass, entry, client=AsyncMock(), ship24_client=ship24
        )

        # Seed an active parcel discovered via IMAP
        coordinator.data.parcels["36YPJ281714601000931506"] = Parcel(
            tracking_number="36YPJ281714601000931506",
            status=STATUS_LABEL_CREATED,
            last_updated=datetime(2026, 11, 29, 0, 0, tzinfo=timezone.utc),
            sender="UCL Co. Ltd",
            destination="NEW LAMBTON NSW 2305",
        )

        # Poll 1: two intermediary transit scans (Sydney West + Granville)
        ship24.async_track_parcel.return_value = parse_ship24_payload(
            _sample_ship24_payload()
        )[0]
        self.assertEqual(await coordinator.async_poll_ship24_once(), 1)

        # Both intermediary stages fired distinct auspost_parcel_update events!
        self.assertEqual(len(hass.bus.events), 2)
        self.assertEqual(hass.bus.events[0][0], EVENT_PARCEL_UPDATE)
        self.assertEqual(
            hass.bus.events[0][1]["event_description"],
            "Item processed at sorting facility",
        )
        self.assertEqual(hass.bus.events[0][1]["location"], "SYDNEY WEST NSW")
        self.assertEqual(
            hass.bus.events[1][1]["event_description"],
            "In transit to next facility",
        )
        self.assertEqual(hass.bus.events[1][1]["location"], "GRANVILLE NSW")

        parcel = coordinator.data.parcels["36YPJ281714601000931506"]
        self.assertEqual(parcel.ship24_tracker_id, "trk-uuid-001")
        self.assertEqual(parcel.last_location, "GRANVILLE NSW")
        self.assertEqual(parcel.last_event, "In transit to next facility")

        # Poll 2 with same events -> zero duplicate notifications
        await coordinator.async_poll_ship24_once()
        self.assertEqual(len(hass.bus.events), 2)

        # Poll 3: delivered event arrives
        delivered_res = Ship24TrackingResult(
            tracking_number="36YPJ281714601000931506",
            tracker_id="trk-uuid-001",
            status=STATUS_DELIVERED,
            courier="au-post",
            events=(
                TrackingEvent(
                    event_id="ev-3",
                    status=STATUS_DELIVERED,
                    timestamp=datetime(2026, 12, 2, 2, 19, 19, tzinfo=timezone.utc),
                    description="Delivered - Left in a safe place",
                    location="NEW LAMBTON NSW",
                ),
            ),
        )
        ship24.async_track_parcel.return_value = delivered_res
        await coordinator.async_poll_ship24_once()
        self.assertEqual(len(hass.bus.events), 3)
        self.assertEqual(hass.bus.events[2][1]["status"], STATUS_DELIVERED)
        self.assertEqual(parcel.status, STATUS_DELIVERED)

        # Poll 4: parcel is now delivered -> Ship24 is NOT polled again!
        ship24.async_track_parcel.reset_mock()
        self.assertEqual(await coordinator.async_poll_ship24_once(), 0)
        ship24.async_track_parcel.assert_not_awaited()

    async def test_webhook_registration_auth_and_event_processing(self) -> None:
        hass = HomeAssistant()
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
        entry = self._entry()

        self.assertTrue(await async_setup_entry(hass, entry))
        # Both IMAP IDLE and Ship24 background tasks registered
        self.assertEqual(len(entry.background_tasks), 2)
        self.assertIn("hook_auspost_test", hass._webhooks)
        handler = hass._webhooks["hook_auspost_test"]["handler"]

        # Reject invalid Authorization header with 401
        bad_resp = await handler(
            hass,
            "hook_auspost_test",
            _FakeRequest({"Authorization": "Bearer wrong"}, {}),
        )
        self.assertEqual(bad_resp.status, 401)
        self.assertEqual(len(hass.bus.events), 0)

        # Reject invalid JSON with 400
        bad_json_resp = await handler(
            hass,
            "hook_auspost_test",
            _FakeRequest(
                {"Authorization": "Bearer s24_test_wh_secret"},
                ValueError("bad json"),
            ),
        )
        self.assertEqual(bad_json_resp.status, 400)

        # Valid Ship24 webhook pushes both stages and updates coordinator state
        ok_resp = await handler(
            hass,
            "hook_auspost_test",
            _FakeRequest(
                {"Authorization": "Bearer s24_test_wh_secret"},
                _sample_ship24_payload(webhook_root=True),
            ),
        )
        self.assertEqual(ok_resp.status, 200)
        self.assertEqual(len(hass.bus.events), 2)
        self.assertIn("36YPJ281714601000931506", entry.runtime_data.data.parcels)

        # Unload cleanly unregisters webhook
        self.assertTrue(await async_unload_entry(hass, entry))
        self.assertNotIn("hook_auspost_test", hass._webhooks)

    async def test_webhook_not_registered_when_disabled(self) -> None:
        hass = HomeAssistant()
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
        entry = self._entry(**{CONF_SHIP24_WEBHOOK_ENABLED: False})

        self.assertTrue(await async_setup_entry(hass, entry))
        self.assertEqual(len(entry.background_tasks), 2)
        self.assertNotIn("hook_auspost_test", hass._webhooks)
        self.assertFalse(entry.runtime_data.webhook_registered)
        self.assertTrue(await async_unload_entry(hass, entry))
