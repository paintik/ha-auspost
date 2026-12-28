"""Data models for Australia Post parcel tracking."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .const import MAX_PARCEL_HISTORY, STATUS_DELIVERED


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
    delivered_at: datetime | None = None
    history: list[dict[str, str]] = field(default_factory=list)
    seen_message_ids: list[str] = field(default_factory=list)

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
        if not self.expected_delivery and update.expected_delivery:
            self.expected_delivery = update.expected_delivery
            changed = True

        # Record event in chronological history
        entry = {
            "status": update.status,
            "timestamp": update.timestamp.isoformat(),
        }
        if update.headline:
            entry["headline"] = update.headline
        if entry not in self.history:
            self.history.append(entry)
            self.history.sort(key=lambda item: item["timestamp"])
            if len(self.history) > MAX_PARCEL_HISTORY:
                self.history = self.history[-MAX_PARCEL_HISTORY:]

        if update.status == STATUS_DELIVERED and (
            self.delivered_at is None or update.timestamp > self.delivered_at
        ):
            self.delivered_at = update.timestamp

        # Only advance current status/fields if this email is newer or equal
        if update.timestamp >= self.last_updated:
            if update.status != self.status:
                self.status = update.status
                changed = True
            if update.sender and update.sender != self.sender:
                self.sender = update.sender
                changed = True
            if update.destination and update.destination != self.destination:
                self.destination = update.destination
                changed = True
            if update.expected_delivery:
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
            "delivered_at": self.delivered_at.isoformat() if self.delivered_at else None,
            "history": self.history,
            "seen_message_ids": self.seen_message_ids,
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
            delivered_at=(
                datetime.fromisoformat(data["delivered_at"])
                if data.get("delivered_at")
                else None
            ),
            history=list(data.get("history", [])),
            seen_message_ids=list(data.get("seen_message_ids", [])),
        )
