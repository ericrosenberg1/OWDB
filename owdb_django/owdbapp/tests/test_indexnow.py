"""IndexNow key file and the indexnow_submit command (HTTP mocked)."""

import json
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from ..management.commands import indexnow_submit as cmd

KEY = "0123456789abcdef0123456789abcdef"
INDEX = (
    "<sitemapindex><sitemap><loc>https://wrestlingdb.org/sitemap-static.xml</loc></sitemap>"
    "<sitemap><loc>https://wrestlingdb.org/sitemap-wrestlers.xml</loc></sitemap></sitemapindex>"
)
STATIC = (
    "<urlset><url><loc>https://wrestlingdb.org/</loc></url>"
    "<url><loc>https://wrestlingdb.org/books/</loc></url>"
    "<url><loc>https://wrestlingdb.org/account/</loc></url></urlset>"
)
WRESTLERS = (
    "<urlset><url><loc>https://wrestlingdb.org/wrestlers/a/</loc></url>"
    "<url><loc>https://wrestlingdb.org/wrestlers/b/</loc></url>"
    "<url><loc>https://wrestlingdb.org/</loc></url></urlset>"
)


class FakeHeaders(dict):
    def get(self, k, d=None):
        return super().get(k, d)


def fake_fetch(url, method="GET"):
    pages = {
        "https://wrestlingdb.org/sitemap.xml": INDEX,
        "https://wrestlingdb.org/sitemap-static.xml": STATIC,
        "https://wrestlingdb.org/sitemap-wrestlers.xml": WRESTLERS,
    }
    if method == "HEAD":
        noindex = url.endswith("/books/")
        return 200, FakeHeaders({"X-Robots-Tag": "noindex, follow"} if noindex else {}), ""
    return 200, FakeHeaders(), pages[url]


@override_settings(INDEXNOW_KEY=KEY)
class KeyFileTests(TestCase):
    def test_serves_key_as_plain_text(self):
        response = self.client.get(f"/{KEY}.txt")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content.decode(), KEY)
        self.assertEqual(response["Content-Type"].split(";")[0], "text/plain")

    def test_other_key_is_404(self):
        self.assertEqual(self.client.get("/wrong.txt").status_code, 404)

    @override_settings(INDEXNOW_KEY="")
    def test_no_key_configured_is_404(self):
        self.assertEqual(self.client.get(f"/{KEY}.txt").status_code, 404)
        self.assertEqual(self.client.get("/.txt").status_code, 404)


@override_settings(INDEXNOW_KEY=KEY)
class SubmitCommandTests(TestCase):
    def run_cmd(self, *args):
        out = StringIO()
        call_command("indexnow_submit", *args, stdout=out)
        return out.getvalue()

    def test_dry_run_counts_and_skips_without_posting(self):
        with (
            mock.patch.object(cmd, "fetch", fake_fetch),
            mock.patch.object(cmd, "post_batch") as post,
        ):
            out = self.run_cmd("--dry-run")
        post.assert_not_called()
        # home, wrestlers a and b. Skipped: /account/ (robots), /books/ (noindex), duplicate home.
        self.assertIn("3 URLs to send, 1 skipped as disallowed, 1 skipped as noindex", out)

    def test_posts_urls_in_one_batch(self):
        with (
            mock.patch.object(cmd, "fetch", fake_fetch),
            mock.patch.object(cmd, "post_batch", return_value=200) as post,
        ):
            out = self.run_cmd()
        post.assert_called_once_with(
            "https://wrestlingdb.org",
            KEY,
            [
                "https://wrestlingdb.org/",
                "https://wrestlingdb.org/wrestlers/a/",
                "https://wrestlingdb.org/wrestlers/b/",
            ],
        )
        self.assertIn("batch 1: 3 URLs, HTTP 200", out)

    def test_splits_into_batches_of_at_most_the_limit(self):
        with (
            mock.patch.object(cmd, "fetch", fake_fetch),
            mock.patch.object(cmd, "BATCH_SIZE", 2),
            mock.patch.object(cmd, "post_batch", return_value=202) as post,
        ):
            out = self.run_cmd()
        self.assertEqual([len(c.args[2]) for c in post.call_args_list], [2, 1])
        self.assertIn("batch 2: 1 URLs, HTTP 202", out)

    def test_refused_batch_raises(self):
        with (
            mock.patch.object(cmd, "fetch", fake_fetch),
            mock.patch.object(cmd, "post_batch", return_value=403),
        ):
            with self.assertRaises(CommandError):
                self.run_cmd()

    @override_settings(INDEXNOW_KEY="")
    def test_missing_key_raises(self):
        with self.assertRaises(CommandError):
            self.run_cmd("--dry-run")

    def test_post_body_carries_host_key_and_key_location(self):
        captured = {}

        class Resp:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake_urlopen(req, timeout=0):
            captured["url"] = req.full_url
            captured["body"] = json.loads(req.data)
            return Resp()

        with mock.patch.object(cmd.urllib.request, "urlopen", fake_urlopen):
            status = cmd.post_batch("https://wrestlingdb.org", KEY, ["https://wrestlingdb.org/"])
        self.assertEqual(status, 200)
        self.assertEqual(captured["url"], "https://api.indexnow.org/indexnow")
        self.assertEqual(
            captured["body"],
            {
                "host": "wrestlingdb.org",
                "key": KEY,
                "keyLocation": f"https://wrestlingdb.org/{KEY}.txt",
                "urlList": ["https://wrestlingdb.org/"],
            },
        )
