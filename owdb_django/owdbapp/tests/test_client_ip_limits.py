"""Rate limits key on an address the client can't choose, and resend has limits."""

from datetime import timedelta

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from owdb_django.client_ip import get_client_ip
from owdb_django.owdbapp import views
from owdb_django.owdbapp.models import EmailVerificationToken, UserProfile

from .proxied_client import proxied_client

PROXY = "172.18.0.5"


class GetClientIPTest(SimpleTestCase):
    def ip(self, remote_addr, **headers):
        return get_client_ip(RequestFactory().get("/", REMOTE_ADDR=remote_addr, **headers))

    def test_trusted_proxy_names_the_visitor(self):
        self.assertEqual(self.ip(PROXY, HTTP_CF_CONNECTING_IP="203.0.113.9"), "203.0.113.9")
        self.assertEqual(self.ip(PROXY, HTTP_CF_CONNECTING_IP="2001:DB8::1"), "2001:db8::1")

    def test_header_from_any_other_peer_is_ignored(self):
        self.assertEqual(
            self.ip("198.51.100.7", HTTP_CF_CONNECTING_IP="203.0.113.9"), "198.51.100.7"
        )

    def test_missing_or_malformed_header_falls_back_to_the_peer(self):
        self.assertEqual(self.ip(PROXY), PROXY)
        self.assertEqual(self.ip(PROXY, HTTP_CF_CONNECTING_IP="not-an-ip"), PROXY)

    def test_x_forwarded_for_is_never_read(self):
        self.assertEqual(self.ip(PROXY, HTTP_X_FORWARDED_FOR="203.0.113.9"), PROXY)

    @override_settings(TRUSTED_PROXY_NETWORKS=[])
    def test_no_trusted_networks_means_remote_addr(self):
        self.assertEqual(self.ip(PROXY, HTTP_CF_CONNECTING_IP="203.0.113.9"), PROXY)


class SharedAddressLimitTest(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client = proxied_client()

    def login(self, visitor, forwarded):
        return self.client.post(
            reverse("login"),
            {"username": "nobody", "password": "wrong"},
            REMOTE_ADDR=PROXY,
            HTTP_CF_CONNECTING_IP=visitor,
            HTTP_X_FORWARDED_FOR=forwarded,
        )

    def test_login_limit_holds_when_x_forwarded_for_changes(self):
        for i in range(10):
            self.login("203.0.113.9", f"192.0.2.{i}")
        self.assertContains(self.login("203.0.113.9", "192.0.2.99"), "Too many login attempts")
        self.assertNotContains(self.login("203.0.113.10", "192.0.2.1"), "Too many login attempts")

    def admin_login(self, visitor, password):
        return self.client.post(
            reverse("admin:login"),
            {"username": "boss", "password": password},
            REMOTE_ADDR=PROXY,
            HTTP_CF_CONNECTING_IP=visitor,
        )

    def test_admin_login_shares_the_limit(self):
        User.objects.create_superuser("boss", "boss@example.com", "right-password")
        for _ in range(5):
            self.login("203.0.113.9", "192.0.2.1")
            self.assertEqual(self.admin_login("203.0.113.9", "wrong").status_code, 200)
        self.assertEqual(self.admin_login("203.0.113.9", "right-password").status_code, 429)
        self.assertEqual(self.admin_login("203.0.113.10", "right-password").status_code, 302)

    def test_anonymous_api_limit_holds_when_x_forwarded_for_changes(self):
        url = reverse("api-wrestler-list")
        meta = {"REMOTE_ADDR": PROXY, "HTTP_CF_CONNECTING_IP": "203.0.113.9"}
        for i in range(100):
            self.client.get(url, HTTP_X_FORWARDED_FOR=f"192.0.2.{i}", **meta)
        response = self.client.get(url, HTTP_X_FORWARDED_FOR="192.0.2.200", **meta)
        self.assertEqual(response.status_code, 429)


class ResendVerificationLimitTest(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def client_for(self, name):
        user = User.objects.create_user(username=name, email=f"{name}@example.com", password="x")
        UserProfile.objects.create(user=user, email_verified=False, can_contribute=False)
        client = proxied_client()
        client.force_login(user)
        return client

    def resend(self, client, visitor="203.0.113.9"):
        return client.post(
            reverse("resend_verification"),
            REMOTE_ADDR=PROXY,
            HTTP_CF_CONNECTING_IP=visitor,
            follow=True,
        )

    def test_get_sends_nothing(self):
        response = self.client_for("getter").get(reverse("resend_verification"))
        self.assertRedirects(response, reverse("verification_pending"))
        self.assertEqual(len(mail.outbox), 0)

    def test_pending_page_posts_the_resend(self):
        response = self.client_for("viewer").get(reverse("verification_pending"))
        self.assertContains(
            response, f'<form method="post" action="{reverse("resend_verification")}">'
        )

    def test_per_email_limit_holds_across_addresses_and_workers(self):
        client = self.client_for("target")
        for i in range(views.RESEND_LIMIT_PER_EMAIL):
            self.resend(client, visitor=f"203.0.113.{i}")
            cache.clear()  # another worker has an empty in-memory cache
        live = EmailVerificationToken.objects.get(used=False)

        response = self.resend(client, visitor="203.0.113.200")

        self.assertContains(response, "Too many verification emails")
        self.assertEqual(len(mail.outbox), views.RESEND_LIMIT_PER_EMAIL)
        live.refresh_from_db()
        self.assertFalse(live.used)  # the last link we sent still works

        EmailVerificationToken.objects.update(created_at=timezone.now() - timedelta(hours=2))
        self.resend(client, visitor="203.0.113.201")
        self.assertEqual(len(mail.outbox), views.RESEND_LIMIT_PER_EMAIL + 1)

    def test_per_address_limit_holds_across_accounts(self):
        for i in range(views.RESEND_LIMIT_PER_ADDRESS):
            self.resend(self.client_for(f"user{i}"))
        response = self.resend(self.client_for("onemore"))
        self.assertContains(response, "Too many verification emails")
        self.assertEqual(len(mail.outbox), views.RESEND_LIMIT_PER_ADDRESS)
