"""Async IMAP IDLE client built on aioimaplib for push email monitoring."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
import re

import aioimaplib

from .const import IMAP_CONNECT_TIMEOUT, IMAP_IDLE_TIMEOUT_SECONDS

_LOGGER = logging.getLogger(__name__)

_HEADER_FETCH_QUERY = (
    "(BODY.PEEK[HEADER.FIELDS "
    "(FROM REPLY-TO RETURN-PATH X-RETURN-PATH RESENT-FROM SUBJECT)])"
)
_FULL_FETCH_QUERY = "(BODY.PEEK[])"
_UIDVALIDITY_RE = re.compile(rb"UIDVALIDITY\s+(\d+)", re.IGNORECASE)
_IMAP_MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


class AusPostImapError(Exception):
    """Base error for IMAP connection or protocol issues."""


class AusPostAuthError(AusPostImapError):
    """Raised when IMAP login credentials are rejected."""


class AusPostFolderError(AusPostImapError):
    """Raised when the configured IMAP folder cannot be selected."""


class AusPostImapClient:
    """Thin async wrapper around aioimaplib supporting UID catch-up and IDLE push."""

    def __init__(
        self,
        server: str,
        port: int,
        username: str,
        password: str,
        folder: str,
        *,
        idle_timeout: int = IMAP_IDLE_TIMEOUT_SECONDS,
    ) -> None:
        self.server = server
        self.port = port
        self.username = username
        self._password = password
        self.folder = folder
        self._idle_timeout = idle_timeout
        self._client: aioimaplib.IMAP4_SSL | None = None
        self.uidvalidity: int | None = None

    async def async_connect(self) -> None:
        """Connect over TLS, authenticate, and select the target folder."""
        client = aioimaplib.IMAP4_SSL(
            host=self.server,
            port=self.port,
            timeout=IMAP_CONNECT_TIMEOUT,
        )
        try:
            await asyncio.wait_for(
                client.wait_hello_from_server(), timeout=IMAP_CONNECT_TIMEOUT
            )
        except Exception as err:
            raise AusPostImapError(
                f"Failed to connect to IMAP server {self.server}:{self.port}"
            ) from err

        login_res = await client.login(self.username, self._password)
        if login_res.result != "OK":
            await _safe_logout(client)
            raise AusPostAuthError("IMAP login failed")

        select_res = await client.select(_quote_mailbox(self.folder))
        if select_res.result != "OK":
            await _safe_logout(client)
            raise AusPostFolderError(f"Unable to select IMAP folder '{self.folder}'")

        self.uidvalidity = _extract_uidvalidity(select_res.lines)
        self._client = client

    async def async_disconnect(self) -> None:
        """Close the active IMAP session cleanly."""
        client = self._client
        self._client = None
        if client is not None:
            await _safe_logout(client)

    async def async_search_since(self, days: int) -> list[int]:
        """Return UIDs of messages received within the last N days."""
        client = self._require_client()
        since_dt = datetime.now(timezone.utc) - timedelta(days=days)
        date_str = (
            f"{since_dt.day:02d}-{_IMAP_MONTHS[since_dt.month - 1]}-{since_dt.year}"
        )
        res = await client.uid_search("SINCE", date_str)
        if res.result != "OK":
            raise AusPostImapError("IMAP UID SEARCH SINCE failed")
        return _parse_uid_list(res.lines)

    async def async_search_after_uid(self, last_uid: int) -> list[int]:
        """Return UIDs strictly greater than last_uid."""
        client = self._require_client()
        res = await client.uid_search("UID", f"{last_uid + 1}:*")
        if res.result != "OK":
            raise AusPostImapError("IMAP UID SEARCH after UID failed")
        # IMAP returns the highest existing UID even if <= last_uid; filter strictly
        return [uid for uid in _parse_uid_list(res.lines) if uid > last_uid]

    async def async_get_latest_uid(self) -> int:
        """Return the highest UID currently in the selected folder (0 if empty)."""
        client = self._require_client()
        res = await client.uid_search("ALL")
        if res.result != "OK":
            return 0
        uids = _parse_uid_list(res.lines)
        return max(uids) if uids else 0

    async def async_fetch_headers(self, uid: int) -> bytes | None:
        """Fetch lightweight sender/subject headers without marking message as read."""
        return await self._async_fetch_payload(uid, _HEADER_FETCH_QUERY)

    async def async_fetch_message(self, uid: int) -> bytes | None:
        """Fetch full raw RFC 822 email without marking message as read."""
        return await self._async_fetch_payload(uid, _FULL_FETCH_QUERY)

    async def async_wait_for_new_mail(self) -> bool:
        """Enter IMAP IDLE and block until a new message arrives or refresh timeout hits.

        Returns True when the server pushed a mailbox update (e.g. EXISTS),
        or False on a normal RFC 2177 IDLE keep-alive refresh timeout.
        """
        client = self._require_client()
        idle_task = await client.idle_start(timeout=self._idle_timeout)
        pushed_new_mail = False
        try:
            while True:
                try:
                    lines = await client.wait_server_push(timeout=self._idle_timeout)
                except TimeoutError:
                    break

                if _is_stop_wait_response(lines):
                    break

                if _has_new_mail_push(lines):
                    pushed_new_mail = True
                    break
        finally:
            if client.has_pending_idle():
                client.idle_done()
            await asyncio.wait_for(idle_task, timeout=15)

        return pushed_new_mail

    async def _async_fetch_payload(self, uid: int, query: str) -> bytes | None:
        client = self._require_client()
        res = await client.uid("fetch", str(uid), query)
        if res.result != "OK":
            return None
        return _extract_fetch_bytes(res.lines)

    def _require_client(self) -> aioimaplib.IMAP4_SSL:
        if self._client is None:
            raise AusPostImapError("IMAP client is not connected")
        return self._client


async def async_validate_imap_connection(
    server: str,
    port: int,
    username: str,
    password: str,
    folder: str,
) -> None:
    """Verify IMAP credentials and folder access during config/reauth flows."""
    client = AusPostImapClient(server, port, username, password, folder)
    try:
        await client.async_connect()
    finally:
        await client.async_disconnect()


async def _safe_logout(client: aioimaplib.IMAP4_SSL) -> None:
    try:
        await asyncio.wait_for(client.logout(), timeout=5)
    except Exception:  # noqa: BLE001
        pass


def _quote_mailbox(folder: str) -> str:
    escaped = folder.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _extract_uidvalidity(lines: list[bytes]) -> int | None:
    for line in lines:
        if isinstance(line, (bytes, bytearray)):
            match = _UIDVALIDITY_RE.search(bytes(line))
            if match:
                return int(match.group(1))
    return None


def _parse_uid_list(lines: list[bytes]) -> list[int]:
    uids: list[int] = []
    for line in lines:
        if not isinstance(line, (bytes, bytearray)):
            continue
        text = bytes(line).decode("ascii", errors="ignore").strip()
        if not text or not text[0].isdigit():
            continue
        for token in text.split():
            if token.isdigit():
                uids.append(int(token))
    return sorted(set(uids))


def _extract_fetch_bytes(lines: list[bytes | bytearray]) -> bytes | None:
    """Extract the literal message bytes returned by aioimaplib FETCH."""
    # aioimaplib returns [b'<seq> FETCH (... {len}', bytearray(b'<payload>'), b')', b'Fetch completed']
    bytearray_chunks = [bytes(item) for item in lines if isinstance(item, bytearray)]
    if bytearray_chunks:
        return max(bytearray_chunks, key=len)

    # Fallback if a mock/version returns bytes instead of bytearray
    candidates = [
        item
        for item in lines
        if isinstance(item, bytes)
        and item not in (b")", b"")
        and not item.lower().startswith(b"fetch completed")
        and b"FETCH (" not in item
    ]
    return max(candidates, key=len) if candidates else None


def _is_stop_wait_response(lines: object) -> bool:
    if lines == aioimaplib.STOP_WAIT_SERVER_PUSH:
        return True
    if isinstance(lines, list) and lines == [aioimaplib.STOP_WAIT_SERVER_PUSH]:
        return True
    return False


def _has_new_mail_push(lines: list[bytes] | object) -> bool:
    if not isinstance(lines, list):
        return False
    for line in lines:
        if isinstance(line, (bytes, bytearray)):
            upper = bytes(line).upper()
            if b"EXISTS" in upper or b"RECENT" in upper:
                return True
    return False
