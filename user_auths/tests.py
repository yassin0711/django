from django.test import TestCase
from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse

from account.pins import verify_pin
from user_auths.models import CustomUser


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class RegistrationEmailVerificationTests(TestCase):
    def setUp(self):
        self.registration_url = reverse("user_auths:sign-up")
        self.registration_data = {
            "username": "new-customer",
            "email": "customer@example.com",
            "password1": "Strong-password-923!",
            "password2": "Strong-password-923!",
        }

    def test_registration_creates_inactive_user_and_sends_verification_email(self):
        response = self.client.post(self.registration_url, self.registration_data)

        user = CustomUser.objects.get(email="customer@example.com")
        self.assertFalse(user.is_active)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("/user/verify-email/", mail.outbox[0].body)
        self.assertRedirects(response, reverse("user_auths:sign-in"))

    def test_verification_activates_user(self):
        self.client.post(self.registration_url, self.registration_data)
        user = CustomUser.objects.get(email="customer@example.com")
        verification_path = mail.outbox[0].body.splitlines()[3]
        verification_url = verification_path.split("http://testserver", 1)[1]

        response = self.client.get(verification_url)

        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertEqual(len(mail.outbox), 2)
        pin = mail.outbox[1].body.split("PIN is: ")[1][:4]
        verify_pin(user, pin)
        self.assertEqual(mail.outbox[1].to, [user.email])
        self.assertRedirects(response, reverse("user_auths:sign-in"))

    def test_duplicate_email_is_rejected(self):
        CustomUser.objects.create_user(
            username="existing-customer",
            email="customer@example.com",
            password="Strong-password-923!",
        )

        response = self.client.post(self.registration_url, self.registration_data)

        self.assertEqual(CustomUser.objects.filter(email="customer@example.com").count(), 1)
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(response.status_code, 200)

    def test_pending_user_can_resend_verification_with_original_credentials(self):
        self.client.post(self.registration_url, self.registration_data)

        response = self.client.post(self.registration_url, self.registration_data)

        self.assertEqual(len(mail.outbox), 2)
        self.assertRedirects(response, reverse("user_auths:sign-in"))

    def test_pending_user_cannot_resend_with_wrong_password(self):
        self.client.post(self.registration_url, self.registration_data)
        retry_data = self.registration_data.copy()
        retry_data["password1"] = "Wrong-password-923!"
        retry_data["password2"] = "Wrong-password-923!"

        response = self.client.post(self.registration_url, retry_data)

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(response.status_code, 200)

    def test_two_customers_can_have_the_same_name(self):
        self.client.post(self.registration_url, self.registration_data)
        self.client.post(self.registration_url, {**self.registration_data, "email": "other@example.com"})
        self.assertEqual(CustomUser.objects.filter(username="new-customer").count(), 2)

    def test_unverified_customer_can_ask_for_a_new_link_when_signing_in(self):
        self.client.post(self.registration_url, self.registration_data)
        sign_in = reverse("user_auths:sign-in")
        credentials = {"email": "customer@example.com", "password": "Strong-password-923!"}
        self.assertFalse(self.client.post(sign_in, {**credentials, "password": "wrong"}).context["resend_token"])
        token = self.client.post(sign_in, credentials).context["resend_token"]
        self.client.post(reverse("user_auths:resend-verification"), {"token": token})
        self.assertEqual(len(mail.outbox), 2)
        self.client.post(reverse("user_auths:resend-verification"), {"token": "forged"})
        self.assertEqual(len(mail.outbox), 2)


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class SessionTests(TestCase):
    password = "Strong-password-923!"

    def setUp(self):
        cache.clear()
        self.user = CustomUser.objects.create_user(
            username="customer", email="customer@example.com", password=self.password
        )
        self.sign_in_url = reverse("user_auths:sign-in")

    def sign_in(self, **data):
        return self.client.post(
            self.sign_in_url, {"email": self.user.email, "password": self.password, **data}
        )

    def test_next_page_is_followed_only_inside_the_site(self):
        for next_url, expected in (
            ("/transactions/", "/transactions/"),
            ("https://evil.example/", reverse("account:dashboard")),
            ("//evil.example/", reverse("account:dashboard")),
        ):
            with self.subTest(next=next_url):
                self.client.logout()
                self.assertEqual(self.sign_in(next=next_url).url, expected)

    def test_stay_signed_in(self):
        self.sign_in()
        self.assertTrue(self.client.session.get_expire_at_browser_close())
        self.client.logout()
        self.sign_in(remember="on")
        self.assertFalse(self.client.session.get_expire_at_browser_close())

    def test_errors_do_not_reveal_who_has_an_account(self):
        known = self.sign_in(password="wrong")
        unknown = self.sign_in(email="nobody@example.com")
        for response in (known, unknown):
            self.assertContains(response, "The email or the password is incorrect.")

    def test_sign_in_is_limited(self):
        for _ in range(8):
            self.sign_in(password="wrong")
        self.assertContains(self.sign_in(), "Too many attempts")

    def test_sign_out_needs_a_form(self):
        self.client.force_login(self.user)
        url = reverse("user_auths:sign-out")
        self.assertContains(self.client.get(url), "Sign out of Kalesny Pay?")
        self.assertIn("_auth_user_id", self.client.session)
        self.client.post(url)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_password_reset(self):
        url = reverse("user_auths:password-reset")
        self.client.post(url, {"email": "nobody@example.com"})
        self.assertEqual(len(mail.outbox), 0)
        self.client.post(url, {"email": self.user.email})
        link = mail.outbox[0].body.split("http://testserver")[1].split()[0]
        form_url = self.client.get(link).url
        new = "Another-password-417!"
        self.client.post(form_url, {"new_password1": new, "new_password2": new})
        self.assertRedirects(self.sign_in(password=new), reverse("account:dashboard"), fetch_redirect_response=False)
        self.client.logout()
        self.assertContains(self.client.get(link), "This link no longer works")

    def test_password_change(self):
        self.client.force_login(self.user)
        url = reverse("account:password")
        new = "Another-password-417!"
        data = {"old_password": "wrong", "new_password1": new, "new_password2": new}
        self.assertEqual(self.client.post(url, data).status_code, 200)
        self.client.post(url, {**data, "old_password": self.password})
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(new))
        self.assertIn("_auth_user_id", self.client.session)
