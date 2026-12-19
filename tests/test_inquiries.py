import base64
import json
import unittest
from datetime import datetime, timezone
from html import unescape
from http.client import HTTPConnection
from threading import Thread
from unittest.mock import patch
from urllib.parse import urlencode

from server.inquiry_server import FORMS, SITE_ORIGIN, THANKS_PATH, InquiryServer, inquiry_email


GENERAL = "/api/inquiries/general"
INTRODUCTORY_CALL = "/api/inquiries/introductory-call"
CONTACT = {"First name": "Website", "Last name": "Test", "email": "website-test@example.com"}


class InquiryTests(unittest.TestCase):
    def setUp(self):
        self.service = InquiryServer(("127.0.0.1", 0), "test-api-key")
        thread = Thread(target=self.service.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.service.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.service.shutdown)
        delivery_patch = patch.object(self.service, "deliver")
        self.delivery = delivery_patch.start()
        self.delivery.return_value = "b5a8c019-09cb-4556-84c7-a61f68ca3b68"
        self.addCleanup(delivery_patch.stop)

    def post(self, path, fields, origin=SITE_ORIGIN, accept="text/html"):
        connection = HTTPConnection("127.0.0.1", self.service.server_port, timeout=3)
        try:
            connection.request("POST", path, urlencode(fields), {
                "Origin": origin,
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": accept,
            })
            response = connection.getresponse()
            return response.status, response.getheader("Location"), response.read().decode("utf-8")
        finally:
            connection.close()

    @patch("server.inquiry_server.HTTPSConnection")
    def test_both_form_routes_send_separate_messages_with_correct_reply_addresses(self, connection_factory):
        connection = connection_factory.return_value
        response = connection.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"id":"b5a8c019-09cb-4556-84c7-a61f68ca3b68"}'
        self.delivery.side_effect = lambda *args: InquiryServer.deliver(self.service, *args)
        cases = (
            (GENERAL, {"Support request": "A general inquiry"}, "General homepage form",
             "Thank you for reaching out",
             "Thank you for reaching out! I've received your message and will be in touch soon. "
             "I look forward to learning more about how I can support you."),
            (INTRODUCTORY_CALL, {"Phone": "305-555-0142", "Short note": "Test only"}, "Free introductory call",
             "Your free introductory call request",
             "Thank you for requesting a free introductory call! I'll be in touch soon to arrange "
             "a convenient time for us to connect.\n\nI look forward to speaking with you!"),
        )
        for route, details, subject, confirmation_subject, body in cases:
            with self.subTest(route=route):
                connection.request.reset_mock()
                fields = CONTACT | details | {"_cc": "attacker@example.com", "reply_to": "attacker@example.com"}
                status, location, _ = self.post(route, fields)
                self.assertEqual((status, location), (303, THANKS_PATH))
                inquiry, confirmation = [
                    json.loads(call.kwargs["body"]) for call in connection.request.call_args_list
                ]
                self.assertEqual(inquiry["to"], ["amysjaffe@gmail.com"])
                self.assertIn("website@forms.amyjaffenutrition.com", inquiry["from"])
                self.assertEqual(inquiry["reply_to"], CONTACT["email"])
                self.assertEqual(inquiry["subject"], "Website inquiry - " + subject)
                self.assertNotIn("cc", inquiry)
                for label, value in details.items():
                    self.assertIn(f"{label}: {value}", inquiry["text"])
                self.assertNotIn("html", inquiry)
                self.assertNotIn("attachments", inquiry)
                self.assertNotIn("headers", inquiry)
                self.assertRegex(confirmation.pop("headers")["X-Entity-Ref-ID"], r"^[0-9a-f]{64}$")
                html = confirmation.pop("html")
                logo, = confirmation.pop("attachments")
                self.assertEqual(logo["content_type"], "image/png")
                self.assertTrue(base64.b64decode(logo["content"]).startswith(b"\x89PNG\r\n\x1a\n"))
                self.assertIn(f'src="cid:{logo["content_id"]}"', html)
                self.assertIn('width="38" height="38" alt=""', html)
                self.assertIn(">Amy Jaffe Nutrition</span>", html)
                self.assertNotIn("bgcolor", html)
                self.assertNotIn("display:none", html)
                self.assertLess(html.index("Hi Website,"), html.index("Warmly,"))
                self.assertLess(html.index("Warmly,"), html.index("<img"))
                self.assertIn("Hi Website,", html)
                self.assertIn('href="tel:+13055866053"', html)
                self.assertIn("MS, RD, LD", html)
                self.assertIn('href="https://www.amyjaffenutrition.com/testimonials/#google-reviews"', html)
                for paragraph in body.split("\n\n"):
                    self.assertEqual(unescape(html).count(paragraph), 1)
                    self.assertLess(unescape(html).index(paragraph), html.index("Warmly,"))
                for private in [*details.values(), "attacker@example.com", CONTACT["email"]]:
                    self.assertNotIn(private, html)
                self.assertEqual(confirmation, {
                    "from": "Amy Jaffe Nutrition <website@forms.amyjaffenutrition.com>",
                    "to": [CONTACT["email"]],
                    "reply_to": "amysjaffe@gmail.com",
                    "subject": confirmation_subject,
                    "text": (f"Hi Website,\n\n{body}\n\nWarmly,\nAmy Jaffe, MS, RD, LD\n"
                             "305-586-6053\nhttps://www.amyjaffenutrition.com/\n\n"
                             "Read Google Reviews: https://www.amyjaffenutrition.com/testimonials/#google-reviews\n"),
                })

    @patch("server.inquiry_server.HTTPSConnection")
    def test_gmail_reference_is_unique_per_submission_and_stable_on_retry(self, connection_factory):
        connection = connection_factory.return_value
        response = connection.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"id":"b5a8c019-09cb-4556-84c7-a61f68ca3b68"}'
        self.delivery.side_effect = lambda *args: InquiryServer.deliver(self.service, *args)
        fields = CONTACT | {"Support request": "Test only"}
        first = "1795625280000-b5a8c019-09cb-4556-84c7-a61f68ca3b68"
        second = "1795625280001-7943b612-228d-491f-aba5-2b6206fbe552"
        for submission in [first, first, second]:
            self.assertEqual(self.post(GENERAL, fields | {"_submission": submission})[0], 303)
        messages = [json.loads(call.kwargs["body"]) for call in connection.request.call_args_list]
        original, retry, separate = [m for m in messages if "html" in m]
        self.assertEqual(original, retry)
        self.assertEqual(original["subject"], separate["subject"])
        self.assertNotEqual(original["headers"]["X-Entity-Ref-ID"], separate["headers"]["X-Entity-Ref-ID"])

    def test_confirmation_personalizes_only_safe_names(self):
        for name, greeting in ((" Zoë-Anne ", "Zoë-Anne"), ("Pat\nGo to example.org", "there"),
                               ("example.org", "there"), ("D’Arcy", "D’Arcy"),
                               ("O'Neil", "O'Neil"), ("<b>Jo</b>", "there")):
            with self.subTest(name=name):
                fields = CONTACT | {"First name": name, "Support request": "Private note"}
                self.assertEqual(self.post(GENERAL, fields)[0], 303)
                confirmation = self.delivery.call_args.args[0]
                self.assertTrue(confirmation.get_body(("plain",)).get_content().startswith(f"Hi {greeting},\n\n"))
                html = confirmation.get_body(("html",)).get_content()
                self.assertIn(f"Hi {greeting},", unescape(html))
                self.assertNotIn("<b>Jo</b>", html)
                self.assertNotIn("Private note", html)

    def test_rejects_invalid_requests_without_sending(self):
        valid = CONTACT | {"Phone": "305-555-0142"}
        for fields in (CONTACT, valid | {"email": "a@example.com\nBcc: b@example.com"}, valid | {"email": "a..b@example.com"}, valid | {"Short note": "a" * 2001}):
            with self.subTest(fields=list(fields)):
                self.assertEqual(self.post(INTRODUCTORY_CALL, fields)[0], 400)
        self.assertEqual(self.post(INTRODUCTORY_CALL, valid, origin="https://example.com")[0], 403)
        self.assertEqual(self.post(INTRODUCTORY_CALL, valid | {"_honey": "spam"})[:2], (303, THANKS_PATH))
        self.delivery.assert_not_called()

    def test_mail_error_does_not_show_success(self):
        self.delivery.side_effect = OSError("test failure")
        with self.assertLogs("inquiries", level="WARNING"):
            status, location, body = self.post(
                INTRODUCTORY_CALL, CONTACT | {"Phone": "305-555-0142"}, accept="application/json",
            )
        self.assertEqual((status, location), (502, None))
        self.assertIn("Please try again", json.loads(body)["message"])
        self.delivery.assert_called_once()

    def test_failed_confirmation_does_not_ask_visitor_to_resubmit(self):
        self.delivery.side_effect = ["b5a8c019-09cb-4556-84c7-a61f68ca3b68", OSError("failed")]
        with self.assertLogs("inquiries", level="WARNING") as logs:
            status, _, body = self.post(GENERAL, CONTACT | {"Support request": "Private note"},
                                        accept="application/json")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["message"], "Thank you. Your request was sent.")
        self.assertIn("Confirmation failed", logs.output[0])
        self.assertNotIn(CONTACT["email"], logs.output[0])
        self.assertNotIn("Private note", logs.output[0])

    def test_ajax_retry_reuses_the_same_idempotency_key_and_message(self):
        submission = "1795625280000-b5a8c019-09cb-4556-84c7-a61f68ca3b68"
        fields = CONTACT | {"Phone": "305-555-0142", "_submission": submission}
        for _ in range(2):
            status, location, body = self.post(INTRODUCTORY_CALL, fields, accept="application/json")
            self.assertEqual((status, location), (200, None))
            self.assertEqual(json.loads(body)["message"], "Thank you. Your request was sent.")
        calls = [call.args for call in self.delivery.call_args_list]
        self.assertEqual(len(calls), 4)
        key = INTRODUCTORY_CALL + "/" + submission
        self.assertEqual([k for _, k in calls], [key, key + "/confirmation"] * 2)
        for (first, _), (second, _) in zip(calls[:2], calls[2:]):
            self.assertEqual(first.items(), second.items())
            self.assertEqual([p.get_content() for p in first.walk() if not p.is_multipart()],
                             [p.get_content() for p in second.walk() if not p.is_multipart()])

    @patch("server.inquiry_server.HTTPSConnection")
    def test_delivery_uses_resend_and_requires_an_accepted_email_id(self, connection_factory):
        connection = connection_factory.return_value
        response = connection.getresponse.return_value
        email_id = "b5a8c019-09cb-4556-84c7-a61f68ca3b68"
        response.status = 200
        response.read.return_value = json.dumps({"id": email_id}).encode()
        message = inquiry_email(FORMS[GENERAL], CONTACT | {"Support request": "Test only"},
                                "website@forms.amyjaffenutrition.com", datetime.now(timezone.utc))

        deliver = InquiryServer.deliver
        self.assertEqual(deliver(self.service, message, "test-key"), email_id)
        self.assertEqual(connection_factory.call_args.args, ("api.resend.com",))
        args, kwargs = connection.request.call_args
        self.assertEqual(args, ("POST", "/emails"))
        self.assertEqual(kwargs["headers"]["Idempotency-Key"], "test-key")
        self.assertEqual(json.loads(kwargs["body"])["to"], ["amysjaffe@gmail.com"])
        connection.close.assert_called_once()

        response.status = 429
        with self.assertRaises(OSError):
            deliver(self.service, message, "test-key")

    def test_email_uses_server_time_in_eastern_time(self):
        sent_at = datetime(2026, 11, 25, 16, 48, tzinfo=timezone.utc)
        email = inquiry_email(FORMS[GENERAL], CONTACT | {
            "Support request": "Test only",
            "Submitted at (Eastern Time)": "Fake timestamp",
        }, "sender@example.com", sent_at)
        self.assertIn("November 25, 2026 at 11:48:00 AM EST", email.get_content())
        self.assertNotIn("Fake timestamp", email.get_content())
