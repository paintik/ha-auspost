"""Push-driven coordinator managing IMAP IDLE and optional Ship24 tracking."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import (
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
    DEFAULT_ALLOW_FORWARDED,
    DEFAULT_DELIVERED_RETENTION_DAYS,
    DEFAULT_FOLDER,
    DEFAULT_LOOKBACK_DAYS,
    DEFAULT_SHIP24_POLL_INTERVAL,
    DEFAULT_SHIP24_WEBHOOK_ENABLED,
    DOMAIN,
    EVENT_PARCEL_UPDATE,
    IMAP_RECONNECT_INITIAL_SECONDS,
    IMAP_RECONNECT_MAX_SECONDS,
    SHIP24_MIN_POLL_SPACING_SECONDS,
    STATUS_DELIVERED,
    STATUS_LABEL_CREATED,
    STATUS_UNKNOWN,
    STORAGE_KEY_PREFIX,
    STORAGE_VERSION,
)
from .imap_client import AusPostAuthError, AusPostImapClient, AusPostImapError
from .models import Parcel, ParcelUpdate, Ship24TrackingResult
from .parser import might_be_auspost_headers, parse_auspost_email
from .ship24 import (
    Ship24AuthError,
    Ship24Client,
    Ship24Error,
    Ship24RateLimitError,
    extract_au_postcode,
    parse_ship24_payload,
)

_LOGGER = logging.getLogger(__name__)

type AusPostConfigEntry = ConfigEntry[AusPostCoordinator]


@dataclass(slots=True)
class AusPostData:
    """Current snapshot exposed to Home Assistant sensor entities."""

    parcels: dict[str, Parcel] = field(default_factory=dict)
    last_update: datetime | None = None
    connected: bool = False


class AusPostCoordinator(DataUpdateCoordinator[AusPostData]):
    """Event-driven coordinator updated via IMAP IDLE and optional Ship24 API/webhook."""

    config_entry: AusPostConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: AusPostConfigEntry,
        client: AusPostImapClient | None = None,
        ship24_client: Ship24Client | None = None,
    ) -> None:
        # update_interval=None disables fixed-interval polling on the coordinator itself
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=None,
        )
        self._store: Store[dict[str, Any]] = Store(
            hass,
            STORAGE_VERSION,
            f"{STORAGE_KEY_PREFIX}.{entry.entry_id}",
        )
        self._client = client or AusPostImapClient(
            server=entry.data[CONF_SERVER],
            port=int(entry.data[CONF_PORT]),
            username=entry.data[CONF_USERNAME],
            password=entry.data[CONF_PASSWORD],
            folder=entry.data.get(CONF_FOLDER, DEFAULT_FOLDER),
        )
        self._ship24_client: Ship24Client | None = ship24_client
        if self._ship24_client is None and self.ship24_api_key:
            self._ship24_client = Ship24Client(
                self.ship24_api_key,
                async_get_clientsession(hass),
            )
        self._last_seen_uid: int = 0
        self._uidvalidity: int | None = None
        self._stop_event = asyncio.Event()
        self._ship24_wake_event = asyncio.Event()
        self._ship24_poll_lock = asyncio.Lock()
        self.webhook_registered: bool = False
        self.data = AusPostData()

    @property
    def allow_forwarded(self) -> bool:
        return bool(
            self.config_entry.options.get(
                CONF_ALLOW_FORWARDED, DEFAULT_ALLOW_FORWARDED
            )
        )

    @property
    def lookback_days(self) -> int:
        return int(
            self.config_entry.options.get(CONF_LOOKBACK_DAYS, DEFAULT_LOOKBACK_DAYS)
        )

    @property
    def delivered_retention_days(self) -> int:
        return int(
            self.config_entry.options.get(
                CONF_DELIVERED_RETENTION_DAYS, DEFAULT_DELIVERED_RETENTION_DAYS
            )
        )

    @property
    def ship24_api_key(self) -> str:
        return str(self.config_entry.options.get(CONF_SHIP24_API_KEY, "")).strip()

    @property
    def ship24_webhook_secret(self) -> str:
        return str(
            self.config_entry.options.get(CONF_SHIP24_WEBHOOK_SECRET, "")
        ).strip()

    @property
    def ship24_poll_interval_minutes(self) -> int:
        return max(
            0,
            int(
                self.config_entry.options.get(
                    CONF_SHIP24_POLL_INTERVAL, DEFAULT_SHIP24_POLL_INTERVAL
                )
            ),
        )

    @property
    def ship24_enabled(self) -> bool:
        return self._ship24_client is not None

    @property
    def ship24_webhook_enabled(self) -> bool:
        return bool(
            self.config_entry.options.get(
                CONF_SHIP24_WEBHOOK_ENABLED, DEFAULT_SHIP24_WEBHOOK_ENABLED
            )
        )

    @property
    def active_parcels(self) -> list[Parcel]:
        return [
            p for p in self.data.parcels.values() if p.status != STATUS_DELIVERED
        ]

    async def async_load_storage(self) -> None:
        """Restore persisted parcels and last seen IMAP UID from HA storage."""
        stored = await self._store.async_load()
        if not stored:
            return

        self._last_seen_uid = int(stored.get("last_seen_uid", 0))
        raw_uv = stored.get("uidvalidity")
        self._uidvalidity = int(raw_uv) if raw_uv is not None else None

        parcels: dict[str, Parcel] = {}
        for item in stored.get("parcels", []):
            try:
                parcel = Parcel.from_dict(item)
            except (KeyError, ValueError, TypeError):
                continue
            parcels[parcel.tracking_number] = parcel

        raw_last = stored.get("last_update")
        last_update = datetime.fromisoformat(raw_last) if raw_last else None

        self.data = AusPostData(
            parcels=parcels,
            last_update=last_update,
            connected=False,
        )
        self._prune_expired_parcels()

    async def async_save_storage(self) -> None:
        """Persist current parcels and IMAP UID cursor."""
        await self._store.async_save(
            {
                "last_seen_uid": self._last_seen_uid,
                "uidvalidity": self._uidvalidity,
                "last_update": (
                    self.data.last_update.isoformat()
                    if self.data.last_update
                    else None
                ),
                "parcels": [p.to_dict() for p in self.data.parcels.values()],
            }
        )

    async def async_stop(self) -> None:
        """Signal background loops to shut down cleanly."""
        self._stop_event.set()
        self._ship24_wake_event.set()
        await self._client.async_disconnect()

    async def async_run_idle_loop(self) -> None:
        """Maintain a persistent IMAP IDLE connection with automatic reconnect."""
        backoff = IMAP_RECONNECT_INITIAL_SECONDS

        while not self._stop_event.is_set():
            try:
                await self._client.async_connect()
                backoff = IMAP_RECONNECT_INITIAL_SECONDS
                self._set_connected(True)

                if (
                    self._client.uidvalidity is not None
                    and self._uidvalidity is not None
                    and self._client.uidvalidity != self._uidvalidity
                ):
                    _LOGGER.info("IMAP UIDVALIDITY changed; resetting UID cursor")
                    self._last_seen_uid = 0
                if self._client.uidvalidity is not None:
                    self._uidvalidity = self._client.uidvalidity

                # Initial startup lookback OR catch-up since last_seen_uid
                if self._last_seen_uid == 0:
                    await self._async_initial_sync()
                else:
                    await self._async_process_new_uids(fire_events=True)

                # Pure event-driven IMAP IDLE loop
                while not self._stop_event.is_set():
                    await self._client.async_wait_for_new_mail()
                    if self._stop_event.is_set():
                        break
                    await self._async_process_new_uids(fire_events=True)

            except asyncio.CancelledError:
                break
            except AusPostAuthError as err:
                _LOGGER.error("IMAP authentication failed: %s", err)
                self._set_connected(False)
                self.config_entry.async_start_reauth(self.hass)
                break
            except (AusPostImapError, OSError, TimeoutError) as err:
                self._set_connected(False)
                _LOGGER.warning(
                    "AusPost IMAP connection interrupted (%s); reconnecting in %ss",
                    err,
                    backoff,
                )
            except Exception:  # noqa: BLE001
                self._set_connected(False)
                _LOGGER.exception(
                    "Unexpected error in AusPost IMAP IDLE loop; reconnecting in %ss",
                    backoff,
                )
            finally:
                await self._client.async_disconnect()

            if self._stop_event.is_set():
                break

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
            except TimeoutError:
                pass
            backoff = min(backoff * 2, IMAP_RECONNECT_MAX_SECONDS)

    async def async_run_ship24_poll_loop(self) -> None:
        """Conditionally poll Ship24 REST API only when active parcels exist.

        - Immediately registers newly discovered active parcels when woken by IMAP.
        - Polls active (non-delivered) parcels every `ship24_poll_interval_minutes`.
        - Makes zero API calls when no parcels are actively in progress.
        """
        if not self.ship24_enabled:
            return

        # On startup, catch up any active parcels restored from persistent storage
        if self.active_parcels and not self._stop_event.is_set():
            await self.async_poll_ship24_once(fire_events=True)

        while not self._stop_event.is_set():
            interval_minutes = self.ship24_poll_interval_minutes
            self._ship24_wake_event.clear()

            if interval_minutes > 0:
                timeout: float | None = interval_minutes * 60.0
            else:
                # Webhook-only mode: only wake to register newly discovered IMAP parcels
                timeout = None

            woken_early = False
            try:
                await asyncio.wait_for(
                    self._ship24_wake_event.wait(), timeout=timeout
                )
                woken_early = True
            except TimeoutError:
                woken_early = False
            except asyncio.CancelledError:
                break

            if self._stop_event.is_set():
                break

            if woken_early:
                # Register and fetch initial details for newly discovered active parcels
                await self.async_poll_ship24_once(
                    fire_events=True, only_unregistered=True
                )
            elif interval_minutes > 0:
                # Scheduled poll cycle — skipped automatically if no active parcels exist
                await self.async_poll_ship24_once(fire_events=True)

    async def async_poll_ship24_once(
        self,
        *,
        fire_events: bool = True,
        only_unregistered: bool = False,
    ) -> int:
        """Poll Ship24 once for active (non-delivered) parcels.

        Returns the number of parcels queried (0 when no active parcels exist).
        """
        if self._ship24_client is None:
            return 0

        async with self._ship24_poll_lock:
            targets = [
                p
                for p in self.active_parcels
                if not only_unregistered or not p.ship24_tracker_id
            ]
            if not targets:
                return 0

            queried = 0
            state_changed = False

            for idx, parcel in enumerate(targets):
                if self._stop_event.is_set():
                    break
                if idx > 0 and SHIP24_MIN_POLL_SPACING_SECONDS > 0:
                    try:
                        await asyncio.wait_for(
                            self._stop_event.wait(),
                            timeout=SHIP24_MIN_POLL_SPACING_SECONDS,
                        )
                        break
                    except TimeoutError:
                        pass

                try:
                    result = await self._ship24_client.async_track_parcel(
                        parcel.tracking_number,
                        tracker_id=parcel.ship24_tracker_id,
                        destination_postcode=extract_au_postcode(parcel.destination),
                        shipment_reference=parcel.sender,
                    )
                except Ship24AuthError as err:
                    _LOGGER.error("Ship24 API authentication failed: %s", err)
                    break
                except Ship24RateLimitError as err:
                    _LOGGER.warning("%s; deferring remaining parcels", err)
                    break
                except Ship24Error as err:
                    _LOGGER.warning(
                        "Ship24 tracking failed for %s: %s",
                        parcel.tracking_number,
                        err,
                    )
                    continue

                queried += 1
                if result is not None and self.apply_ship24_result(
                    result, fire_events=fire_events
                ):
                    state_changed = True

            if self._prune_expired_parcels():
                state_changed = True

            if state_changed:
                self.async_set_updated_data(self.data)
                await self.async_save_storage()

            return queried

    async def async_handle_ship24_webhook(self, payload: Any) -> int:
        """Process an incoming Ship24 webhook payload and fire stage events."""
        results = parse_ship24_payload(payload)
        if not results:
            return 0

        updated = 0
        for result in results:
            if self.apply_ship24_result(result, fire_events=True):
                updated += 1

        pruned = self._prune_expired_parcels()
        if updated or pruned:
            self.async_set_updated_data(self.data)
            await self.async_save_storage()

        return updated

    async def _async_initial_sync(self) -> None:
        """One-time lookback scan on first setup to seed existing parcels."""
        if self.lookback_days > 0:
            uids = await self._client.async_search_since(self.lookback_days)
            await self._async_process_uids(uids, fire_events=False)
            if uids:
                self._last_seen_uid = max(self._last_seen_uid, max(uids))
        if self._last_seen_uid == 0:
            self._last_seen_uid = await self._client.async_get_latest_uid()
        await self.async_save_storage()

        # Silently seed Ship24 tracker IDs and historical scan events without spamming alerts
        if self.ship24_enabled and self.active_parcels:
            await self.async_poll_ship24_once(
                fire_events=False, only_unregistered=True
            )

    async def _async_process_new_uids(self, *, fire_events: bool) -> None:
        """Fetch and inspect only messages newer than _last_seen_uid."""
        uids = await self._client.async_search_after_uid(self._last_seen_uid)
        if not uids:
            if self._prune_expired_parcels():
                self.async_set_updated_data(self.data)
                await self.async_save_storage()
            return
        await self._async_process_uids(uids, fire_events=fire_events)
        self._last_seen_uid = max(self._last_seen_uid, max(uids))
        await self.async_save_storage()

    async def _async_process_uids(
        self, uids: list[int], *, fire_events: bool
    ) -> None:
        """Pre-filter each UID by headers, then parse AusPost emails."""
        state_changed = False
        allow_fwd = self.allow_forwarded

        for uid in uids:
            if self._stop_event.is_set():
                break
            headers = await self._client.async_fetch_headers(uid)
            if not headers or not might_be_auspost_headers(
                headers, allow_forwarded=allow_fwd
            ):
                continue

            raw_email = await self._client.async_fetch_message(uid)
            if not raw_email:
                continue

            update = parse_auspost_email(raw_email, allow_forwarded=allow_fwd)
            if update is None:
                continue

            if self.apply_parcel_update(update, fire_event=fire_events):
                state_changed = True

        if self._prune_expired_parcels():
            state_changed = True

        if state_changed:
            self.async_set_updated_data(self.data)

    def apply_parcel_update(
        self, update: ParcelUpdate, *, fire_event: bool = True
    ) -> bool:
        """Apply a parsed IMAP ParcelUpdate to coordinator state and optionally fire HA event."""
        existing = self.data.parcels.get(update.tracking_number)
        previous_status = existing.status if existing else None

        if existing is None:
            parcel = Parcel(
                tracking_number=update.tracking_number,
                status=update.status,
                last_updated=update.timestamp,
                sender=update.sender,
                destination=update.destination,
                expected_delivery=update.expected_delivery,
                headline=update.headline,
                subject=update.subject,
                delivered_at=(
                    update.timestamp if update.status == STATUS_DELIVERED else None
                ),
                history=[
                    {
                        "status": update.status,
                        "timestamp": update.timestamp.isoformat(),
                        "source": "imap",
                        **(
                            {"headline": update.headline}
                            if update.headline
                            else {}
                        ),
                    }
                ],
                seen_message_ids=[update.message_id] if update.message_id else [],
            )
            self.data.parcels[update.tracking_number] = parcel
            changed = True
        else:
            parcel = existing
            changed = parcel.apply_update(update)

        if not changed:
            return False

        if (
            self.data.last_update is None
            or update.timestamp > self.data.last_update
        ):
            self.data.last_update = update.timestamp

        # Wake Ship24 loop immediately to register newly discovered active parcels
        if (
            fire_event
            and self.ship24_enabled
            and parcel.status != STATUS_DELIVERED
            and not parcel.ship24_tracker_id
        ):
            self._ship24_wake_event.set()

        if fire_event and parcel.status != previous_status:
            self.hass.bus.async_fire(
                EVENT_PARCEL_UPDATE,
                {
                    "tracking_number": parcel.tracking_number,
                    "sender": parcel.sender,
                    "status": parcel.status,
                    "previous_status": previous_status,
                    "headline": parcel.headline,
                    "destination": parcel.destination,
                    "expected_delivery": parcel.expected_delivery,
                    "source": "imap",
                    "timestamp": parcel.last_updated.isoformat(),
                },
            )

        return True

    def apply_ship24_result(
        self, result: Ship24TrackingResult, *, fire_events: bool = True
    ) -> bool:
        """Apply a Ship24 tracking snapshot and fire an HA event for every new scan stage."""
        existing = self.data.parcels.get(result.tracking_number)
        previous_status = existing.status if existing else None

        if existing is None:
            initial_ts = (
                result.events[0].timestamp
                if result.events
                else datetime.now(timezone.utc)
            )
            initial_status = (
                result.events[0].status
                if result.events and result.events[0].status != STATUS_UNKNOWN
                else (result.status or STATUS_LABEL_CREATED)
            )
            parcel = Parcel(
                tracking_number=result.tracking_number,
                status=initial_status,
                last_updated=initial_ts,
                courier=result.courier,
                ship24_tracker_id=result.tracker_id,
                expected_delivery=result.expected_delivery,
            )
            self.data.parcels[result.tracking_number] = parcel
            created = True
        else:
            parcel = existing
            created = False

        changed, new_events = parcel.apply_ship24_result(result)
        if not changed and not created:
            return False

        latest_ts = (
            new_events[-1].timestamp if new_events else parcel.last_updated
        )
        if self.data.last_update is None or latest_ts > self.data.last_update:
            self.data.last_update = latest_ts

        if fire_events:
            if new_events:
                running_prev = previous_status
                for ev in new_events:
                    ev_status = (
                        ev.status if ev.status != STATUS_UNKNOWN else parcel.status
                    )
                    self.hass.bus.async_fire(
                        EVENT_PARCEL_UPDATE,
                        {
                            "tracking_number": parcel.tracking_number,
                            "sender": parcel.sender,
                            "status": ev_status,
                            "previous_status": running_prev,
                            "headline": ev.description,
                            "event_description": ev.description,
                            "location": ev.location,
                            "destination": parcel.destination,
                            "expected_delivery": parcel.expected_delivery,
                            "courier": ev.courier or parcel.courier,
                            "source": ev.source,
                            "event_id": ev.event_id,
                            "timestamp": ev.timestamp.isoformat(),
                        },
                    )
                    running_prev = ev_status
            elif parcel.status != previous_status:
                self.hass.bus.async_fire(
                    EVENT_PARCEL_UPDATE,
                    {
                        "tracking_number": parcel.tracking_number,
                        "sender": parcel.sender,
                        "status": parcel.status,
                        "previous_status": previous_status,
                        "headline": parcel.last_event or parcel.headline,
                        "event_description": parcel.last_event,
                        "location": parcel.last_location,
                        "destination": parcel.destination,
                        "expected_delivery": parcel.expected_delivery,
                        "courier": parcel.courier,
                        "source": "ship24",
                        "timestamp": parcel.last_updated.isoformat(),
                    },
                )

        return True

    def _prune_expired_parcels(self) -> bool:
        """Remove delivered parcels older than delivered_retention_days."""
        cutoff = datetime.now(timezone.utc) - timedelta(
            days=self.delivered_retention_days
        )
        expired = [
            tracking
            for tracking, parcel in self.data.parcels.items()
            if parcel.status == STATUS_DELIVERED
            and (parcel.delivered_at or parcel.last_updated) < cutoff
        ]
        for tracking in expired:
            del self.data.parcels[tracking]
        return bool(expired)

    def _set_connected(self, connected: bool) -> None:
        if self.data.connected != connected:
            self.data.connected = connected
            self.async_set_updated_data(self.data)
