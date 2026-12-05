"""sentry-sdk 3 setup for OWDB.

sentry-sdk 3 removed ``send_default_pii`` and ``profiles_sample_rate``. Its
replacement, ``data_collection``, sends more by default than
``send_default_pii=False`` did: the signed-in user, request bodies, cookies,
request headers, query strings, SQL parameters, and AI prompts and replies
(the Anthropic integration auto-enables because WrestleBot imports
``anthropic``). ``DATA_COLLECTION`` turns each of those off on purpose.

3.x also stopped enabling ``LoggingIntegration`` by default, so without it
``logger.exception`` (mail failures, admin_email_handler.py) makes no event.

``owdbapp/tests/test_sentry_data_collection.py`` sends real requests through
``init_sentry`` with a recording transport and reads the envelopes.
"""

import logging
import os

DATA_COLLECTION = {
    "user_info": False,
    "http_bodies": [],
    "graphql": {"document": False, "variables": False},
    "gen_ai": {"inputs": False, "outputs": False},
    "mcp": {"inputs": False, "outputs": False},
    "database_query_data": False,
    "queues": False,
    # Mode "off" sends nothing. The guide's denylist example still collects
    # every key it doesn't recognise.
    "http_headers": {"request": {"mode": "off"}},
    "cookies": {"mode": "off"},
    "url_query_params": {"mode": "off"},
    # The SDK's denylist filters locals named like password, token, key and
    # session. A view's `request` local still serialised as its repr, which
    # carries the full path and query string, so filter it and the other
    # names that hold user input too.
    "stack_frame_variables": {
        "mode": "denylist",
        "terms": ["request", "email", "cookie", "header", "body"],
    },
}

TRANSPORT_LOGGER = "owdb_django.sentry_transport"


def init_sentry(dsn, **overrides):
    """Start the SDK. ``overrides`` replace init keywords (the tests pass a transport)."""
    import sentry_sdk
    from sentry_sdk.integrations.django import DjangoIntegration
    from sentry_sdk.integrations.logging import (
        LoggingIntegration,
        ignore_logger,
        ignore_logger_for_events,
    )

    from owdb_django.sentry_transport import LoggedHttpTransport

    kwargs = {
        "dsn": dsn,
        "environment": os.getenv("APP_ENV", "development"),
        "integrations": [
            # Cache keys can carry user input, so no cache spans.
            DjangoIntegration(cache_spans=False),
            # `level` now means Sentry Logs, which we leave off.
            # `breadcrumb_level` is the old `level`, and `event_level` makes
            # logger.error and logger.exception file events.
            LoggingIntegration(
                level=None,
                breadcrumb_level=logging.INFO,
                event_level=logging.ERROR,
            ),
        ],
        "traces_sample_rate": float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", "0.2")),
        # Continuous profiling replaced profiles_sample_rate in 3.x.
        "profile_session_sample_rate": float(os.getenv("SENTRY_PROFILES_SAMPLE_RATE", "0.2")),
        "profile_lifecycle": "trace",
        "data_collection": DATA_COLLECTION,
        # Still valid in 3.x. http_bodies=[] already drops bodies, this keeps
        # the integrations from reading them at all.
        "max_request_body_size": "never",
        "release": os.getenv("SENTRY_RELEASE"),
        # Logs why an envelope was lost and retries a dropped connection
        # once. See sentry_transport.py.
        "transport": LoggedHttpTransport,
    }
    kwargs.update(overrides)
    sentry_sdk.init(**kwargs)
    # The transport's own warnings must never become Sentry events. In 3.x
    # ignore_logger only covers Sentry Logs, events and breadcrumbs need
    # ignore_logger_for_events.
    ignore_logger_for_events(TRANSPORT_LOGGER)
    ignore_logger(TRANSPORT_LOGGER)
