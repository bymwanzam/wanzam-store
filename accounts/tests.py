"""Sign in with Google."""
import base64
import json
import time
from unittest import mock
from urllib.parse import parse_qs, urlparse

from django.test import TestCase, override_settings
from django.urls import reverse

from .models import User

GOOGLE = {"GOOGLE_CLIENT_ID": "cid.apps.googleusercontent.com", "GOOGLE_CLIENT_SECRET": "secret",
          "SITE_URL": "https://shop.test", "ALLOWED_HOSTS": ["shop.test", "www.shop.test"]}


def id_token(**claims):
    def part(d):
        return base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return f"{part({'alg': 'RS256'})}.{part(claims)}.sig"


@override_settings(**GOOGLE)
class GoogleSignInTests(TestCase):
    def setUp(self):
        self.client.defaults["HTTP_HOST"] = "shop.test"  # the SITE_URL host, where Google sends people back

    def start(self, next_url="", app=""):
        params = {"next": next_url} if next_url else {}
        if app:
            params["app"] = app
        resp = self.client.get(reverse("accounts:google_start"), params)
        self.assertEqual(resp.status_code, 302)
        query = parse_qs(urlparse(resp["Location"]).query)
        self.assertEqual(query["redirect_uri"], ["https://shop.test/accounts/google/callback/"])
        self.assertEqual(query["client_id"], [GOOGLE["GOOGLE_CLIENT_ID"]])
        return query["state"][0], query["nonce"][0]

    def come_back(self, state, real_nonce, **overrides):
        claims = {"iss": "https://accounts.google.com", "aud": GOOGLE["GOOGLE_CLIENT_ID"], "sub": "g-123",
                  "email": "Ama@Gmail.com", "email_verified": True, "given_name": "Ama", "family_name": "Mensah",
                  "exp": int(time.time()) + 300, "nonce": real_nonce}
        claims.update(overrides)
        reply = mock.Mock(ok=True, status_code=200)
        reply.json.return_value = {"id_token": id_token(**claims), "access_token": "x"}
        with mock.patch("accounts.google.requests.post", return_value=reply) as post:
            resp = self.client.get(reverse("accounts:google_callback"), {"state": state, "code": "abc"})
        return resp, post

    def signed_in_as(self):
        return int(self.client.session.get("_auth_user_id", 0) or 0)

    def test_button_shows_only_when_set_up(self):
        self.assertContains(self.client.get(reverse("accounts:login")), "Continue with Google")
        self.assertContains(self.client.get(reverse("accounts:signup")), "Continue with Google")
        with self.settings(GOOGLE_CLIENT_ID=""):
            self.assertNotContains(self.client.get(reverse("accounts:login")), "Continue with Google")

    def test_new_person_gets_an_account(self):
        state, nonce = self.start(next_url="/cart/")
        resp, post = self.come_back(state, nonce)
        self.assertRedirects(resp, "/cart/", fetch_redirect_response=False)
        user = User.objects.get(email="ama@gmail.com")
        self.assertEqual((user.first_name, user.last_name, user.google_id), ("Ama", "Mensah", "g-123"))
        self.assertFalse(user.has_usable_password())
        self.assertEqual(self.signed_in_as(), user.pk)
        self.assertEqual(post.call_args.kwargs["data"]["code"], "abc")

    def test_existing_email_is_linked_not_duplicated(self):
        user = User.objects.create_user(email="ama@gmail.com", password="pw-12345678")
        state, nonce = self.start()
        self.come_back(state, nonce)
        user.refresh_from_db()
        self.assertEqual(user.google_id, "g-123")
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(self.signed_in_as(), user.pk)
        self.assertTrue(user.check_password("pw-12345678"))  # password still works

    def test_linked_account_found_after_email_change(self):
        user = User.objects.create_user(email="new@x.com", google_id="g-123")
        state, nonce = self.start()
        self.come_back(state, nonce)
        self.assertEqual(self.signed_in_as(), user.pk)
        self.assertEqual(User.objects.count(), 1)

    def test_unverified_email_is_refused(self):
        User.objects.create_user(email="ama@gmail.com", password="pw-12345678")
        state, nonce = self.start()
        resp, _ = self.come_back(state, nonce, email_verified=False)
        self.assertRedirects(resp, reverse("accounts:login"), fetch_redirect_response=False)
        self.assertEqual(self.signed_in_as(), 0)

    def test_wrong_state_never_calls_google(self):
        state, nonce = self.start()
        resp, post = self.come_back("forged", nonce)
        post.assert_not_called()
        self.assertEqual(self.signed_in_as(), 0)
        # and the real state can't be reused after a failed attempt
        resp, post = self.come_back(state, nonce)
        post.assert_not_called()

    def test_token_checks(self):
        for bad in ({"aud": "someone-else"}, {"iss": "https://evil.test"}, {"exp": int(time.time()) - 10},
                    {"nonce": "other"}):
            state, nonce = self.start()
            self.come_back(state, nonce, **bad)
            self.assertEqual(self.signed_in_as(), 0, bad)
        self.assertFalse(User.objects.exists())

    def test_switched_off_account_cannot_sign_in(self):
        User.objects.create_user(email="ama@gmail.com", is_active=False)
        state, nonce = self.start()
        self.come_back(state, nonce)
        self.assertEqual(self.signed_in_as(), 0)

    def test_email_linked_to_another_google_account(self):
        User.objects.create_user(email="ama@gmail.com", google_id="g-999")
        state, nonce = self.start()
        self.come_back(state, nonce)
        self.assertEqual(self.signed_in_as(), 0)

    def test_outside_next_is_ignored(self):
        state, nonce = self.start(next_url="https://evil.test/")
        resp, _ = self.come_back(state, nonce)
        self.assertRedirects(resp, reverse("core:home"), fetch_redirect_response=False)

    def test_off_when_not_configured(self):
        with self.settings(GOOGLE_CLIENT_SECRET=""):
            resp = self.client.get(reverse("accounts:google_start"))
        self.assertRedirects(resp, reverse("accounts:login"), fetch_redirect_response=False)

    def test_starts_on_the_site_host_so_the_session_matches(self):
        # Visitor is on www., but Google returns to SITE_URL (no www): move them first.
        resp = self.client.get(reverse("accounts:google_start"), {"next": "/cart/"}, HTTP_HOST="www.shop.test")
        self.assertEqual(resp["Location"], "https://shop.test/accounts/google/?next=%2Fcart%2F")
        resp = self.client.get(reverse("accounts:google_start"))
        self.assertTrue(resp["Location"].startswith("https://accounts.google.com/"))

    # --- started from the Android app ---
    APP = "app-secret-0123456789abcdef"

    def app_pass(self, resp):
        """The pass the browser page hands back to the app."""
        self.assertEqual(resp.status_code, 200)
        link = resp.context["deep_link"]
        self.assertTrue(link.startswith("blessmarket://auth?token="))
        self.assertIn("package=store.blessmarket.app", resp.context["intent_link"])
        return parse_qs(urlparse(link).query)["token"][0]

    def test_app_sign_in_hands_back_to_the_app(self):
        state, nonce = self.start(next_url="/cart/", app=self.APP)
        resp, _ = self.come_back(state, nonce)
        token = self.app_pass(resp)
        self.assertEqual(self.signed_in_as(), 0)  # the browser itself is not signed in
        user = User.objects.get(email="ama@gmail.com")

        self.client.logout()  # the app's own window has its own cookies
        resp = self.client.get(reverse("accounts:app_login"), {"token": token, "n": self.APP})
        self.assertRedirects(resp, "/cart/", fetch_redirect_response=False)
        self.assertEqual(self.signed_in_as(), user.pk)

        # works only once
        self.client.logout()
        self.client.get(reverse("accounts:app_login"), {"token": token, "n": self.APP})
        self.assertEqual(self.signed_in_as(), 0)

    def test_app_pass_needs_the_apps_secret(self):
        state, nonce = self.start(app=self.APP)
        resp, _ = self.come_back(state, nonce)
        token = self.app_pass(resp)
        for n in ("", "someone-elses-secret-123"):
            resp = self.client.get(reverse("accounts:app_login"), {"token": token, "n": n})
            self.assertRedirects(resp, reverse("accounts:login"), fetch_redirect_response=False)
            self.assertEqual(self.signed_in_as(), 0)

    def test_app_pass_expires_and_cannot_be_forged(self):
        state, nonce = self.start(app=self.APP)
        resp, _ = self.come_back(state, nonce)
        token = self.app_pass(resp)
        later = time.time() + 301
        with mock.patch("django.core.signing.time.time", return_value=later):
            self.client.get(reverse("accounts:app_login"), {"token": token, "n": self.APP})
        self.assertEqual(self.signed_in_as(), 0)
        self.client.get(reverse("accounts:app_login"), {"token": token[:-2] + "xx", "n": self.APP})
        self.assertEqual(self.signed_in_as(), 0)

    def test_malformed_app_secret_means_a_normal_sign_in(self):
        state, nonce = self.start(app="short")
        resp, _ = self.come_back(state, nonce)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.signed_in_as(), User.objects.get().pk)


class OneAddressTests(TestCase):
    @override_settings(PREPEND_WWW=True, ALLOWED_HOSTS=["shop.test", "www.shop.test"])
    def test_bare_domain_goes_to_www(self):
        resp = self.client.get("/accounts/login/?next=/cart/", HTTP_HOST="shop.test")
        self.assertEqual(resp.status_code, 301)
        self.assertEqual(resp["Location"], "http://www.shop.test/accounts/login/?next=/cart/")
        self.assertEqual(self.client.get("/accounts/login/", HTTP_HOST="www.shop.test").status_code, 200)
