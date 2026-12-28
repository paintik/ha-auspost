"""Tests for push-driven AusPostCoordinator, IDLE loop, persistence, and events."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import unittest

from tests.conftest import load_fixture
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.auspost.const import (
    CONF_DELIVERED_RETENTION_DAYS,
    CONF_FOLDER,
    CONF_LOOKBACK_DAYS,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_SERVER,
    CONF_USERNAME,
    EVENT_PARCEL_UPDATE,
    STATUS_DELIVERED,
    STATUS_IN_TRANSIT,
    STATUS_LABEL_CREATED,
)
from custom_components.auspost.coordinator import AusPostCoordinator
from custom_components.auspost.imap_client import AusPostAuthError
from custom_components.auspost.models import Parcel, ParcelUpdate
from custom_components.auspost.parser import parse_auspost_email


class _FakeImapClient:
    """In-memory IMAP IDLE client simulating startup lookback and live pushes."""

    def __init__(
        self,
        initial_messages: dict[int, bytes],
        pushed_messages: dict[int, bytes] | None = None,
        *,
        fail_auth: bool = False,
    ) -> None:
        self.uidvalidity = 42
        self._messages = dict(initial_messages)
        self._pushed = dict(pushed_messages or {})
        self._fail_auth = fail_auth
        self.fetched_full_uids: list[int] = []
        self._idle_calls = 0
        self.disconnected = False

    async def async_connect(self) -> None:
        if self._fail_auth:
            raise AusPostAuthError("Invalid credentials")

    async def async_disconnect(self) -> None:
        self.disconnected = True

    async def async_search_since(self, days: int) -> list[int]:
        return sorted(self._messages)

    async def async_search_after_uid(self, last_uid: int) -> list[int]:
        return sorted(uid for uid in self._messages if uid > last_uid)

    async def async_get_latest_uid(self) -> int:
        return max(self._messages) if self._messages else 0

    async def async_fetch_headers(self, uid: int) -> bytes | None:
        raw = self._messages.get(uid)
        if not raw:
            return None
        return raw.split(b"\n\n", 1)[0]

    async def async_fetch_message(self, uid: int) -> bytes | None:
        self.fetched_full_uids.append(uid)
        return self._messages.get(uid)

    async def async_wait_for_new_mail(self) -> bool:
        self._idle_calls += 1
        if self._idle_calls == 1 and self._pushed:
            self._messages.update(self._pushed)
            self._pushed.clear()
            return True
        raise SystemExit  # cleanly breaks test after verifying push cycle


class TestCoordinator(unittest.IsolatedAsyncioTestCase):
    """Verify IDLE push, header pre-filtering, ordering, persistence, and pruning."""

    def _entry(self, **options: object) -> ConfigEntry:
        return ConfigEntry(
            data={
                CONF_SERVER: "imap.example.com",
                CONF_PORT: 993,
                CONF_USERNAME: "user@example.com",
                CONF_PASSWORD: "secret",
                CONF_FOLDER: "INBOX",
            },
            options=dict(options),
        )

    async def test_initial_sync_and_live_idle_push(self) -> None:
        hass = HomeAssistant()
        entry = self._entry(**{CONF_LOOKBACK_DAYS: 30})
        unrelated = b"From: friend@example.org\nSubject: Lunch tomorrow?\n\nHey!"

        fake_imap = _FakeImapClient(
            initial_messages={
                10: unrelated,
                11: load_fixture("auspost_label_created.eml"),
            },
            pushed_messages={
                12: load_fixture("auspost_on_its_way.eml"),
            },
        )
        coordinator = AusPostCoordinator(hass, entry, client=fake_imap)  # type: ignore[arg-type]

        with self.assertRaises(SystemExit):
            await coordinator.async_run_idle_loop()

        # Non-AusPost email UID 10 was skipped via header pre-filter (body never fetched!)
        self.assertNotIn(10, fake_imap.fetched_full_uids)
        self.assertEqual(fake_imap.fetched_full_uids, [11, 12])

        # Parcel advanced to in_transit with expected_delivery
        parcel = coordinator.data.parcels["99ABC1234567"]
        self.assertEqual(parcel.status, STATUS_IN_TRANSIT)
        self.assertEqual(parcel.expected_delivery, "By Friday 04 Dec 2026")
        self.assertEqual(len(parcel.history), 2)

        # Initial lookback did NOT fire event, live push DID fire auspost_parcel_update
        self.assertEqual(len(hass.bus.events), 1)
        event_type, payload = hass.bus.events[0]
        self.assertEqual(event_type, EVENT_PARCEL_UPDATE)
        self.assertEqual(payload["tracking_number"], "99ABC1234567")
        self.assertEqual(payload["previous_status"], STATUS_LABEL_CREATED)
        self.assertEqual(payload["status"], STATUS_IN_TRANSIT)

        # Verify storage reload restores state & UID cursor
        reloaded = AusPostCoordinator(hass, entry, client=fake_imap)  # type: ignore[arg-type]
        await reloaded.async_load_storage()
        self.assertIn("99ABC1234567", reloaded.data.parcels)
        self.assertEqual(reloaded._last_seen_uid, 12)

    async def test_out_of_order_email_does_not_regress_status(self) -> None:
        hass = HomeAssistant()
        entry = self._entry()
        coordinator = AusPostCoordinator(hass, entry, client=_FakeImapClient({}))  # type: ignore[arg-type]

        delivered = parse_auspost_email(load_fixture("auspost_delivered.eml"))
        label_created = parse_auspost_email(load_fixture("auspost_label_created.eml"))
        assert delivered is not None and label_created is not None

        coordinator.apply_parcel_update(delivered, fire_event=False)
        coordinator.apply_parcel_update(label_created, fire_event=True)

        parcel = coordinator.data.parcels["99ABC1234567"]
        self.assertEqual(parcel.status, STATUS_DELIVERED)
        self.assertEqual(len(parcel.history), 2)
        self.assertEqual(len(hass.bus.events), 0)

    async def test_prunes_old_delivered_parcels(self) -> None:
        hass = HomeAssistant()
        entry = self._entry(**{CONF_DELIVERED_RETENTION_DAYS: 7})
        coordinator = AusPostCoordinator(hass, entry, client=_FakeImapClient({}))  # type: ignore[arg-type]

        old_ts = datetime.now(timezone.utc) - timedelta(days=10)
        recent_ts = datetime.now(timezone.utc) - timedelta(days=2)

        coordinator.data.parcels["OLD111"] = Parcel(
            tracking_number="OLD111",
            status=STATUS_DELIVERED,
            last_updated=old_ts,
            delivered_at=old_ts,
        )
        coordinator.data.parcels["NEW222"] = Parcel(
            tracking_number="NEW222",
            status=STATUS_DELIVERED,
            last_updated=recent_ts,
            delivered_at=recent_ts,
        )
        self.assertTrue(coordinator._prune_expired_parcels())
        self.assertNotIn("OLD111", coordinator.data.parcels)
        self.assertIn("NEW222", coordinator.data.parcels)

    async def test_auth_error_triggers_reauth(self) -> None:
        hass = HomeAssistant()
        entry = self._entry()
        coordinator = AusPostCoordinator(
            hass,
            entry,
            client=_FakeImapClient({}, fail_auth=True),  # type: ignore[arg-type]
        )
        await coordinator.async_run_idle_loop()
        self.assertTrue(entry.reauth_started)
        self.assertFalse(coordinator.data.connected)

    async def test_duplicate_message_id_ignored(self) -> None:
        hass = HomeAssistant()
        entry = self._entry()
        coordinator = AusPostCoordinator(hass, entry, client=_FakeImapClient({}))  # type: ignore[arg-type]
        now = datetime.now(timezone.utc)
        upd = ParcelUpdate(
            tracking_number="DUP123456",
            status=STATUS_IN_TRANSIT,
            timestamp=now,
            message_id="<dup-1@auspost>",
        )
        self.assertTrue(coordinator.apply_parcel_update(upd, fire_event=True))
        self.assertFalse(coordinator.apply_parcel_update(upd, fire_event=True))
        self.assertEqual(len(hass.bus.events), 1)
