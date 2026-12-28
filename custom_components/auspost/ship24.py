"""Ship24 REST API v1 client and webhook payload parser for Australia Post."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import hmac
import logging
import re
from typing import Any
from urllib.parse import quote

import aiohttp

from .const import (
    SHIP24_API_BASE_URL,
    SHIP24_COURIER_AUSPOST,
    SHIP24_REQUEST_TIMEOUT,
    STATUS_ATTEMPTED_DELIVERY,
    STATUS_AWAITING_COLLECTION,
    STATUS_DELAYED,
    STATUS_DELIVERED,
    STATUS_IN_TRANSIT,
    STATUS_LABEL_CREATED,
    STATUS_OUT_FOR_DELIVERY,
    STATUS_UNKNOWN,
    STATUS_WEVE_GOT_IT,
)
from .models import Ship24TrackingResult, TrackingEvent

_LOGGER = logging.getLogger(__name__)

_POSTCODE_RE = re.compile(r"\b(\d{4})\b")

_MILESTONE_MAP: dict[str, str] = {
    "info_received": STATUS_LABEL_CREATED,
    "pending": STATUS_LABEL_CREATED,
    "in_transit": STATUS_IN_TRANSIT,
    "transit": STATUS_IN_TRANSIT,
    "out_for_delivery": STATUS_OUT_FOR_DELIVERY,
    "available_for_pickup": STATUS_AWAITING_COLLECTION,
    "pickup": STATUS_AWAITING_COLLECTION,
    "failed_attempt": STATUS_ATTEMPTED_DELIVERY,
    "exception": STATUS_DELAYED,
    "delivered": STATUS_DELIVERED,
}

_WEVE_GOT_IT_HINTS: tuple[str, ...] = (
    "received by australia post",
    "we've got it",
    "lodged",
    "picked up",
)

_ATTEMPTED_HINTS: tuple[str, ...] = (
    "attempted",
    "missed you",
    "unable to deliver",
    "couldn't deliver",
)

_AWAITING_HINTS: tuple[str, ...] = (
    "awaiting collection",
    "ready to collect",
    "ready for collection",
    "available for pickup",
    "parcel locker",
)


class Ship24Error(Exception):
    """Base error for Ship24 REST API issues."""


class Ship24AuthError(Ship24Error):
    """Raised when Ship24 API key is rejected (401/403)."""


class Ship24RateLimitError(Ship24Error):
    """Raised when Ship24 returns HTTP 429 Too Many Requests."""


def extract_au_postcode(destination: str | None) -> str | None:
    """Extract a 4-digit Australian postcode from a destination string if present."""
    if not destination:
        return None
    match = _POSTCODE_RE.search(destination)
    return match.group(1) if match else None


def verify_ship24_webhook_auth(
    auth_header: str | None, expected_secret: str
) -> bool:
    """Validate Ship24's `Authorization: Bearer <secret>` header in constant time."""
    secret = expected_secret.strip()
    if not secret:
        return True
    if not auth_header:
        return False

    parts = auth_header.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return False
    return hmac.compare_digest(parts[1].strip(), secret)


def map_ship24_status(
    milestone: str | None,
    status_code: str | None = None,
    description: str | None = None,
) -> str:
    """Map Ship24 statusMilestone / statusCode / description to canonical AusPost status."""
    norm_milestone = (milestone or "").strip().lower()
    norm_code = (status_code or "").strip().lower()
    norm_desc = (description or "").strip().lower()

    mapped = _MILESTONE_MAP.get(norm_milestone)
    if mapped == STATUS_IN_TRANSIT and any(h in norm_desc for h in _WEVE_GOT_IT_HINTS):
        return STATUS_WEVE_GOT_IT
    if mapped == STATUS_DELAYED:
        if any(h in norm_desc for h in _ATTEMPTED_HINTS) or "attempt" in norm_code:
            return STATUS_ATTEMPTED_DELIVERY
        if any(h in norm_desc for h in _AWAITING_HINTS):
            return STATUS_AWAITING_COLLECTION
    if mapped is not None:
        return mapped

    # Fallback on statusCode / description if milestone is missing or unfamiliar
    if "delivered" in norm_code or "delivered" in norm_desc:
        return STATUS_DELIVERED
    if "out_for_delivery" in norm_code or "onboard for delivery" in norm_desc:
        return STATUS_OUT_FOR_DELIVERY
    if "available_for_pickup" in norm_code or any(
        h in norm_desc for h in _AWAITING_HINTS
    ):
        return STATUS_AWAITING_COLLECTION
    if "failed_attempt" in norm_code or any(h in norm_desc for h in _ATTEMPTED_HINTS):
        return STATUS_ATTEMPTED_DELIVERY
    if "delay" in norm_code or "delay" in norm_desc or "exception" in norm_code:
        return STATUS_DELAYED
    if "transit" in norm_code or "facility" in norm_desc or "in transit" in norm_desc:
        return STATUS_IN_TRANSIT
    if "info_received" in norm_code or "shipping information" in norm_desc:
        return STATUS_LABEL_CREATED
    return STATUS_UNKNOWN


def _parse_iso_datetime(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_expected_delivery(raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    dt = _parse_iso_datetime(raw)
    if dt is not None:
        return dt.date().isoformat()
    return raw.strip()


def _extract_courier(shipment: dict[str, Any], events: list[dict[str, Any]]) -> str | None:
    raw_courier = shipment.get("courierCode")
    if isinstance(raw_courier, list) and raw_courier:
        first = str(raw_courier[0]).strip()
        if first:
            return first
    elif isinstance(raw_courier, str) and raw_courier.strip():
        return raw_courier.strip()

    for ev in events:
        if isinstance(ev, dict):
            code = ev.get("courierCode")
            if isinstance(code, str) and code.strip():
                return code.strip()
    return None


def parse_ship24_tracking_item(item: dict[str, Any]) -> Ship24TrackingResult | None:
    """Parse a single element of Ship24's `trackings` list."""
    if not isinstance(item, dict):
        return None

    tracker = item.get("tracker") if isinstance(item.get("tracker"), dict) else {}
    shipment = item.get("shipment") if isinstance(item.get("shipment"), dict) else {}
    raw_events = item.get("events") if isinstance(item.get("events"), list) else []
    stats = item.get("statistics") if isinstance(item.get("statistics"), dict) else {}

    tracking_number = (
        tracker.get("trackingNumber")
        or shipment.get("trackingNumber")
        or (
            raw_events[0].get("trackingNumber")
            if raw_events and isinstance(raw_events[0], dict)
            else None
        )
    )
    if not isinstance(tracking_number, str) or not tracking_number.strip():
        return None
    tracking_number = tracking_number.strip().upper()

    tracker_id = tracker.get("trackerId")
    if not isinstance(tracker_id, str) or not tracker_id.strip():
        tracker_id = None
    else:
        tracker_id = tracker_id.strip()

    courier = _extract_courier(shipment, raw_events)

    delivery = shipment.get("delivery") if isinstance(shipment.get("delivery"), dict) else {}
    timestamps = stats.get("timestamps") if isinstance(stats.get("timestamps"), dict) else {}
    expected_delivery = _format_expected_delivery(
        delivery.get("estimatedDeliveryDate")
        or timestamps.get("predictedDeliveryDatetime")
    )

    shipment_milestone = shipment.get("statusMilestone")
    shipment_code = shipment.get("statusCode")
    shipment_status_text = shipment.get("status")
    shipment_status: str | None = None
    if shipment_milestone or shipment_code or shipment_status_text:
        mapped = map_ship24_status(
            shipment_milestone, shipment_code, shipment_status_text
        )
        if mapped != STATUS_UNKNOWN:
            shipment_status = mapped

    parsed_events: list[TrackingEvent] = []
    for raw_ev in raw_events:
        if not isinstance(raw_ev, dict):
            continue
        desc = raw_ev.get("status")
        if not isinstance(desc, str) or not desc.strip():
            desc = raw_ev.get("statusCode") or raw_ev.get("statusMilestone") or "Tracking update"
        desc = str(desc).strip()

        ev_ts = _parse_iso_datetime(
            raw_ev.get("occurrenceDatetime") or raw_ev.get("datetime")
        )
        if ev_ts is None:
            ev_ts = datetime.now(timezone.utc)

        ev_location = raw_ev.get("location")
        location = (
            ev_location.strip()
            if isinstance(ev_location, str) and ev_location.strip()
            else None
        )

        ev_milestone = (
            str(raw_ev["statusMilestone"]).strip()
            if raw_ev.get("statusMilestone")
            else None
        )
        ev_code = (
            str(raw_ev["statusCode"]).strip() if raw_ev.get("statusCode") else None
        )
        ev_courier = (
            str(raw_ev["courierCode"]).strip()
            if raw_ev.get("courierCode")
            else courier
        )

        raw_id = raw_ev.get("eventId")
        if isinstance(raw_id, str) and raw_id.strip():
            event_id = raw_id.strip()
        else:
            event_id = f"{ev_ts.isoformat()}|{desc}|{location or ''}"

        ev_status = map_ship24_status(ev_milestone, ev_code, desc)
        parsed_events.append(
            TrackingEvent(
                event_id=event_id,
                status=ev_status,
                timestamp=ev_ts,
                description=desc,
                location=location,
                status_milestone=ev_milestone,
                status_code=ev_code,
                courier=ev_courier,
                source="ship24",
            )
        )

    parsed_events.sort(key=lambda e: e.timestamp)

    return Ship24TrackingResult(
        tracking_number=tracking_number,
        tracker_id=tracker_id,
        status=shipment_status,
        courier=courier,
        expected_delivery=expected_delivery,
        events=tuple(parsed_events),
    )


def parse_ship24_payload(payload: Any) -> list[Ship24TrackingResult]:
    """Parse either a Ship24 REST API response or a Ship24 webhook payload."""
    if not isinstance(payload, dict):
        return []

    trackings: Any = None
    if isinstance(payload.get("trackings"), list):
        trackings = payload["trackings"]
    elif isinstance(payload.get("data"), dict):
        data = payload["data"]
        if isinstance(data.get("trackings"), list):
            trackings = data["trackings"]
        elif isinstance(data.get("tracker"), dict):
            trackings = [{"tracker": data["tracker"]}]

    if not isinstance(trackings, list):
        return []

    results: list[Ship24TrackingResult] = []
    for item in trackings:
        parsed = parse_ship24_tracking_item(item)
        if parsed is not None:
            results.append(parsed)
    return results


class Ship24Client:
    """Async REST client for Ship24 Tracking API v1."""

    def __init__(
        self,
        api_key: str,
        session: aiohttp.ClientSession,
        *,
        base_url: str = SHIP24_API_BASE_URL,
    ) -> None:
        self._api_key = api_key.strip()
        self._session = session
        self._base_url = base_url.rstrip("/")

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    async def async_track_parcel(
        self,
        tracking_number: str,
        *,
        tracker_id: str | None = None,
        destination_postcode: str | None = None,
        shipment_reference: str | None = None,
    ) -> Ship24TrackingResult | None:
        """Fetch latest tracking results for a parcel, creating a tracker if needed."""
        normalized = tracking_number.strip().upper()

        # 1. If we already have Ship24's trackerId, poll results directly (no new tracker created)
        if tracker_id:
            status_code, body = await self._async_request(
                "GET",
                f"/trackers/{quote(tracker_id, safe='')}/results",
            )
            if status_code == 200:
                return _select_result(parse_ship24_payload(body), normalized)
            if status_code != 404:
                self._raise_for_status(status_code, body)
            _LOGGER.debug(
                "Ship24 tracker %s returned 404; re-registering %s",
                tracker_id,
                normalized,
            )

        # 2. Create tracker and synchronously get results in one call
        payload: dict[str, Any] = {
            "trackingNumber": normalized,
            "courierCode": [SHIP24_COURIER_AUSPOST],
            "destinationCountryCode": "AU",
        }
        if destination_postcode:
            payload["destinationPostCode"] = destination_postcode
        if shipment_reference:
            payload["shipmentReference"] = shipment_reference[:100]

        status_code, body = await self._async_request(
            "POST",
            "/trackers/track",
            json_body=payload,
        )
        if status_code in (200, 201):
            return _select_result(parse_ship24_payload(body), normalized)

        # If Ship24 reports the tracker already exists, query by tracking number
        if status_code in (400, 409):
            search_code, search_body = await self._async_request(
                "GET",
                f"/trackers/search/{quote(normalized, safe='')}/results",
            )
            if search_code == 200:
                return _select_result(parse_ship24_payload(search_body), normalized)
            self._raise_for_status(search_code, search_body)

        self._raise_for_status(status_code, body)
        return None

    async def _async_request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
    ) -> tuple[int, Any]:
        url = f"{self._base_url}{path}"
        timeout = aiohttp.ClientTimeout(total=SHIP24_REQUEST_TIMEOUT)
        try:
            async with self._session.request(
                method,
                url,
                headers=self._headers(),
                json=json_body,
                timeout=timeout,
            ) as resp:
                try:
                    data = await resp.json(content_type=None)
                except Exception:  # noqa: BLE001
                    data = await resp.text()
                return resp.status, data
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise Ship24Error(f"Ship24 request failed: {err}") from err

    @staticmethod
    def _raise_for_status(status_code: int, body: Any) -> None:
        if status_code in (401, 403):
            raise Ship24AuthError(f"Ship24 authentication failed (HTTP {status_code})")
        if status_code == 429:
            raise Ship24RateLimitError("Ship24 rate limit exceeded (HTTP 429)")
        raise Ship24Error(f"Ship24 API error (HTTP {status_code}): {body}")


def _select_result(
    results: list[Ship24TrackingResult], tracking_number: str
) -> Ship24TrackingResult | None:
    for res in results:
        if res.tracking_number == tracking_number:
            return res
    return results[0] if results else None
