"""Receive the public website forms behind the Nginx reverse proxy."""

import base64
import hashlib
import json
import logging
import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from email.headerregistry import Address
from email.message import EmailMessage
from html import escape
from http import HTTPStatus
from http.client import HTTPSConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from string import Template
from urllib.parse import parse_qsl, urlsplit
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo


SITE_ORIGIN = "https://www.amyjaffenutrition.com"
REVIEWS_URL = f"{SITE_ORIGIN}/testimonials/#google-reviews"
CONFIRMATION_TEMPLATE = Template(Path(__file__).with_name("confirmation.html").read_text(encoding="utf-8"))
LOGO = base64.b64encode(Path(__file__).with_name("amy-jaffe-logo.png").read_bytes()).decode("ascii")
INQUIRY_SENDER = "website@forms.amyjaffenutrition.com"
INQUIRY_RECIPIENT = "amysjaffe@gmail.com"
EASTERN = ZoneInfo("America/New_York")
MAX_BODY_BYTES = 40 * 1024
THANKS_PATH = "/api/inquiries/thanks"
LOGGER = logging.getLogger("inquiries")
EMAIL_PATTERN = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*")
SUBMISSION_PATTERN = re.compile(r"[0-9]{13}-[a-f0-9-]{36}")


@dataclass(frozen=True)
class InquiryForm:
    subject: str
    label: str
    return_path: str
    fields: tuple[tuple[str, int, bool], ...]
    confirmation_subject: str
    confirmation_body: str


CONTACT_FIELDS = (("First name", 100, True), ("Last name", 100, True), ("email", 254, True))
FORMS = {
    "/api/inquiries/general": InquiryForm(
        "Website inquiry - General homepage form",
        "General homepage inquiry",
        "/#contact",
        CONTACT_FIELDS + (("Support request", 2000, True),),
        "Thank you for reaching out",
        "Thank you for reaching out! I've received your message and will be in touch soon. "
        "I look forward to learning more about how I can support you.",
    ),
    "/api/inquiries/introductory-call": InquiryForm(
        "Website inquiry - Free introductory call",
        "Free introductory call request",
        "/free-introductory-call/#request",
        CONTACT_FIELDS + (("Phone", 60, True), ("Short note", 2000, False)),
        "Your free introductory call request",
        "Thank you for requesting a free introductory call! I'll be in touch soon to arrange "
        "a convenient time for us to connect.\n\nI look forward to speaking with you!",
    ),
}


def parse_fields(body: bytes) -> dict[str, str]:
    pairs = parse_qsl(
        body.decode("utf-8"), keep_blank_values=True, strict_parsing=True,
        errors="strict", max_num_fields=8,
    )
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate field")
    return fields


def inquiry_email(
    form: InquiryForm, fields: dict[str, str], sender: str, submitted_at: datetime,
) -> EmailMessage:
    details = [
        f"Form type: {form.label}",
        f"Submitted at (Eastern Time): {submitted_at.astimezone(EASTERN):%B %d, %Y at %I:%M:%S %p %Z}",
        "",
    ]
    for name, max_length, required in form.fields:
        value = fields.get(name, "").strip()
        if (required and not value) or len(value) > max_length or "\x00" in value:
            raise ValueError("Missing or invalid field")
        if value:
            label = "Email" if name == "email" else name
            details.append(f"{label}: {value}")

    reply_to = fields["email"].strip()
    if not EMAIL_PATTERN.fullmatch(reply_to):
        raise ValueError("Invalid email address")

    message = EmailMessage()
    message["From"] = Address("Amy Jaffe Nutrition Website", addr_spec=sender)
    message["To"] = INQUIRY_RECIPIENT
    message["Reply-To"] = Address(addr_spec=reply_to)
    message["Subject"] = form.subject
    message.set_content("\n".join(details))
    return message


def confirmation_email(form: InquiryForm, first_name: str, visitor: Address) -> EmailMessage:
    # Keep links and arbitrary lines of user-supplied text out of outgoing mail.
    name = first_name.strip()
    if not any(c.isalpha() for c in name) or not all(
        c.isalpha() or unicodedata.category(c).startswith("M") or c in " -'’" for c in name
    ):
        name = "there"

    message = EmailMessage()
    message["From"] = Address("Amy Jaffe Nutrition", addr_spec=INQUIRY_SENDER)
    message["To"] = visitor
    message["Reply-To"] = INQUIRY_RECIPIENT
    message["Subject"] = form.confirmation_subject
    message.set_content(
        f"Hi {name},\n\n{form.confirmation_body}\n\nWarmly,\nAmy Jaffe, MS, RD, LD\n"
        f"305-586-6053\n{SITE_ORIGIN}/\n\nRead Google Reviews: {REVIEWS_URL}"
    )
    paragraphs = "".join(
        f'<p style="margin:0 0 16px">{escape(part)}</p>'
        for part in form.confirmation_body.split("\n\n")
    )
    html = CONFIRMATION_TEMPLATE.substitute(
        subject=escape(form.confirmation_subject), name=escape(name), paragraphs=paragraphs,
        site=SITE_ORIGIN, reviews=REVIEWS_URL,
    )
    message.add_alternative(html, subtype="html")
    return message


class InquiryServer(ThreadingHTTPServer):
    def __init__(self, address: tuple[str, int], api_key: str):
        if not api_key.strip():
            raise ValueError("RESEND_API_KEY is required")
        self.api_key = api_key
        super().__init__(address, InquiryHandler)

    def deliver(self, message: EmailMessage, submission: str) -> str:
        data = {
            "from": str(message["From"]),
            "to": [str(message["To"])],
            "reply_to": str(message["Reply-To"]),
            "subject": str(message["Subject"]),
            "text": message.get_body(preferencelist=("plain",)).get_content(),
        }
        html = message.get_body(preferencelist=("html",))
        if html is not None:
            # Keep repeat confirmations in separate Gmail conversations. Use
            # the same opaque value for retries so Resend can deduplicate them.
            data["headers"] = {"X-Entity-Ref-ID": hashlib.sha256(submission.encode()).hexdigest()}
            data["html"] = html.get_content()
            data["attachments"] = [{
                "filename": "amy-jaffe-logo.png", "content_type": "image/png",
                "content_id": "amy-jaffe-logo", "content": LOGO,
            }]
        payload = json.dumps(data).encode("utf-8")
        connection = HTTPSConnection("api.resend.com", timeout=5)
        try:
            connection.request("POST", "/emails", body=payload, headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "Idempotency-Key": submission,
                "User-Agent": "AmyJaffeNutritionWebsite/1.0",
            })
            response = connection.getresponse()
            if response.status != HTTPStatus.OK:
                raise OSError(f"Resend returned HTTP {response.status}")
            result = json.loads(response.read(8192))
            return str(UUID(result["id"]))
        except (HTTPException, ValueError, TypeError, KeyError) as error:
            raise OSError("Unexpected Resend response") from error
        finally:
            connection.close()


class InquiryHandler(BaseHTTPRequestHandler):
    server: InquiryServer
    timeout = 15

    def log_message(self, _format, *_args):
        # Log delivery state separately, without request or form contents.
        pass

    def do_GET(self):
        if self.path == THANKS_PATH:
            self.result(HTTPStatus.OK, "Thank you. Your request was sent.", "/", "Return to the website")
        else:
            self.result(HTTPStatus.NOT_FOUND, "This page is unavailable.", "/", "Return to the website")

    def do_POST(self):
        submitted_at = datetime.now(EASTERN)
        form = FORMS.get(self.path)
        if form is None:
            self.result(HTTPStatus.NOT_FOUND, "This page is unavailable.", "/", "Return to the website")
            return

        try:
            origin = self.headers.get("Origin")
            if origin is None:
                referer = urlsplit(self.headers.get("Referer", ""))
                origin = f"{referer.scheme}://{referer.netloc}"
            if origin != SITE_ORIGIN:
                self.result(HTTPStatus.FORBIDDEN, "Please submit from the website.", form.return_path)
                return

            if self.headers.get_content_type() != "application/x-www-form-urlencoded":
                raise ValueError("Unsupported form encoding")
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BODY_BYTES:
                raise ValueError("Invalid content length")
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError("Incomplete form")
            fields = parse_fields(body)
            if fields.get("_honey"):
                self.success()
                return
            submission = fields.get("_submission", "")
            if SUBMISSION_PATTERN.fullmatch(submission):
                milliseconds, nonce = submission.split("-", 1)
                UUID(nonce)
                submitted_at = datetime.fromtimestamp(int(milliseconds) / 1000, EASTERN)
            else:
                submission = str(uuid4())
            message = inquiry_email(form, fields, INQUIRY_SENDER, submitted_at)
        except (ValueError, OSError):
            self.result(HTTPStatus.BAD_REQUEST, "Please check your details and try again.", form.return_path)
            return

        try:
            email_id = self.server.deliver(message, f"{self.path}/{submission}")
        except OSError as error:
            LOGGER.warning("Delivery failed for %s (%s)", self.path, type(error).__name__)
            self.result(HTTPStatus.BAD_GATEWAY, "We couldn't send your request. Please try again.", form.return_path)
            return

        LOGGER.info("Resend accepted %s %s", self.path, email_id)
        # Amy's notification is already accepted. A failed confirmation must
        # never prompt the visitor to submit the same inquiry again.
        confirmation = confirmation_email(form, fields["First name"], message["Reply-To"].addresses[0])
        try:
            confirmation_id = self.server.deliver(confirmation, f"{self.path}/{submission}/confirmation")
        except OSError as error:
            LOGGER.warning("Confirmation failed for %s (%s)", self.path, type(error).__name__)
        else:
            LOGGER.info("Resend accepted confirmation for %s %s", self.path, confirmation_id)
        self.success()

    def success(self):
        if self.headers.get("Accept") == "application/json":
            self.send_json(HTTPStatus.OK, "Thank you. Your request was sent.")
            return
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", THANKS_PATH)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def send_json(self, status: HTTPStatus, message: str):
        body = json.dumps({"message": message}).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def result(self, status: HTTPStatus, title: str, path: str, link: str = "Return to the form"):
        if self.headers.get("Accept") == "application/json":
            self.send_json(status, title)
            return
        body = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="noindex">
  <title>{escape(title)} | Amy Jaffe Nutrition</title>
  <style>
    body {{ background: #f7f1e9; color: #39182d; font: 1rem/1.6 system-ui, sans-serif; margin: 0; }}
    main {{ max-width: 37rem; margin: min(12vh, 6rem) auto; padding: 2rem; }}
    h1 {{ font: 2.5rem/1.15 Georgia, serif; }}
    a {{ color: inherit; }}
  </style>
</head>
<body><main><p>Amy Jaffe Nutrition</p><h1>{escape(title)}</h1>
<p><a href="{escape(path)}">{escape(link)}</a></p></main></body>
</html>""".encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    with InquiryServer(
        ("127.0.0.1", 43128),
        os.environ["RESEND_API_KEY"],
    ) as service:
        service.serve_forever()
