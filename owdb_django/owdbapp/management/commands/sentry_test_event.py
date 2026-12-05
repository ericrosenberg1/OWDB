"""Send one Sentry test event from a real request, with marker values to check.

Runs a POST through Django's own WSGI handler and the production middleware,
carrying a marker in a cookie, a custom header, the query string and the body.
The view captures an exception and answers 200, so nothing reaches
``django.request`` or the admin error mail. The command prints the event id
and the markers. Open the event in Sentry and search it for each marker: none
may appear.

    python manage.py sentry_test_event

``manage.py shell`` and ``python -c`` never report (settings.NON_REPORTING_COMMANDS),
which is why this is a management command.
"""

import io
import json
import uuid
from wsgiref.util import setup_testing_defaults

import sentry_sdk
from django.core.handlers.wsgi import WSGIHandler
from django.core.management.base import BaseCommand, CommandError
from django.http import HttpResponse
from django.test.utils import override_settings
from django.urls import path
from django.views.decorators.csrf import csrf_exempt

TEST_PATH = "/__sentry-test-event__/"
_result = {}


@csrf_exempt
def _capture(request):
    try:
        raise RuntimeError(f"OWDB Sentry test event {_result['run']}")
    except RuntimeError:
        _result["event_id"] = sentry_sdk.capture_exception()
    return HttpResponse("ok")


urlpatterns = [path(TEST_PATH.strip("/") + "/", _capture)]


def run_test_request():
    """Send the marked request through the WSGI handler. Returns (event_id, markers, status)."""
    run = uuid.uuid4().hex[:12]
    markers = {
        "cookie": f"cookie-{run}",
        "header": f"header-{run}",
        "query": f"query-{run}",
        "body": f"body-{run}",
        "ip": "203.0.113.77",
    }
    _result.clear()
    _result["run"] = run
    body = json.dumps({"note": markers["body"]}).encode()
    environ = {
        "REQUEST_METHOD": "POST",
        "PATH_INFO": TEST_PATH,
        "QUERY_STRING": f"token={markers['query']}",
        "CONTENT_TYPE": "application/json",
        "CONTENT_LENGTH": str(len(body)),
        "wsgi.input": io.BytesIO(body),
        "HTTP_HOST": "localhost",
        "HTTP_COOKIE": f"sessionid={markers['cookie']}; theme={markers['cookie']}",
        "HTTP_X_CUSTOM_HEADER": markers["header"],
        "HTTP_X_FORWARDED_FOR": markers["ip"],
        "HTTP_X_FORWARDED_PROTO": "https",
        "HTTP_X_FORWARDED_PORT": "443",
        "REMOTE_ADDR": markers["ip"],
    }
    setup_testing_defaults(environ)
    statuses = []

    def start_response(status, headers, exc_info=None):
        statuses.append(status)

    with override_settings(ROOT_URLCONF=__name__):
        response = WSGIHandler()(environ, start_response)
        b"".join(response)
        if hasattr(response, "close"):
            response.close()
    return _result.get("event_id"), markers, statuses[0] if statuses else None


class Command(BaseCommand):
    help = "Send one Sentry test event from a marked request and print its id."

    def handle(self, *args, **options):
        if not sentry_sdk.get_client().is_active():
            raise CommandError("Sentry is off: SENTRY_DSN is unset or init failed.")
        event_id, markers, status = run_test_request()
        sentry_sdk.flush(timeout=10)
        if not event_id:
            raise CommandError(f"No event captured (HTTP {status}).")
        self.stdout.write(f"event_id {event_id}")
        self.stdout.write(f"status {status}")
        for name, value in markers.items():
            self.stdout.write(f"marker {name} {value}")
