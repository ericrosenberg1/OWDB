"""Pagination links point page 1 at the bare path, never at `?page=1`."""

from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse

from ..models import Wrestler
from ..templatetags.pagination_tags import page_href


class PageHrefTests(SimpleTestCase):
    def href(self, url, number):
        return page_href({"request": RequestFactory().get(url)}, number)

    def test_page_one_is_the_bare_path(self):
        self.assertEqual(self.href("/wrestlers/?page=3", 1), "/wrestlers/")

    def test_later_pages_carry_the_page_number(self):
        self.assertEqual(self.href("/wrestlers/", 2), "/wrestlers/?page=2")

    def test_search_and_page_size_survive(self):
        self.assertEqual(
            self.href("/wrestlers/?page=2&q=hart&per_page=50", 1),
            "/wrestlers/?q=hart&per_page=50",
        )
        self.assertEqual(
            self.href("/wrestlers/?q=bret+hart", 3),
            "/wrestlers/?page=3&q=bret+hart",
        )

    def test_other_params_are_dropped(self):
        self.assertEqual(self.href("/wrestlers/?utm_source=x&page=2", 1), "/wrestlers/")

    def test_no_request_still_returns_a_link(self):
        self.assertEqual(page_href({}, 1), "?")
        self.assertEqual(page_href({}, 2), "?page=2")


class ListPaginationLinkTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        Wrestler.objects.bulk_create(
            [Wrestler(name=f"Wrestler {i:02d}", slug=f"wrestler-{i:02d}") for i in range(60)]
        )

    def test_page_two_links_first_and_previous_to_the_bare_path(self):
        path = reverse("wrestlers")
        body = self.client.get(path, {"page": 2}).content.decode()
        self.assertNotIn("?page=1", body)
        self.assertIn(f'href="{path}" aria-label="First"', body)
        self.assertIn(f'href="{path}" aria-label="Previous"', body)
        self.assertIn(f'href="{path}?page=3"', body)

    def test_page_one_links_forward(self):
        path = reverse("wrestlers")
        body = self.client.get(path).content.decode()
        self.assertIn(f'href="{path}?page=2"', body)
        self.assertNotIn("?page=1", body)

    def test_search_stays_on_page_links(self):
        path = reverse("wrestlers")
        body = self.client.get(path, {"page": 2, "q": "Wrestler"}).content.decode()
        self.assertIn(f'href="{path}?q=Wrestler" aria-label="First"', body)
        self.assertIn(f'href="{path}?page=3&amp;q=Wrestler"', body)
