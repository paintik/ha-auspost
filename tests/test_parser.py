"""Tests for Australia Post email verification and parsing."""

from __future__ import annotations

import unittest

from tests.conftest import load_fixture

from custom_components.auspost.const import (
    STATUS_AWAITING_COLLECTION,
    STATUS_DELIVERED,
    STATUS_IN_TRANSIT,
    STATUS_LABEL_CREATED,
    STATUS_OUT_FOR_DELIVERY,
)
from custom_components.auspost.parser import (
    might_be_auspost_headers,
    parse_auspost_email,
)


class TestAusPostParser(unittest.TestCase):
    """Verify email filtering, authenticity checks, and field extraction."""

    def test_parse_label_created(self) -> None:
        update = parse_auspost_email(load_fixture("auspost_label_created.eml"))
        self.assertIsNotNone(update)
        assert update is not None
        self.assertEqual(update.tracking_number, "99ABC1234567")
        self.assertEqual(update.status, STATUS_LABEL_CREATED)
        self.assertEqual(update.headline, "Label created by sender")
        self.assertEqual(update.sender, "Acme Gadgets Pty Ltd")
        self.assertEqual(update.destination, "NSW 2000")
        self.assertIsNone(update.expected_delivery)

    def test_parse_on_its_way(self) -> None:
        update = parse_auspost_email(load_fixture("auspost_on_its_way.eml"))
        self.assertIsNotNone(update)
        assert update is not None
        self.assertEqual(update.tracking_number, "99ABC1234567")
        self.assertEqual(update.status, STATUS_IN_TRANSIT)
        self.assertEqual(update.headline, "It's on its way")
        self.assertEqual(update.sender, "Acme Gadgets Pty Ltd")
        self.assertEqual(update.destination, "NSW 2000")
        self.assertEqual(update.expected_delivery, "By Friday 04 Dec 2026")

    def test_parse_coming_today(self) -> None:
        update = parse_auspost_email(load_fixture("auspost_coming_today.eml"))
        self.assertIsNotNone(update)
        assert update is not None
        self.assertEqual(update.status, STATUS_OUT_FOR_DELIVERY)
        self.assertEqual(update.headline, "It's coming today")
        self.assertEqual(update.expected_delivery, "Today, Tuesday 02 Dec 2026")

    def test_parse_delivered(self) -> None:
        update = parse_auspost_email(load_fixture("auspost_delivered.eml"))
        self.assertIsNotNone(update)
        assert update is not None
        self.assertEqual(update.tracking_number, "99ABC1234567")
        self.assertEqual(update.status, STATUS_DELIVERED)
        self.assertEqual(update.headline, "Delivered")
        self.assertEqual(update.sender, "Acme Gadgets Pty Ltd")
        self.assertEqual(update.destination, "NSW 2000")

    def test_forwarded_email_accepted_when_enabled_and_rejected_when_strict(
        self,
    ) -> None:
        raw = load_fixture("auspost_forwarded.eml")
        self.assertTrue(might_be_auspost_headers(raw, allow_forwarded=True))
        self.assertFalse(might_be_auspost_headers(raw, allow_forwarded=False))

        update = parse_auspost_email(raw, allow_forwarded=True)
        self.assertIsNotNone(update)
        assert update is not None
        self.assertEqual(update.tracking_number, "77XYZ9876543")
        self.assertEqual(update.status, STATUS_AWAITING_COLLECTION)
        self.assertEqual(update.sender, "Example Store")
        self.assertEqual(update.destination, "VIC 3000")

        self.assertIsNone(parse_auspost_email(raw, allow_forwarded=False))

    def test_non_auspost_and_promo_emails_rejected(self) -> None:
        unrelated = (
            b"From: Billing <billing@example.org>\r\n"
            b"Subject: Your monthly statement is ready\r\n\r\n"
            b"Thank you for your payment."
        )
        self.assertFalse(might_be_auspost_headers(unrelated, allow_forwarded=True))
        self.assertIsNone(parse_auspost_email(unrelated, allow_forwarded=True))

        auspost_promo = (
            b'From: "Australia Post" <noreply@notifications.auspost.com.au>\r\n'
            b"Subject: Save on shipping this holiday season\r\n\r\n"
            b"<html><body><h1>Holiday Deals</h1><p>Visit auspost.com.au</p></body></html>"
        )
        # Sender matches AusPost, but no tracking number -> ignored!
        self.assertTrue(might_be_auspost_headers(auspost_promo))
        self.assertIsNone(parse_auspost_email(auspost_promo))
