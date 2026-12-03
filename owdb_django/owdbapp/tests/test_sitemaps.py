"""Sitemap index, sections, and robots.txt."""

import re
from datetime import date
from xml.etree import ElementTree

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from ..models import Event, Match, Promotion, Title, Wrestler
from ..sitemaps import SITEMAPS, MatchSitemap, WrestlerSitemap

NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}


def locs(response):
    root = ElementTree.fromstring(response.content)
    return [el.text for el in root.findall(".//sm:loc", NS)]


class SitemapTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.promotion = Promotion.objects.create(name="Alpha Wrestling")
        cls.rejected_promotion = Promotion.objects.create(
            name="Junk Wrestling", verification_state="rejected"
        )
        cls.w1 = Wrestler.objects.create(name="Ann One")
        cls.w2 = Wrestler.objects.create(name="Bea Two")
        cls.w_rejected = Wrestler.objects.create(name="Cid Rejected", verification_state="rejected")
        cls.event = Event.objects.create(
            name="Show", date=date(2026, 1, 1), promotion=cls.promotion
        )
        cls.rejected_event = Event.objects.create(
            name="Bad Show",
            date=date(2026, 1, 2),
            promotion=cls.promotion,
            verification_state="rejected",
        )
        cls.match = Match.objects.create(event=cls.event, match_order=1)
        cls.match_on_rejected_event = Match.objects.create(event=cls.rejected_event, match_order=1)
        Title.objects.create(name="World Title", promotion=cls.promotion)

    def setUp(self):
        cache.clear()

    def test_index_is_xml_and_lists_every_section(self):
        response = self.client.get("/sitemap.xml")
        self.assertEqual(response.status_code, 200)
        self.assertIn("xml", response["Content-Type"])
        found = locs(response)
        for name in SITEMAPS:
            self.assertIn(f"https://testserver/sitemap-{name}.xml", found)

    def test_each_section_answers_200_with_xml(self):
        for name in SITEMAPS:
            response = self.client.get(f"/sitemap-{name}.xml")
            self.assertEqual(response.status_code, 200, name)
            self.assertIn("xml", response["Content-Type"], name)

    def test_wrestlers_count_matches_queryset_and_hide_rejected(self):
        response = self.client.get("/sitemap-wrestlers.xml")
        found = locs(response)
        self.assertEqual(len(found), Wrestler.objects.public().count())
        self.assertEqual(len(found), len(WrestlerSitemap().items()))
        self.assertIn(f"https://testserver/wrestlers/{self.w1.slug}/", found)
        self.assertNotIn(f"https://testserver/wrestlers/{self.w_rejected.slug}/", found)

    def test_rejected_promotion_and_event_absent(self):
        promos = locs(self.client.get("/sitemap-promotions.xml"))
        self.assertEqual(len(promos), 1)
        self.assertNotIn(f"/promotions/{self.rejected_promotion.slug}/", " ".join(promos))
        events = locs(self.client.get("/sitemap-events.xml"))
        self.assertEqual(events, [f"https://testserver/events/{self.event.slug}/"])

    def test_matches_use_pk_and_drop_matches_of_rejected_events(self):
        found = locs(self.client.get("/sitemap-matches.xml"))
        self.assertEqual(found, [f"https://testserver/matches/{self.match.pk}/"])
        self.assertEqual(len(found), len(MatchSitemap().items()))

    def test_every_listed_url_resolves_and_none_is_private_or_filtered(self):
        for name in SITEMAPS:
            for url in locs(self.client.get(f"/sitemap-{name}.xml")):
                path = url.replace("https://testserver", "")
                self.assertNotIn("?", path)
                for private in ("/admin/", "/login/", "/signup/", "/account/", "/favorites/"):
                    self.assertFalse(path.startswith(private), path)
                self.assertEqual(self.client.get(path, secure=True).status_code, 200, path)

    def test_static_section_lists_home_and_lists(self):
        found = locs(self.client.get("/sitemap-static.xml"))
        self.assertIn("https://testserver/", found)
        self.assertIn("https://testserver/wrestlers/", found)
        self.assertNotIn("https://testserver/login/", found)

    def test_lastmod_present_for_stamped_rows(self):
        body = self.client.get("/sitemap-wrestlers.xml").content.decode()
        self.assertEqual(len(re.findall("<lastmod>", body)), Wrestler.objects.public().count())

    def test_no_per_row_queries(self):
        for i in range(20):
            Wrestler.objects.create(name=f"Extra {i}")
        cache.clear()
        with self.assertNumQueries(2):
            self.client.get("/sitemap-wrestlers.xml")

    def test_robots_names_sitemap(self):
        response = self.client.get("/robots.txt")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Sitemap: https://wrestlingdb.org/sitemap.xml", response.content.decode())
        self.assertEqual(reverse("robots_txt"), "/robots.txt")

    def test_robots_keeps_cloudflare_content_signals(self):
        body = self.client.get("/robots.txt").content.decode()
        self.assertIn("# ai-train: training or fine-tuning AI models.", body)
        self.assertIn("ARTICLE 4 OF THE EUROPEAN UNION", body)

    def test_hot100_history_page_renders(self):
        """The sitemap lists this page, so it must not 500."""
        from ..models import Hot100Ranking

        Hot100Ranking.objects.create(year=2026, month=11, is_published=True)
        response = self.client.get("/hot100/history/", secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "November 2026")
