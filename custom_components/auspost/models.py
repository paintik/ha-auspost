"""Data models for Australia Post parcel tracking (IMAP + Ship24)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .const import MAX_PARCEL_HISTORY, STATUS_DELIVERED, STATUS_UNKNOWN


@dataclass(frozen=True, slots=True)
class ParcelUpdate:
    """Single parsed Australia Post notification email."""

    tracking_number: str
    status: str
    timestamp: datetime
    headline: str | None = None
    subject: str | None = None
    sender: str | None = None
    destination: str | None = None
    expected_delivery: str | None = None
    message_id: str | None = None


@dataclass(frozen=True, slots=True)
class TrackingEvent:
    """Single granular carrier scan event (e.g. from Ship24 REST API or webhook)."""

    event_id: str
    status: str
    timestamp: datetime
    description: str
    location: str | None = None
    status_milestone: str | None = None
    status_code: str | None = None
    courier: str | None = None
    source: str = "ship24"


@dataclass(frozen=True, slots=True)
class Ship24TrackingResult:
    """Parsed Ship24 tracking snapshot for a single shipment."""

    tracking_number: str
    tracker_id: str | None = None
    status: str | None = None
    courier: str | None = None
    expected_delivery: str | None = None
    events: tuple[TrackingEvent, ...] = ()


@dataclass(slots=True)
class Parcel:
    """Current consolidated state of a tracked Australia Post parcel."""

    tracking_number: str
    status: str
    last_updated: datetime
    sender: str | None = None
    destination: str | None = None
    expected_delivery: str | None = None
    headline: str | None = None
    subject: str | None = None
    last_event: str | None = None
    last_location: str | None = None
    courier: str | None = None
    ship24_tracker_id: str | None = None
    delivered_at: datetime | None = None
    history: list[dict[str, str]] = field(default_factory=list)
    seen_message_ids: list[str] = field(default_factory=list)
    seen_event_ids: list[str] = field(default_factory=list)

    @property
    def display_name(self) -> str:
        """Human-friendly sensor name for this parcel."""
        if self.sender:
            return f"{self.sender} ({self.tracking_number})"
        return f"Parcel {self.tracking_number}"

    def apply_update(self, update: ParcelUpdate) -> bool:
        """Merge a parsed email update into this parcel.

        Returns True if the parcel state meaningfully changed.
        Handles out-of-order emails safely by only advancing status when
        update.timestamp >= self.last_updated.
        """
        if update.message_id and update.message_id in self.seen_message_ids:
            return False

        if update.message_id:
            self.seen_message_ids.append(update.message_id)
            if len(self.seen_message_ids) > MAX_PARCEL_HISTORY * 2:
                self.seen_message_ids = self.seen_message_ids[-MAX_PARCEL_HISTORY * 2 :]

        changed = False

        # Backfill missing metadata even from older emails
        if not self.sender and update.sender:
            self.sender = update.sender
            changed = True
        if not self.destination and update.destination:
            self.destination = update.destination
            changed = True
        if not self.expected_delivery and update.expected_delivery and self.status != STATUS_DELIVERED:
            self.expected_delivery = update.expected_delivery
            changed = True

        # Record event in chronological history
        entry: dict[str, str] = {
            "status": update.status,
            "timestamp": update.timestamp.isoformat(),
            "source": "imap",
        }
        if update.headline:
            entry["headline"] = update.headline
        if entry not in self.history:
            self.history.append(entry)
            self._trim_history()

        if update.status == STATUS_DELIVERED and (
            self.delivered_at is None or update.timestamp > self.delivered_at
        ):
            self.delivered_at = update.timestamp

        # Only advance current status/fields if this email is newer or equal
        if update.timestamp >= self.last_updated:
            if update.status != self.status and (
                self.status != STATUS_DELIVERED or update.status == STATUS_DELIVERED
            ):
                self.status = update.status
                changed = True
            if update.sender and update.sender != self.sender:
                self.sender = update.sender
                changed = True
            if update.destination and update.destination != self.destination:
                self.destination = update.destination
                changed = True
            if update.expected_delivery and self.status != STATUS_DELIVERED:
                if update.expected_delivery != self.expected_delivery:
                    self.expected_delivery = update.expected_delivery
                    changed = True
            elif update.status == STATUS_DELIVERED and self.expected_delivery:
                self.expected_delivery = None
            if update.headline:
                self.headline = update.headline
            if update.subject:
                self.subject = update.subject
            if update.timestamp > self.last_updated:
                self.last_updated = update.timestamp
                changed = True

        return changed

    def apply_ship24_result(
        self, result: Ship24TrackingResult
    ) -> tuple[bool, list[TrackingEvent]]:
        """Merge a Ship24 tracking snapshot into this parcel.

        Returns `(changed, new_events)` where `new_events` is the chronologically
        ordered list of previously unseen scan events.
        """
        changed = False
        new_events: list[TrackingEvent] = []

        if result.tracker_id and result.tracker_id != self.ship24_tracker_id:
            self.ship24_tracker_id = result.tracker_id
            changed = True

        if result.courier and result.courier != self.courier:
            self.courier = result.courier
            changed = True

        if (
            result.expected_delivery
            and self.status != STATUS_DELIVERED
            and result.expected_delivery != self.expected_delivery
        ):
            self.expected_delivery = result.expected_delivery
            changed = True

        sorted_events = sorted(result.events, key=lambda e: e.timestamp)
        for ev in sorted_events:
            if ev.event_id in self.seen_event_ids:
                continue

            self.seen_event_ids.append(ev.event_id)
            if len(self.seen_event_ids) > MAX_PARCEL_HISTORY * 4:
                self.seen_event_ids = self.seen_event_ids[-MAX_PARCEL_HISTORY * 4 :]

            new_events.append(ev)
            changed = True

            entry: dict[str, str] = {
                "status": ev.status,
                "timestamp": ev.timestamp.isoformat(),
                "description": ev.description,
                "source": ev.source,
                "event_id": ev.event_id,
            }
            if ev.location:
                entry["location"] = ev.location
            if entry not in self.history:
                self.history.append(entry)

            if ev.courier and not self.courier:
                self.courier = ev.courier

            if ev.status == STATUS_DELIVERED and (
                self.delivered_at is None or ev.timestamp > self.delivered_at
            ):
                self.delivered_at = ev.timestamp
                self.expected_delivery = None

            # Update latest event/location/status when scan is newer or backfilling first scan
            if ev.timestamp >= self.last_updated:
                if (
                    ev.status != STATUS_UNKNOWN
                    and ev.status != self.status
                    and (self.status != STATUS_DELIVERED or ev.status == STATUS_DELIVERED)
                ):
                    self.status = ev.status
                self.last_event = ev.description
                self.headline = ev.description
                if ev.location:
                    self.last_location = ev.location
                if ev.timestamp > self.last_updated:
                    self.last_updated = ev.timestamp
            elif self.last_event is None:
                self.last_event = ev.description
                if ev.location and self.last_location is None:
                    self.last_location = ev.location

        if new_events:
            self._trim_history()

        # Apply macro shipment status if it advances to delivered (or fills unknown)
        if result.status and result.status != STATUS_UNKNOWN:
            if result.status == STATUS_DELIVERED and self.status != STATUS_DELIVERED:
                self.status = STATUS_DELIVERED
                self.expected_delivery = None
                if self.delivered_at is None:
                    self.delivered_at = (
                        sorted_events[-1].timestamp
                        if sorted_events
                        else self.last_updated
                    )
                changed = True
            elif self.status == STATUS_UNKNOWN:
                self.status = result.status
                changed = True

        return changed, new_events

    def _trim_history(self) -> None:
        self.history.sort(key=lambda item: item["timestamp"])
        if len(self.history) > MAX_PARCEL_HISTORY:
            self.history = self.history[-MAX_PARCEL_HISTORY:]

    def to_dict(self) -> dict[str, Any]:
        """Serialize parcel for HA persistent storage."""
        return {
            "tracking_number": self.tracking_number,
            "status": self.status,
            "last_updated": self.last_updated.isoformat(),
            "sender": self.sender,
            "destination": self.destination,
            "expected_delivery": self.expected_delivery,
            "headline": self.headline,
            "subject": self.subject,
            "last_event": self.last_event,
            "last_location": self.last_location,
            "courier": self.courier,
            "ship24_tracker_id": self.ship24_tracker_id,
            "delivered_at": self.delivered_at.isoformat() if self.delivered_at else None,
            "history": self.history,
            "seen_message_ids": self.seen_message_ids,
            "seen_event_ids": self.seen_event_ids,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Parcel:
        """Restore parcel from HA persistent storage."""
        return cls(
            tracking_number=str(data["tracking_number"]),
            status=str(data["status"]),
            last_updated=datetime.fromisoformat(data["last_updated"]),
            sender=data.get("sender"),
            destination=data.get("destination"),
            expected_delivery=data.get("expected_delivery"),
            headline=data.get("headline"),
            subject=data.get("subject"),
            last_event=data.get("last_event"),
            last_location=data.get("last_location"),
            courier=data.get("courier"),
            ship24_tracker_id=data.get("ship24_tracker_id"),
            delivered_at=(
                datetime.fromisoformat(data["delivered_at"])
                if data.get("delivered_at")
                else None
            ),
            history=list(data.get("history", [])),
            seen_message_ids=list(data.get("seen_message_ids", [])),
            seen_event_ids=list(data.get("seen_event_ids", [])),
        )
