"""robots.txt Disallow rules and noindex on empty, unfiltered list pages."""

from django.test import TestCase
from django.urls import reverse

from ..models import TrainingSchool, Wrestler
from ..sitemaps import SITEMAPS


class RobotsDisallowTests(TestCase):
    def test_disallows_private_paths_under_all_agents(self):
        body = self.client.get("/robots.txt").content.decode()
        group = body.split("User-agent: *", 1)[1]
        for path in ("/api/", "/account/", "/login/", "/signup/", "/logout/", "/admin/"):
            self.assertIn(f"Disallow: {path}\n", group)

    def test_keeps_sitemap_line_and_content_signals(self):
        body = self.client.get("/robots.txt").content.decode()
        self.assertIn("Sitemap: https://wrestlingdb.org/sitemap.xml", body)
        self.assertIn("content signals", body)

    def test_public_paths_stay_allowed(self):
        body = self.client.get("/robots.txt").content.decode()
        for path in ("/wrestlers/", "/events/", "/training-schools/"):
            self.assertNotIn(f"Disallow: {path}", body)


class EmptyListNoindexTests(TestCase):
    def test_empty_unfiltered_list_sends_noindex(self):
        response = self.client.get(reverse("training_schools"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["X-Robots-Tag"], "noindex, follow")

    def test_empty_list_with_page_params_still_noindex(self):
        response = self.client.get(reverse("training_schools"), {"per_page": "50"})
        self.assertEqual(response["X-Robots-Tag"], "noindex, follow")

    def test_empty_because_of_search_is_unchanged(self):
        TrainingSchool.objects.create(name="Hart Dungeon")
        response = self.client.get(reverse("training_schools"), {"q": "zzzzz"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("X-Robots-Tag", response)

    def test_list_with_records_stays_indexable(self):
        TrainingSchool.objects.create(name="Hart Dungeon")
        response = self.client.get(reverse("training_schools"))
        self.assertNotIn("X-Robots-Tag", response)

    def test_other_empty_list_is_noindex_and_filled_list_is_not(self):
        self.assertEqual(self.client.get(reverse("wrestlers"))["X-Robots-Tag"], "noindex, follow")
        Wrestler.objects.create(name="Test Wrestler")
        self.assertNotIn("X-Robots-Tag", self.client.get(reverse("wrestlers")))

    def test_home_page_has_no_noindex(self):
        self.assertNotIn("X-Robots-Tag", self.client.get("/"))

    def test_training_schools_stay_out_of_sitemap(self):
        self.assertNotIn("training-schools", SITEMAPS)
        static = SITEMAPS["static"]().items()
        self.assertNotIn("training_schools", static)
