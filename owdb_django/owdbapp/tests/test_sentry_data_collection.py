"""What leaves for Sentry on sentry-sdk 3, with the options sentry_setup.py ships.

sentry-sdk 3 replaced ``send_default_pii`` with ``data_collection``, whose
defaults send the signed-in user, request bodies, cookies, headers, and query
strings. It also stopped making events from ``logger.exception`` unless
``LoggingIntegration`` gets ``event_level``. These tests run the real
``init_sentry`` with a transport that records envelopes (no network), push
requests through Django, and read what the SDK hands the transport.
"""

import io
import json
import logging
from wsgiref.util import setup_testing_defaults

import sentry_sdk
from django.conf import settings
from django.contrib.auth.models import User
from django.core.handlers.wsgi import WSGIHandler
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import path
from django.views.decorators.csrf import csrf_exempt
from sentry_sdk.transport import Transport

from owdb_django import sentry_setup
from owdb_django.owdbapp.management.commands import sentry_test_event

BODY_MARKER = "body-marker-7f3a"
COOKIE_MARKER = "cookie-marker-91bc"
QUERY_MARKER = "query-marker-55de"
HEADER_MARKER = "header-marker-88aa"
LOCAL_MARKER = "local-marker-c40e"
EMAIL_MARKER = "sentry-probe@example.com"

log = logging.getLogger("owdb_django.tests.sentry_data_collection")


class Capture(Transport):
    def __init__(self):
        super().__init__({"dsn": None})
        self.envelopes = []

    def capture_envelope(self, envelope):
        self.envelopes.append(envelope)

    def items(self, *types):
        return [i for e in self.envelopes for i in e.items if i.type in types]

    def events(self):
        return [i.payload.json for i in self.items("event")]

    def text(self):
        out = []
        for envelope in self.envelopes:
            for item in envelope.items:
                payload = item.payload.json
                if payload is None:
                    payload = item.payload.get_bytes().decode("utf-8", "replace")
                out.append(payload)
        return json.dumps(out, default=str)


@csrf_exempt
def boom(request):
    password = LOCAL_MARKER  # noqa: F841, a frame local with a sensitive name
    log.info("an info line for the breadcrumb trail")
    raise RuntimeError("boom")


urlpatterns = [path("boom/", boom)]


class SentryCaptureMixin:
    def setUp(self):
        super().setUp()
        self.capture = Capture()
        sentry_setup.init_sentry(
            "https://public@o0.ingest.sentry.io/0",
            transport=self.capture,
            traces_sample_rate=1.0,
        )

    def tearDown(self):
        sentry_sdk.get_client().close()
        sentry_sdk.get_global_scope().set_client(None)
        super().tearDown()


class InitOptionsTests(SentryCaptureMixin, TestCase):
    def test_options_use_sentry_3_names(self):
        options = sentry_sdk.get_client().options
        self.assertNotIn("send_default_pii", options)
        self.assertNotIn("profiles_sample_rate", options)
        self.assertEqual(options["profile_lifecycle"], "trace")
        dc = options["data_collection"]
        self.assertIs(dc["user_info"], False)
        self.assertEqual(dc["http_bodies"], [])
        self.assertEqual(dc["cookies"], {"mode": "off"})
        self.assertEqual(dc["http_headers"], {"request": {"mode": "off"}})
        self.assertEqual(dc["url_query_params"], {"mode": "off"})
        self.assertIs(dc["gen_ai"]["inputs"], False)
        self.assertIs(dc["database_query_data"], False)


def wsgi_post(path, cookie=""):
    """POST through Django's WSGIHandler, the path gunicorn takes, so the
    Django integration's WSGI wrapper attaches request data as in production."""
    body = json.dumps({"note": BODY_MARKER}).encode()
    environ = {
        "REQUEST_METHOD": "POST",
        "PATH_INFO": path,
        "QUERY_STRING": f"token={QUERY_MARKER}&q={QUERY_MARKER}",
        "CONTENT_TYPE": "application/json",
        "CONTENT_LENGTH": str(len(body)),
        "wsgi.input": io.BytesIO(body),
        "HTTP_HOST": "localhost",
        "HTTP_COOKIE": cookie or f"theme={COOKIE_MARKER}",
        "HTTP_X_CUSTOM_HEADER": HEADER_MARKER,
        "HTTP_X_FORWARDED_FOR": "203.0.113.77",
        "HTTP_X_FORWARDED_PROTO": "https",
        "HTTP_X_FORWARDED_PORT": "443",
        "REMOTE_ADDR": "203.0.113.77",
    }
    setup_testing_defaults(environ)
    statuses = []
    response = WSGIHandler()(
        environ, lambda status, headers, exc_info=None: statuses.append(status)
    )
    b"".join(response)
    response.close()
    return statuses[0]


@override_settings(ROOT_URLCONF=__name__)
class RequestEventTests(SentryCaptureMixin, TestCase):
    def post_boom(self, cookie=""):
        with self.assertLogs("django.request", "ERROR"):
            status = wsgi_post("/boom/", cookie)
        self.assertTrue(status.startswith("500"), status)
        sentry_sdk.flush()

    def test_request_event_has_no_cookies_headers_query_or_body(self):
        self.post_boom()
        events = self.capture.events()
        self.assertTrue(events, "the failing request made no error event")
        request = events[0].get("request", {})
        self.assertTrue(request.get("url"), "the event lost its request context")
        for key in ("cookies", "headers", "data", "query_string"):
            self.assertFalse(request.get(key), key)
        text = self.capture.text()
        for marker in (BODY_MARKER, COOKIE_MARKER, QUERY_MARKER, HEADER_MARKER, "203.0.113.77"):
            self.assertNotIn(marker, text, marker)

    def test_no_user_identity_on_the_event(self):
        user = User.objects.create_user("sentryprobe", EMAIL_MARKER, "pw-for-tests-only")
        client = Client()
        client.force_login(user)
        session = client.cookies[settings.SESSION_COOKIE_NAME].value
        self.post_boom(f"{settings.SESSION_COOKIE_NAME}={session}")
        event = self.capture.events()[0]
        self.assertFalse(event.get("user"))
        text = self.capture.text()
        self.assertNotIn(EMAIL_MARKER, text)
        self.assertNotIn("sentryprobe", text)
        self.assertNotIn(session, text)

    def test_sensitive_frame_locals_are_filtered(self):
        self.post_boom()
        self.assertNotIn(LOCAL_MARKER, self.capture.text())


class LoggingEventTests(SentryCaptureMixin, TestCase):
    def test_logger_exception_makes_an_event(self):
        """3.x makes none unless LoggingIntegration gets event_level."""
        try:
            raise ValueError("kaboom")
        except ValueError:
            log.exception("exception line")
        sentry_sdk.flush()
        self.assertIn("exception line", self.capture.text())

    def test_a_captured_exception_makes_an_event(self):
        try:
            raise ValueError("captured-directly")
        except ValueError:
            sentry_sdk.capture_exception()
        sentry_sdk.flush()
        self.assertIn("captured-directly", self.capture.text())

    def test_info_lines_are_breadcrumbs_not_events_or_sentry_logs(self):
        log.info("only an info line")
        log.error("then an error")
        sentry_sdk.flush()
        self.assertEqual(self.capture.items("log"), [])
        events = self.capture.events()
        self.assertEqual(len(events), 1)
        crumbs = [c.get("message") for c in events[0]["breadcrumbs"]["values"]]
        self.assertIn("only an info line", crumbs)

    def test_transport_logger_never_makes_an_event(self):
        logging.getLogger(sentry_setup.TRANSPORT_LOGGER).error("Sentry send raised")
        sentry_sdk.flush()
        self.assertEqual(self.capture.events(), [])


class TestEventCommandTests(SentryCaptureMixin, TestCase):
    def test_command_sends_one_event_with_no_markers(self):
        event_id, markers, status = sentry_test_event.run_test_request()
        sentry_sdk.flush()
        self.assertTrue(status.startswith("200"), status)
        events = self.capture.events()
        self.assertEqual([e["event_id"] for e in events], [event_id])
        self.assertTrue(events[0]["request"].get("url"))
        text = self.capture.text()
        for name, value in markers.items():
            self.assertNotIn(value, text, name)

    def test_command_refuses_when_sentry_is_off(self):
        from django.core.management.base import CommandError

        sentry_sdk.get_client().close()
        sentry_sdk.get_global_scope().set_client(None)
        with self.assertRaises(CommandError):
            call_command("sentry_test_event")
