"""Sensor platform for Australia Post (AusPost) parcel tracking."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CONF_FOLDER,
    CONF_SHIP24_API_KEY,
    CONF_USERNAME,
    DEFAULT_FOLDER,
    DOMAIN,
    MANUFACTURER,
    MAX_SUMMARY_PARCELS,
    PARCEL_STATUSES,
    STATUS_ATTEMPTED_DELIVERY,
    STATUS_AWAITING_COLLECTION,
    STATUS_DELAYED,
    STATUS_DELIVERED,
    STATUS_IN_TRANSIT,
    STATUS_LABEL_CREATED,
    STATUS_OUT_FOR_DELIVERY,
    STATUS_WEVE_GOT_IT,
)
from .coordinator import AusPostConfigEntry, AusPostCoordinator, AusPostData
from .models import Parcel

PARALLEL_UPDATES = 0

_STATUS_ICONS: dict[str, str] = {
    STATUS_LABEL_CREATED: "mdi:tag-outline",
    STATUS_WEVE_GOT_IT: "mdi:package-variant-closed",
    STATUS_IN_TRANSIT: "mdi:truck-fast-outline",
    STATUS_OUT_FOR_DELIVERY: "mdi:truck-delivery",
    STATUS_AWAITING_COLLECTION: "mdi:store-clock-outline",
    STATUS_ATTEMPTED_DELIVERY: "mdi:home-alert-outline",
    STATUS_DELAYED: "mdi:clock-alert-outline",
    STATUS_DELIVERED: "mdi:package-check",
}


def _drop_none(data: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if v is not None}


def _active_parcels(data: AusPostData) -> list[Parcel]:
    return sorted(
        (p for p in data.parcels.values() if p.status != STATUS_DELIVERED),
        key=lambda p: p.last_updated,
        reverse=True,
    )


def _delivered_today_count(data: AusPostData) -> int:
    today = datetime.now().astimezone().date()
    count = 0
    for parcel in data.parcels.values():
        if parcel.status != STATUS_DELIVERED:
            continue
        delivered_ts = parcel.delivered_at or parcel.last_updated
        if delivered_ts.astimezone().date() == today:
            count += 1
    return count


def _active_parcels_attrs(data: AusPostData) -> dict[str, Any]:
    active = _active_parcels(data)
    attrs: dict[str, Any] = {
        "parcels": [
            _drop_none(
                {
                    "tracking_number": p.tracking_number,
                    "sender": p.sender,
                    "status": p.status,
                    "last_event": p.last_event,
                    "last_location": p.last_location,
                    "expected_delivery": p.expected_delivery,
                    "destination": p.destination,
                    "last_updated": p.last_updated.isoformat(),
                }
            )
            for p in active[:MAX_SUMMARY_PARCELS]
        ]
    }
    if len(active) > MAX_SUMMARY_PARCELS:
        attrs["truncated"] = True
    return attrs


@dataclass(frozen=True, kw_only=True)
class AusPostSummaryDescription(SensorEntityDescription):
    """Describe an AusPost summary sensor."""

    value_fn: Callable[[AusPostData], Any]
    attrs_fn: Callable[[AusPostData], dict[str, Any] | None] | None = None


SUMMARY_SENSORS: tuple[AusPostSummaryDescription, ...] = (
    AusPostSummaryDescription(
        key="active_parcels",
        translation_key="active_parcels",
        icon="mdi:package-variant-closed",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(_active_parcels(d)),
        attrs_fn=_active_parcels_attrs,
    ),
    AusPostSummaryDescription(
        key="out_for_delivery",
        translation_key="out_for_delivery",
        icon="mdi:truck-delivery",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: sum(
            1 for p in d.parcels.values() if p.status == STATUS_OUT_FOR_DELIVERY
        ),
    ),
    AusPostSummaryDescription(
        key="awaiting_collection",
        translation_key="awaiting_collection",
        icon="mdi:store-clock-outline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: sum(
            1 for p in d.parcels.values() if p.status == STATUS_AWAITING_COLLECTION
        ),
    ),
    AusPostSummaryDescription(
        key="delivered_today",
        translation_key="delivered_today",
        icon="mdi:package-check",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_delivered_today_count,
    ),
    AusPostSummaryDescription(
        key="last_update",
        translation_key="last_update",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.last_update,
    ),
)


def _build_device_info(entry: AusPostConfigEntry) -> DeviceInfo:
    username = entry.data.get(CONF_USERNAME, "Mailbox")
    folder = entry.data.get(CONF_FOLDER, DEFAULT_FOLDER)
    has_ship24 = bool(str(entry.options.get(CONF_SHIP24_API_KEY, "")).strip())
    mode = "IMAP IDLE + Ship24" if has_ship24 else "IMAP IDLE"
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=f"AusPost ({username})",
        manufacturer=MANUFACTURER,
        model=f"{mode} ({folder})",
        entry_type=DeviceEntryType.SERVICE,
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AusPostConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up AusPost summary sensors and dynamic per-parcel sensors."""
    coordinator = entry.runtime_data
    known_tracking: set[str] = set()

    # Add static summary sensors immediately
    async_add_entities(
        AusPostSummarySensor(coordinator, entry, desc) for desc in SUMMARY_SENSORS
    )

    @callback
    def _async_discover_parcels() -> None:
        new_entities: list[SensorEntity] = []
        for tracking_number in coordinator.data.parcels:
            if tracking_number in known_tracking:
                continue
            known_tracking.add(tracking_number)
            new_entities.append(
                AusPostParcelSensor(coordinator, entry, tracking_number)
            )
        if new_entities:
            async_add_entities(new_entities)

    _async_discover_parcels()
    entry.async_on_unload(coordinator.async_add_listener(_async_discover_parcels))


class AusPostSummarySensor(CoordinatorEntity[AusPostCoordinator], SensorEntity):
    """Account-level AusPost summary sensor."""

    entity_description: AusPostSummaryDescription
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: AusPostCoordinator,
        entry: AusPostConfigEntry,
        description: AusPostSummaryDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = _build_device_info(entry)

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator.data)


class AusPostParcelSensor(CoordinatorEntity[AusPostCoordinator], SensorEntity):
    """Dynamic sensor representing a single Australia Post parcel."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = PARCEL_STATUSES
    _attr_translation_key = "parcel"

    def __init__(
        self,
        coordinator: AusPostCoordinator,
        entry: AusPostConfigEntry,
        tracking_number: str,
    ) -> None:
        super().__init__(coordinator)
        self._tracking_number = tracking_number
        self._attr_unique_id = f"{entry.entry_id}_parcel_{tracking_number}"
        self._attr_device_info = _build_device_info(entry)

    @property
    def _parcel(self) -> Parcel | None:
        return self.coordinator.data.parcels.get(self._tracking_number)

    @property
    def name(self) -> str:
        parcel = self._parcel
        if parcel is not None:
            return parcel.display_name
        return f"Parcel {self._tracking_number}"

    @property
    def available(self) -> bool:
        return super().available and self._parcel is not None

    @property
    def icon(self) -> str:
        parcel = self._parcel
        if parcel is None:
            return "mdi:package-variant"
        return _STATUS_ICONS.get(parcel.status, "mdi:package-variant")

    @property
    def native_value(self) -> str | None:
        parcel = self._parcel
        return parcel.status if parcel else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        parcel = self._parcel
        if parcel is None:
            return None
        return _drop_none(
            {
                "tracking_number": parcel.tracking_number,
                "sender": parcel.sender,
                "destination": parcel.destination,
                "expected_delivery": parcel.expected_delivery,
                "headline": parcel.headline,
                "subject": parcel.subject,
                "last_event": parcel.last_event,
                "last_location": parcel.last_location,
                "courier": parcel.courier,
                "ship24_tracker_id": parcel.ship24_tracker_id,
                "last_updated": parcel.last_updated.isoformat(),
                "delivered_at": (
                    parcel.delivered_at.isoformat() if parcel.delivered_at else None
                ),
                "history": parcel.history,
            }
        )
