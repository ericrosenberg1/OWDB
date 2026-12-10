"""
Management command: send every sitemap URL to IndexNow (Bing, Yandex, and others).

Reads the live sitemap index, collects each section's URLs, drops any URL that
robots.txt disallows or that answers with a noindex header, and posts the rest
to https://api.indexnow.org/indexnow in batches of at most 10,000. The key
comes from `INDEXNOW_KEY` and the site serves it at /<key>.txt.

Usage:
    python manage.py indexnow_submit --dry-run
    python manage.py indexnow_submit
    python manage.py indexnow_submit --site https://wrestlingdb.org
"""

import json
import re
import urllib.error
import urllib.request
from urllib.parse import urlparse

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from owdb_django.owdbapp.views import ROBOTS_DISALLOW

ENDPOINT = "https://api.indexnow.org/indexnow"
BATCH_SIZE = 10000
USER_AGENT = "wrestlingdb-indexnow"
LOC_RE = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")
# Home and the list pages sit in the static section and send noindex when empty.
NOINDEX_PROBE_SECTION = "sitemap-static.xml"


def fetch(url, method="GET"):
    """Return (status, headers, body text) for one request. HTTP errors return their status."""
    req = urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.headers, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.headers, ""


def post_batch(site, key, urls):
    """Post one batch and return the HTTP status."""
    host = urlparse(site).netloc
    body = json.dumps(
        {
            "host": host,
            "key": key,
            "keyLocation": f"{site}/{key}.txt",
            "urlList": urls,
        }
    ).encode()
    req = urllib.request.Request(
        ENDPOINT,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": USER_AGENT},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code


def is_disallowed(url):
    path = urlparse(url).path
    return any(path.startswith(prefix) for prefix in ROBOTS_DISALLOW)


class Command(BaseCommand):
    help = "Send every sitemap URL to IndexNow, skipping disallowed and noindex pages."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run", action="store_true", help="Count the URLs and send nothing."
        )
        parser.add_argument(
            "--site", default="https://wrestlingdb.org", help="Site origin to read."
        )

    def collect(self, site):
        """Return (urls, skipped_disallowed, skipped_noindex) from the live sitemap."""
        status, _, index = fetch(f"{site}/sitemap.xml")
        if status != 200:
            raise CommandError(f"{site}/sitemap.xml answered HTTP {status}")
        sections = LOC_RE.findall(index)
        urls, seen = [], set()
        disallowed = noindex = 0
        for section in sections:
            status, _, text = fetch(section)
            if status != 200:
                raise CommandError(f"{section} answered HTTP {status}")
            probe = section.endswith(NOINDEX_PROBE_SECTION)
            for url in LOC_RE.findall(text):
                if url in seen:
                    continue
                seen.add(url)
                if is_disallowed(url):
                    disallowed += 1
                    continue
                if probe:
                    _, headers, _ = fetch(url, method="HEAD")
                    if "noindex" in (headers.get("X-Robots-Tag") or "").lower():
                        noindex += 1
                        continue
                urls.append(url)
        return urls, disallowed, noindex

    def handle(self, *args, **options):
        site = options["site"].rstrip("/")
        key = getattr(settings, "INDEXNOW_KEY", "")
        if not key:
            raise CommandError("INDEXNOW_KEY is not set")
        urls, disallowed, noindex = self.collect(site)
        self.stdout.write(
            f"{len(urls)} URLs to send, {disallowed} skipped as disallowed, {noindex} skipped as noindex"
        )
        if options["dry_run"]:
            return
        failed = 0
        for n, start in enumerate(range(0, len(urls), BATCH_SIZE), 1):
            batch = urls[start : start + BATCH_SIZE]
            status = post_batch(site, key, batch)
            self.stdout.write(f"batch {n}: {len(batch)} URLs, HTTP {status}")
            if status not in (200, 202):
                failed += 1
        if failed:
            raise CommandError(f"{failed} batch(es) did not answer 200 or 202")
