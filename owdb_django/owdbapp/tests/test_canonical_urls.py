"""One URL per object: pk URLs 301 to slug URLs, every page carries rel=canonical.

Google filed slug pages as "Duplicate without user-selected canonical" because
both /<type>/<pk>/ and /<type>/<slug>/ answered 200 and no page named its own
URL (ROS-5103, ROS-5106).
"""

import re
from datetime import date

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from ..models import Book, Event, Promotion, Venue, Wrestler
from .proxied_client import proxied_client

CANONICAL_RE = re.compile(r'<link rel="canonical" href="([^"]+)">')


class PkRedirectTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.book = Book.objects.create(title="Have a Nice Day")
        cls.wrestler = Wrestler.objects.create(name="Ann One")
        cls.promotion = Promotion.objects.create(name="Alpha Wrestling")
        cls.event = Event.objects.create(
            name="Show", date=date(2026, 1, 1), promotion=cls.promotion
        )
        cls.venue = Venue.objects.create(name="Test Arena")
        # slugify("9000") == "9000": the <int:pk> route catches this slug.
        cls.numeric_venue = Venue.objects.create(name="9000")
        cls.rejected = Wrestler.objects.create(name="Cid Rejected", verification_state="rejected")

    def setUp(self):
        self.client = proxied_client()

    def test_pk_url_301s_to_slug_url(self):
        cases = [
            ("book_detail", self.book),
            ("wrestler_detail", self.wrestler),
            ("promotion_detail", self.promotion),
            ("event_detail", self.event),
            ("venue_detail", self.venue),
        ]
        for url_name, obj in cases:
            with self.subTest(url_name):
                response = self.client.get(reverse(url_name, args=[obj.pk]))
                self.assertEqual(response.status_code, 301)
                self.assertEqual(response["Location"], reverse(f"{url_name}_slug", args=[obj.slug]))

    def test_redirect_keeps_query_string(self):
        response = self.client.get(reverse("book_detail", args=[self.book.pk]) + "?ref=x&y=1")
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response["Location"], f"/books/{self.book.slug}/?ref=x&y=1")

    def test_slug_url_serves_200(self):
        response = self.client.get(reverse("book_detail_slug", args=[self.book.slug]))
        self.assertEqual(response.status_code, 200)

    def test_numeric_slug_is_not_redirected(self):
        self.assertEqual(self.numeric_venue.slug, "9000")
        response = self.client.get(reverse("venue_detail", args=[self.numeric_venue.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["venue"], self.numeric_venue)

    def test_hidden_object_pk_still_404s(self):
        response = self.client.get(reverse("wrestler_detail", args=[self.rejected.pk]))
        self.assertEqual(response.status_code, 404)

    def test_missing_pk_404s(self):
        response = self.client.get(reverse("book_detail", args=[999999]))
        self.assertEqual(response.status_code, 404)

    def test_sitemap_lists_pk_url_for_numeric_slug(self):
        cache.clear()
        body = self.client.get("/sitemap-venues.xml").content.decode()
        self.assertIn(f"/venues/{self.numeric_venue.pk}/</loc>", body)
        self.assertNotIn("/venues/9000/</loc>", body)
        self.assertIn(f"/venues/{self.venue.slug}/</loc>", body)


class CanonicalTagTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.book = Book.objects.create(title="Have a Nice Day")
        cls.wrestler = Wrestler.objects.create(name="Ann One")
        cls.promotion = Promotion.objects.create(name="Alpha Wrestling")
        cls.venue = Venue.objects.create(name="Test Arena")

    def setUp(self):
        self.client = proxied_client()

    def canonical(self, path):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200, path)
        found = CANONICAL_RE.findall(response.content.decode())
        self.assertEqual(len(found), 1, f"{path}: {found}")
        return found[0]

    def test_every_public_page_has_a_self_canonical(self):
        paths = [
            reverse("index"),
            reverse("about"),
            reverse("wrestlers"),
            reverse("promotions"),
            reverse("venues"),
            reverse("books"),
            reverse("wrestler_detail_slug", args=[self.wrestler.slug]),
            reverse("promotion_detail_slug", args=[self.promotion.slug]),
            reverse("venue_detail_slug", args=[self.venue.slug]),
            reverse("book_detail_slug", args=[self.book.slug]),
        ]
        for path in paths:
            with self.subTest(path):
                self.assertEqual(self.canonical(path), f"https://wrestlingdb.org{path}")

    def test_canonical_drops_tracking_query_strings(self):
        path = reverse("book_detail_slug", args=[self.book.slug])
        self.assertEqual(self.canonical(path + "?utm_source=x"), f"https://wrestlingdb.org{path}")

    def test_page_one_canonical_has_no_page_param(self):
        path = reverse("wrestlers")
        self.assertEqual(self.canonical(path + "?page=1"), f"https://wrestlingdb.org{path}")
