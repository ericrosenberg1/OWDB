# OWDB — Claude Code Instructions

## Tech stack
- Django 6.0 on Python 3.14 (`requirements.txt` pins `>=6.0.7,<6.1`, capped by
  django-celery-beat 2.9.0) with Celery for background tasks. 6.0 is not an LTS, the next
  LTS is 6.2.
- SQLite in production and in dev, PostgreSQL only in CI
- Deploy and host details live in private ops docs. If a `CLAUDE.local.md`
  exists next to this file, read it for machine-specific notes.
- Sentry error monitoring via `sentry-sdk>=3.0.2,<4` (no `[django]` extra in 3.x). Init lives
  in `owdb_django/sentry_setup.py`. 3.x dropped `send_default_pii` for `data_collection`,
  which collects cookies, headers, query params, bodies, the user, SQL params, and AI prompts
  unless each is set off, so `DATA_COLLECTION` sets every one off. The frame-variable denylist
  also names `request`, whose repr carries the full path and query string. 3.x leaves
  `LoggingIntegration` off, so it's passed with `event_level=ERROR`, and `ignore_logger` now only
  covers Sentry Logs (`ignore_logger_for_events` covers events). `test_sentry_data_collection.py`
  reads the real envelopes. `python manage.py sentry_test_event` sends one marked request
  through the WSGI handler and prints the event id and markers to search for in Sentry.
  Run the deploy check as `docker exec -e APP_ENV=verify <web container> python manage.py
  sentry_test_event`, so the event lands in the `verify` environment, which the issue intake
  skips. Then resolve the issue. Django's test `Client` skips `WSGIHandler.__call__`, so the
  Sentry request context comes back empty there. Envelope tests call `WSGIHandler()` directly.
  Since 2026-10-08 the init uses
  `LoggedHttpTransport` (`owdb_django/sentry_transport.py`, ported from FreelancerDashboard).
  It logs the exception or HTTP status behind every lost envelope to the console as a
  `Sentry ...` warning and retries a dropped connection once. The SDK files every loss as
  `network_error` with no cause otherwise. It overrides private SDK methods, so
  `test_sentry_transport.py` fails if an SDK upgrade renames them.
- A failed mail send is never swallowed. Signup and resend-verification keep their
  user-facing message but call `logger.exception`, and admin error mail uses
  `LoggedAdminEmailHandler` (`owdb_django/admin_email_handler.py`), which sends with
  `fail_silently=False` and logs the failure. Sentry's logging integration files each as an
  event. Any new `send_mail` follows the same pattern, pinned by `test_mail_failure_logging.py`.

## Auto-fix guidelines
- **Test command:** `python manage.py test owdb_django.owdbapp.tests --verbosity=0`
  The app is installed as `owdb_django.owdbapp`, so a bare `owdbapp.tests` label
  fails with `ModuleNotFoundError: No module named 'owdbapp'` instead of running
  anything.
- **Gates run locally, not in GitHub Actions** (retired 2026-09-03). `.githooks/pre-push`
  runs `scripts/ci-gates.sh`: `ruff check`, `ruff format --check`, then the full suite.
  Run `ruff format .` before pushing. `.githooks/pre-commit` runs infra-leak-guard,
  which blocks host names, paths and other private infra details from this public repo.
- Only modify files directly named in the stack trace
- Do not create or modify Django migrations — post a comment on the issue instead
- Do not modify `models.py` without a migration — post a comment
- Error handling: Django's `Http404`, `PermissionDenied`, or raise with context
- Follow isort import ordering already in each file

## File map
- `owdb_django/owdbapp/views.py` — HTTP request handlers
- `owdb_django/owdbapp/models.py` — ORM models (requires migration for schema changes)
- `owdb_django/owdbapp/scrapers/` — Cagematch, TMDB, Wikipedia, etc.
- `owdb_django/owdbapp/tasks.py` — Celery background tasks
- `owdb_django/wrestlebot/` — AI enrichment logic (a sibling app, NOT under `owdbapp/`;
  the legacy in-app `owdbapp.wrestlebot` module was removed)
- `owdb_django/settings.py` — Django settings (never hardcode secrets)
- `owdb_django/owdbapp/tests/` — test suite

## Conventions and known behavior
- **Review gate.** Public pages read through `.public()`, which hides only `rejected`
  rows (`candidate` stays visible). `MatchQuerySet.public()` also drops matches whose
  event is rejected. When a filter joins through events or matches, use
  `__in=<public subquery>`, not a negated multi-valued `Q`, which Django turns into
  "has no rejected row anywhere". Left unfiltered on purpose: `wrestlebot_health`
  lifetime totals, `tasks.py` counts, admin's `TVShow.episode_count`, all wrestlebot code.
- `accuracy_contract.enforce()` keeps a `rejected` status unchanged, so a re-extraction
  never lifts a human or Earl rejection.
- Rating and detail-URL maps (`UserRating.ENTITY_TYPE_CHOICES` and both view maps) must
  list the same entity types. A test pins them together. The wrestlebot writes
  `"tv_show"`, not `"tvshow"`.
- **TV episodes.** `ingest_episode_list()` tries Wikipedia's numbered episode list, then
  falls back to the specials list (WWE Raw and SmackDown have no numbered list). The
  ingester upserts on `(promotion, name, date)`, so any change to generated episode names
  needs a data migration in the same release or every episode duplicates.
- Leave these alone: the third SmackDown table shape (a colspan Taping and Airing pair
  with identical headers, so nothing says which date aired), and the TMDB route, which
  stays dormant until a `TMDB_API_KEY` and `TVShow.tmdb_id` exist.
- **Sitemap.** `/sitemap.xml` is an index of 14 sections (`owdbapp/sitemaps.py`, one class per
  record type plus a static section), cached an hour. Gated types read through `.public()`, and
  querysets use `.only()` so a page costs two queries. Matches and episodes use pk URLs, the
  rest use slugs. `robots_txt` names the sitemap, and Cloudflare adds its content-signal block
  on top. A new public detail route needs a section there. `test_sitemaps.py` loads every
  listed URL, so a broken page fails the suite.
- **IndexNow.** We serve `INDEXNOW_KEY` at `/<key>.txt` (`views.indexnow_key`, 404 for any
  other key or an unset key). Run `python manage.py indexnow_submit [--dry-run]` to read the live
  sitemap, drop URLs that `ROBOTS_DISALLOW` covers and static-section pages that send
  `noindex`, and post the rest to api.indexnow.org in batches of at most 10,000. The key is
  public by design but lives in the prod `.env`. Bing's `SubmitUrlBatch` caps this site at 100 a
  day, so use this command for a full resend. `test_indexnow.py` mocks the HTTP calls.
  A host crontab line on the production host runs it weekly (no celery beat entry, since celery
  is off there). The command keeps no state and resends the whole sitemap each run. Details in
  `CLAUDE.local.md`.
- The legacy `owdbapp` scrapers and Commons image fetch are off the beat schedule
  (decided 2026-09-10, `docs/autonomy-schedule-consolidation.md`). The task functions
  remain. WrestleBot is the one ingestion path.
