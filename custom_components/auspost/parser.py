"""Pure-Python Australia Post email verifier and parser."""

from __future__ import annotations

from datetime import datetime, timezone
import email
from email import policy
from email.message import EmailMessage
from email.utils import getaddresses, parsedate_to_datetime
import html
from html.parser import HTMLParser
import re

from .const import (
    AUSPOST_DOMAINS,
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
from .models import ParcelUpdate

_SENDER_HEADERS = ("From", "Reply-To", "Return-Path", "X-Return-Path", "Resent-From")

_FORWARDED_SUBJECT_HINTS = (
    "auspost",
    "australia post",
    "your parcel",
    "parcel from",
    "being prepared by the sender",
    "is on its way",
    "coming today",
    "out for delivery",
    "ready to collect",
    "awaiting collection",
    "has been delivered",
    "delivery update",
    "delivery delayed",
    "we missed you",
)

_AUSPOST_BODY_MARKERS = (
    "notifications.auspost.com.au",
    "email.auspost.com.au",
    "auspost.com.au",
    "480 swan street, richmond vic 3121",
    "australia post",
)

_TRACKING_RE = re.compile(
    r"(?:tracking\s+number|article\s+id|consignment\s+number)\s*:?\s*([A-Z0-9]{6,40})",
    re.IGNORECASE,
)
_SENDER_CARD_RE = re.compile(
    r"(?:^|\n)\s*From\s+([^\n]+?)\s*(?:\n|\s)+Tracking\s+number\s*:",
    re.IGNORECASE,
)
_SENDER_SUBJECT_RE = re.compile(
    r"your\s+parcel\s+from\s+(.+?)\s+(?:is|has|will|was|arrived|could)\b",
    re.IGNORECASE,
)
_DESTINATION_RE = re.compile(
    r"(?:delivering|delivered)\s+to\s*:\s*([^\n]+)",
    re.IGNORECASE,
)
_EXPECTED_RE = re.compile(
    r"expected\s+delivery\s*:\s*([^\n]+)",
    re.IGNORECASE,
)
_EXPECTED_PREHEADER_RE = re.compile(
    r"expected\s+delivery\s+(.+?)\.?$",
    re.IGNORECASE,
)

# Ordered from most specific/terminal to earliest stages
_STATUS_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        STATUS_DELIVERED,
        (
            "delivered",
            "has been delivered",
            "left in a safe place",
            "parcel has been collected",
            "collected from",
        ),
    ),
    (
        STATUS_AWAITING_COLLECTION,
        (
            "ready to collect",
            "ready for collection",
            "awaiting collection",
            "waiting for collection",
            "ready at your",
            "ready for pick up",
            "ready for pickup",
        ),
    ),
    (
        STATUS_ATTEMPTED_DELIVERY,
        (
            "we missed you",
            "attempted delivery",
            "couldn't deliver",
            "unable to deliver",
            "delivery attempted",
        ),
    ),
    (
        STATUS_OUT_FOR_DELIVERY,
        (
            "it's coming today",
            "coming today",
            "arriving today",
            "out for delivery",
            "onboard for delivery",
            "on board for delivery",
        ),
    ),
    (
        STATUS_DELAYED,
        (
            "delayed",
            "running behind",
            "delay",
            "taking a little longer",
        ),
    ),
    (
        STATUS_IN_TRANSIT,
        (
            "it's on its way",
            "on its way",
            "in transit",
            "processed through",
            "arrived at facility",
        ),
    ),
    (
        STATUS_WEVE_GOT_IT,
        (
            "we've got it",
            "we have your parcel",
            "received by australia post",
            "lodged",
        ),
    ),
    (
        STATUS_LABEL_CREATED,
        (
            "label created",
            "being prepared by the sender",
            "shipping information received",
            "shipping info received",
            "sender is preparing",
        ),
    ),
)


class _AusPostHTMLParser(HTMLParser):
    """Extract clean readable text, <h1> headings, and preheader from AusPost HTML."""

    _BLOCK_TAGS = frozenset({"tr", "p", "div", "br", "li", "h1", "h2", "h3", "h4"})
    _SKIP_TAGS = frozenset({"style", "script", "title", "head"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_h1 = False
        self._in_preheader = False
        self._h1_buf: list[str] = []
        self._preheader_buf: list[str] = []
        self._text_parts: list[str] = []
        self.headings: list[str] = []
        self.preheaders: list[str] = []

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        tag = tag.lower()
        if tag in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag in self._BLOCK_TAGS:
            self._text_parts.append("\n")
        elif tag in ("td", "th"):
            self._text_parts.append(" ")
        if tag == "h1":
            self._in_h1 = True
            self._h1_buf = []
        attr_dict = dict(attrs)
        classes = (attr_dict.get("class") or "").lower().split()
        if "preheader" in classes and tag == "span":
            self._in_preheader = True
            self._preheader_buf = []

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if tag == "h1" and self._in_h1:
            self._in_h1 = False
            heading = _collapse_spaces("".join(self._h1_buf))
            if heading:
                self.headings.append(heading)
        if tag == "span" and self._in_preheader:
            self._in_preheader = False
            pre = _collapse_spaces("".join(self._preheader_buf))
            if pre:
                self.preheaders.append(pre)
        if tag in self._BLOCK_TAGS:
            self._text_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._in_h1:
            self._h1_buf.append(data)
        if self._in_preheader:
            self._preheader_buf.append(data)
        self._text_parts.append(data)

    @property
    def text(self) -> str:
        raw = "".join(self._text_parts).replace("\xa0", " ")
        lines = [_collapse_spaces(line) for line in raw.splitlines()]
        return "\n".join(line for line in lines if line)


def _collapse_spaces(value: str) -> str:
    return re.sub(r"[ \t\r\f\v]+", " ", html.unescape(value)).strip()


def _has_auspost_sender_header(msg: EmailMessage) -> bool:
    """Return True if any sender-related header uses an official AusPost domain."""
    header_values = [str(msg.get(h, "")) for h in _SENDER_HEADERS if msg.get(h)]
    for _, addr in getaddresses(header_values):
        addr_lower = addr.strip().lower()
        if "@" not in addr_lower:
            continue
        domain = addr_lower.rsplit("@", 1)[1]
        if any(domain == d or domain.endswith(f".{d}") for d in AUSPOST_DOMAINS):
            return True
    return False


def might_be_auspost_headers(
    raw_headers: bytes, *, allow_forwarded: bool = True
) -> bool:
    """Fast header-only pre-filter before downloading an email body."""
    msg = email.message_from_bytes(raw_headers, policy=policy.default)
    if _has_auspost_sender_header(msg):
        return True
    if not allow_forwarded:
        return False
    subject = str(msg.get("Subject", "")).lower()
    return any(hint in subject for hint in _FORWARDED_SUBJECT_HINTS)


def parse_auspost_email(
    raw_email: bytes, *, allow_forwarded: bool = True
) -> ParcelUpdate | None:
    """Verify and parse a raw RFC 822 email into a ParcelUpdate, or None if not AusPost."""
    msg = email.message_from_bytes(raw_email, policy=policy.default)
    subject = _clean_subject(str(msg.get("Subject", "")))
    sender_verified = _has_auspost_sender_header(msg)

    html_body, text_body = _extract_bodies(msg)
    combined_raw_lower = f"{html_body}\n{text_body}".lower()

    if not sender_verified:
        if not allow_forwarded:
            return None
        # Forwarded emails must clearly contain Australia Post template markers
        if not any(marker in combined_raw_lower for marker in _AUSPOST_BODY_MARKERS):
            return None

    headings: list[str] = []
    preheaders: list[str] = []
    if html_body:
        hp = _AusPostHTMLParser()
        hp.feed(html_body)
        hp.close()
        headings = hp.headings
        preheaders = hp.preheaders
        clean_text = hp.text
    else:
        clean_text = _normalize_plain_text(text_body)

    tracking_number = _extract_tracking_number(clean_text, subject)
    if not tracking_number:
        # Ignore non-tracking AusPost marketing/service emails
        return None

    headline = headings[0] if headings else None
    preheader = preheaders[0] if preheaders else None
    status = _classify_status(headline, subject, preheader, clean_text)
    sender = _extract_sender(clean_text, subject)
    destination = _extract_destination(clean_text)
    expected_delivery = _extract_expected_delivery(clean_text, preheader)
    timestamp = _extract_timestamp(msg)
    message_id = str(msg.get("Message-ID", "")).strip() or None

    return ParcelUpdate(
        tracking_number=tracking_number,
        status=status,
        timestamp=timestamp,
        headline=headline,
        subject=subject or None,
        sender=sender,
        destination=destination,
        expected_delivery=expected_delivery,
        message_id=message_id,
    )


def _extract_bodies(msg: EmailMessage) -> tuple[str, str]:
    """Extract (html_body, plain_text_body) from single-part or multipart MIME email."""
    html_parts: list[str] = []
    text_parts: list[str] = []

    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_disposition() == "attachment":
                continue
            ctype = part.get_content_type()
            if ctype == "text/html":
                html_parts.append(_decode_part(part))
            elif ctype == "text/plain":
                text_parts.append(_decode_part(part))
    else:
        ctype = msg.get_content_type()
        decoded = _decode_part(msg)
        if ctype == "text/html":
            html_parts.append(decoded)
        else:
            text_parts.append(decoded)

    return "\n".join(html_parts), "\n".join(text_parts)


def _decode_part(part: EmailMessage) -> str:
    payload = part.get_payload(decode=True)
    if payload is None:
        raw = part.get_payload()
        return raw if isinstance(raw, str) else ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


def _normalize_plain_text(text: str) -> str:
    text = text.replace("\xa0", " ")
    lines = [_collapse_spaces(line) for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _clean_subject(raw_subject: str) -> str:
    cleaned = _collapse_spaces(raw_subject)
    # Strip leading Fwd: / FW: / Re: prefixes from forwarded notifications
    return re.sub(r"^(?:(?:fwd?|re)\s*:\s*)+", "", cleaned, flags=re.IGNORECASE).strip()


def _extract_tracking_number(text: str, subject: str) -> str | None:
    for haystack in (text, subject):
        match = _TRACKING_RE.search(haystack)
        if match:
            return match.group(1).strip().upper()
    return None


def _extract_sender(text: str, subject: str) -> str | None:
    for match in _SENDER_CARD_RE.finditer(text):
        candidate = match.group(1).strip(" :-")
        # Ignore forwarded email header lines like "From: Australia Post <noreply@...>"
        if (
            not candidate
            or "@" in candidate
            or "australia post" in candidate.lower()
            or candidate.lower().startswith("noreply")
        ):
            continue
        return candidate

    subj_match = _SENDER_SUBJECT_RE.search(subject)
    if subj_match:
        return subj_match.group(1).strip()
    return None


def _extract_destination(text: str) -> str | None:
    match = _DESTINATION_RE.search(text)
    if not match:
        return None
    dest = match.group(1).strip(" .")
    return dest or None


def _extract_expected_delivery(text: str, preheader: str | None) -> str | None:
    match = _EXPECTED_RE.search(text)
    if match:
        value = match.group(1).strip().rstrip("*.")
        if value:
            return value
    if preheader:
        pre_match = _EXPECTED_PREHEADER_RE.search(preheader)
        if pre_match:
            value = pre_match.group(1).strip().rstrip("*.")
            if value:
                return value
    return None


def _classify_status(
    headline: str | None,
    subject: str,
    preheader: str | None,
    text: str,
) -> str:
    """Classify the AusPost notification into a canonical status slug."""
    # Prefer the high-signal fields first: <h1> -> Subject -> Preheader -> Body
    for source in (headline, subject, preheader):
        if not source:
            continue
        lowered = source.lower()
        for status, patterns in _STATUS_RULES:
            if any(pat in lowered for pat in patterns):
                return status

    lowered_body = text.lower()
    for status, patterns in _STATUS_RULES:
        if any(pat in lowered_body for pat in patterns):
            return status

    return STATUS_UNKNOWN


def _extract_timestamp(msg: EmailMessage) -> datetime:
    raw_date = msg.get("Date")
    if raw_date:
        try:
            dt = parsedate_to_datetime(str(raw_date))
            if dt.tzinfo is None:
                return dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except (TypeError, ValueError, IndexError):
            pass
    return datetime.now(timezone.utc)
