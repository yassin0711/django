import csv
import io
import re
import threading
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urljoin, urlsplit

from django.contrib import admin
from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.test import (
    RequestFactory,
    SimpleTestCase,
    TestCase,
    TransactionTestCase,
    override_settings,
    skipUnlessDBFeature,
)
from django.urls import reverse
from PIL import Image

from account import pins
from account.admin import AccountResource
from account.models import KYC, Account
from core import activity, demo_cards, services, views
from core.admin_display import overview
from core.merchants import CATEGORIES
from core.models import (
    Budget, CardOperation, ContactMessage, CreditCard, Notification, SavedContact, Transaction,
)
from user_auths.models import CustomUser


TEST_PIN = "0123"
WRONG_PIN = "9999"

# The real hasher is slow on purpose.
fast_hashing = override_settings(
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"]
)


def create_customer(name, balance="100.00"):
    user = CustomUser.objects.create_user(
        username=name, email=f"{name}@example.com", password="Strong-password-923!"
    )
    Account.objects.filter(user=user).update(
        account_balance=Decimal(balance),
        pin_hash=pins.hash_pin(TEST_PIN),
        account_status="active",
    )
    KYC.objects.create(
        user=user,
        account=user.account,
        full_name=name,
        date_of_birth=datetime(2000, 1, 1, tzinfo=timezone.utc),
        identity_image="identity.png",
        signature="signature.png",
    )
    return CustomUser.objects.get(pk=user.pk)


def balance(user):
    return Account.objects.get(user=user).account_balance


class PinAndAmountTests(SimpleTestCase):
    def test_normalize_pin_accepts_surrounding_whitespace(self):
        self.assertEqual(pins.normalize_pin(" 0123 \n"), "0123")

    def test_normalize_pin_converts_unicode_decimal_digits(self):
        self.assertEqual(pins.normalize_pin("٠١٢٣"), "0123")

    def test_parse_amount_accepts_positive_amounts(self):
        self.assertEqual(services.parse_amount(" 10.505 "), Decimal("10.505"))

    def test_parse_amount_rejects_invalid_amounts(self):
        for value in (
            None, "", "abc", "NaN", "Infinity", "0", "-1", "0.0001", "1e-999", "1e30",
        ):
            with self.subTest(value=value), self.assertRaises(services.InvalidAmount):
                services.parse_amount(value)


@fast_hashing
class MoneyTestCase(TestCase):
    def setUp(self):
        self.alice = create_customer("alice")
        self.bob = create_customer("bob")
        self.mallory = create_customer("mallory")
        self.client.force_login(self.alice)

    def assertBalances(self, alice, bob):
        self.assertEqual(balance(self.alice), Decimal(alice))
        self.assertEqual(balance(self.bob), Decimal(bob))

    def url(self, name, user, transaction):
        return reverse(
            f"core:{name}", args=[user.account.account_number, transaction.transaction_id]
        )


class TransferTests(MoneyTestCase):
    def prepare(self, amount="40", recipient=None):
        recipient = recipient or self.bob
        self.client.post(
            reverse("core:amount-transfer-process", args=[recipient.account.account_number]),
            {"amount-send": amount, "description": "Rent"},
        )
        return Transaction.objects.order_by("-id").first()

    def execute(self, transaction, pin=None):
        return self.client.post(
            self.url("transfer-process", self.bob, transaction),
            {"pin-number": pin or TEST_PIN},
        )

    def test_transfer_moves_money_once(self):
        transfer = self.prepare("40.25")
        self.assertEqual(
            self.client.get(self.url("transfer-confirmation", self.bob, transfer)).status_code, 200
        )
        self.assertBalances("100.00", "100.00")

        response = self.execute(transfer)
        self.assertRedirects(response, self.url("transfer-completed", self.bob, transfer))
        self.assertBalances("59.75", "140.25")

        self.assertRedirects(self.execute(transfer), reverse("core:transactions"))
        self.assertBalances("59.75", "140.25")

    def test_invalid_amounts_are_rejected(self):
        for amount in ("-50", "0", "", "abc", "NaN", "0.0001", "100.01"):
            with self.subTest(amount=amount):
                self.assertIsNone(self.prepare(amount))
        self.assertBalances("100.00", "100.00")

    def test_transfer_to_own_account_is_rejected(self):
        self.assertIsNone(self.prepare("40", recipient=self.alice))

    def test_balance_is_checked_again_on_execution(self):
        transfers = [self.prepare("100") for _ in range(3)]
        for transfer in transfers:
            self.execute(transfer)
        self.assertBalances("0.00", "200.00")

    def test_incorrect_pin_does_not_move_money(self):
        transfer = self.prepare()
        response = self.execute(transfer, pin=WRONG_PIN)
        self.assertRedirects(response, self.url("transfer-confirmation", self.bob, transfer))
        self.assertBalances("100.00", "100.00")
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, "processing")

    def test_pending_negative_or_self_transfers_are_refused(self):
        """Such rows may exist from before amounts were validated."""
        for recipient, amount in ((self.bob, -50), (self.alice, 50)):
            transfer = Transaction.objects.create(
                user=self.alice, sender=self.alice, recipient=recipient,
                sender_account=self.alice.account, recipient_account=recipient.account,
                amount=amount, status="processing", transaction_type="transfer",
            )
            with self.subTest(amount=amount), self.assertRaises(services.PaymentError):
                services.execute_transfer(
                    self.alice, transfer.transaction_id, TEST_PIN
                )
        self.assertBalances("100.00", "100.00")

    def test_other_users_cannot_see_or_execute_a_transfer(self):
        transfer = self.prepare()
        self.client.force_login(self.mallory)
        for name in ("transfer-confirmation", "transfer-completed"):
            self.assertEqual(
                self.client.get(self.url(name, self.bob, transfer)).status_code, 404
            )
        self.assertEqual(
            self.execute(transfer, pin=TEST_PIN).status_code, 404
        )
        detail = reverse("core:transaction-detail", args=[transfer.transaction_id])
        self.assertEqual(self.client.get(detail).status_code, 404)
        # The recipient only sees the transfer once it is confirmed.
        self.client.force_login(self.bob)
        self.assertEqual(self.client.get(detail).status_code, 404)
        services.execute_transfer(self.alice, transfer.transaction_id, TEST_PIN)
        for user in (self.alice, self.bob):
            self.client.force_login(user)
            self.assertEqual(self.client.get(detail).status_code, 200)


class PinTests(MoneyTestCase):
    def account(self):
        return Account.objects.get(user=self.alice)

    def fail(self, times):
        for _ in range(times):
            with self.assertRaises(pins.PinError):
                pins.verify_pin(self.alice, WRONG_PIN)

    def request_new_pin(self):
        return self.client.post(reverse("account:new-pin"))

    def test_pin_is_not_stored_or_exported(self):
        self.assertNotIn(TEST_PIN, self.account().pin_hash.split("$"))
        exported = AccountResource().export(Account.objects.all())
        self.assertNotIn("pin_hash", exported.headers)
        self.assertIn("account_number", exported.headers)

    def test_hash_needs_the_secret_key(self):
        with override_settings(SECRET_KEY="another-key"):
            with self.assertRaises(pins.IncorrectPin):
                pins.verify_pin(self.alice, TEST_PIN)

    def test_correct_pin_resets_the_counter(self):
        self.fail(pins.MAX_PIN_ATTEMPTS - 1)
        pins.verify_pin(self.alice, TEST_PIN)
        self.assertEqual(self.account().failed_pin_attempts, 0)

    def test_blocked_after_too_many_attempts_until_a_new_pin_is_sent(self):
        transfer = services.create_transfer(self.alice, self.bob.account, "10", "")
        url = self.url("transfer-process", self.bob, transfer)
        for _ in range(pins.MAX_PIN_ATTEMPTS - 1):
            self.assertRedirects(
                self.client.post(url, {"pin-number": WRONG_PIN}),
                self.url("transfer-confirmation", self.bob, transfer),
            )
        for pin in (WRONG_PIN, TEST_PIN):
            response = self.client.post(url, {"pin-number": pin}, follow=True)
            self.assertRedirects(response, reverse("account:account"))
            self.assertContains(response, "Your PIN is blocked")
            self.assertContains(response, reverse("account:new-pin"))
        self.assertBalances("100.00", "100.00")

        self.request_new_pin()
        self.assertEqual(mail.outbox[0].to, [self.alice.email])
        new_pin = mail.outbox[0].body.split("PIN is: ")[1][:4]
        self.client.post(url, {"pin-number": new_pin})
        self.assertBalances("90.00", "110.00")

    def test_blocking_covers_payment_requests(self):
        sent = services.create_payment_request(self.alice, self.bob.account, "10", "")
        received = services.create_payment_request(self.bob, self.alice.account, "10", "")
        services.send_payment_request(self.bob, received.transaction_id, TEST_PIN)
        self.fail(pins.MAX_PIN_ATTEMPTS)
        for url in (
            self.url("amount-request-dispatch", self.bob, sent),
            self.url("settlement-processing", self.bob, received),
        ):
            self.assertRedirects(
                self.client.post(url, {"pin-number": TEST_PIN}), reverse("account:account")
            )
        self.assertBalances("100.00", "100.00")

    def test_malformed_pin_is_not_counted(self):
        for value in (None, "", "abcd", "123", "12345"):
            with self.subTest(value=value), self.assertRaises(pins.IncorrectPin):
                pins.verify_pin(self.alice, value)
        self.assertEqual(self.account().failed_pin_attempts, 0)

    def test_account_without_pin_is_told_to_request_one(self):
        Account.objects.filter(user=self.alice).update(pin_hash="")
        with self.assertRaises(pins.PinUnavailable):
            pins.verify_pin(self.alice, TEST_PIN)

    def test_new_pin_is_limited_and_requires_post(self):
        self.client.get(reverse("account:new-pin"))
        self.assertEqual(len(mail.outbox), 0)
        self.request_new_pin()
        self.request_new_pin()
        self.assertEqual(len(mail.outbox), 1)
        Account.objects.filter(user=self.alice).update(
            pin_sent_at=datetime.now(timezone.utc) - pins.NEW_PIN_COOLDOWN - timedelta(seconds=1)
        )
        self.request_new_pin()
        self.assertEqual(len(mail.outbox), 2)

    def test_pin_is_kept_when_the_email_fails(self):
        with patch("account.pins.send_mail", side_effect=OSError):
            self.request_new_pin()
        pins.verify_pin(self.alice, TEST_PIN)
        self.assertIsNone(self.account().pin_sent_at)


class PaymentRequestTests(MoneyTestCase):
    """Alice asks Bob for money."""

    def create(self, amount="30"):
        self.client.post(
            reverse("core:amount-request-process", args=[self.bob.account.account_number]),
            {"amount-request": amount, "description": "Lunch"},
        )
        return Transaction.objects.order_by("-id").first()

    def send(self, payment_request):
        return self.client.post(
            self.url("amount-request-dispatch", self.bob, payment_request),
            {"pin-number": TEST_PIN},
        )

    def settle(self, payment_request, payer, payee_account_of=None):
        self.client.force_login(payer)
        return self.client.post(
            self.url("settlement-processing", payee_account_of or self.alice, payment_request),
            {"pin-number": TEST_PIN},
        )

    def test_full_flow_settles_once(self):
        payment_request = self.create()
        response = self.client.get(reverse("core:transactions"))
        self.assertContains(
            response, self.url("amount-request-confirmation", self.bob, payment_request)
        )
        self.assertRedirects(
            self.send(payment_request),
            self.url("amount-request-completed", self.bob, payment_request),
        )

        self.client.force_login(self.bob)
        confirmation = self.url("settlement-confirmation", self.alice, payment_request)
        self.assertContains(self.client.get(reverse("core:transactions")), confirmation)
        self.assertEqual(self.client.get(confirmation).status_code, 200)
        self.assertRedirects(
            self.settle(payment_request, self.bob),
            self.url("settlement-completed", self.alice, payment_request),
        )
        self.assertBalances("130.00", "70.00")

        self.settle(payment_request, self.bob)
        self.assertBalances("130.00", "70.00")

    def test_invalid_amounts_and_own_account_are_rejected(self):
        for amount in ("-80", "0", "", "abc"):
            with self.subTest(amount=amount):
                self.assertIsNone(self.create(amount))
        with self.assertRaises(services.PaymentError):
            services.create_payment_request(self.alice, self.alice.account, "10", "")

    def test_request_must_be_sent_before_it_is_settled(self):
        payment_request = self.create()
        self.assertRedirects(
            self.settle(payment_request, self.bob), reverse("core:transactions")
        )
        self.assertBalances("100.00", "100.00")

    def test_only_the_payer_can_settle_and_only_to_the_requester(self):
        payment_request = self.create()
        self.send(payment_request)
        for payer, payee in (
            (self.alice, self.alice),
            (self.alice, self.bob),
            (self.mallory, self.alice),
            (self.bob, self.mallory),
        ):
            with self.subTest(payer=payer.username, payee=payee.username):
                response = self.settle(payment_request, payer, payee_account_of=payee)
                self.assertEqual(response.status_code, 404)
        self.assertBalances("100.00", "100.00")

    def test_insufficient_funds_is_reported(self):
        payment_request = self.create("500")
        self.send(payment_request)
        self.assertRedirects(
            self.settle(payment_request, self.bob),
            self.url("settlement-confirmation", self.alice, payment_request),
        )
        self.assertBalances("100.00", "100.00")

    def test_cancel_requires_post_and_ownership(self):
        payment_request = self.create()
        self.send(payment_request)
        url = reverse("core:cancel-payment-request", args=[payment_request.transaction_id])
        self.client.get(url)
        self.client.force_login(self.mallory)
        self.assertEqual(self.client.post(url).status_code, 404)
        self.assertTrue(Transaction.objects.exists())

        self.client.force_login(self.alice)
        self.client.post(url)
        self.assertFalse(Transaction.objects.exists())

    def test_settled_requests_and_transfers_cannot_be_cancelled(self):
        payment_request = self.create()
        self.send(payment_request)
        self.settle(payment_request, self.bob)
        transfer = services.create_transfer(self.alice, self.bob.account, "10", "")
        self.client.force_login(self.alice)
        for transaction in (payment_request, transfer):
            self.client.post(
                reverse("core:cancel-payment-request", args=[transaction.transaction_id])
            )
        self.assertEqual(Transaction.objects.count(), 2)


class CreditCardTests(MoneyTestCase):
    def setUp(self):
        super().setUp()
        self.card = CreditCard.objects.create(
            user=self.alice, name="Alice", card_number="4111", month=1, year=30, cvc="123"
        )

    def post(self, name, **data):
        return self.client.post(reverse(f"core:{name}", args=[self.card.card_id]), data)

    def assertFunds(self, account, card):
        self.card.refresh_from_db()
        self.assertEqual(balance(self.alice), Decimal(account))
        self.assertEqual(self.card.amount, Decimal(card))

    def test_fund_withdraw_and_remove(self):
        self.post("fund-card", **{"funding-amount": "60.50"})
        self.assertFunds("39.50", "60.50")
        self.post("withdraw-from-card", amount="20")
        self.assertFunds("59.50", "40.50")

        self.client.get(reverse("core:remove-card", args=[self.card.card_id]))
        self.assertTrue(CreditCard.objects.exists())
        self.post("remove-card")
        self.assertFalse(CreditCard.objects.exists())
        self.assertEqual(balance(self.alice), Decimal("100.00"))

    def test_invalid_amounts_do_not_move_money(self):
        for amount in ("-1000", "0", "", "abc", "100.01"):
            with self.subTest(amount=amount):
                self.post("fund-card", **{"funding-amount": amount})
                self.post("withdraw-from-card", amount=amount)
                self.assertFunds("100.00", "0.00")

    def test_card_with_negative_balance_cannot_be_removed(self):
        CreditCard.objects.filter(pk=self.card.pk).update(amount=-1000)
        self.post("remove-card")
        self.assertFunds("100.00", "-1000.00")

    def test_other_users_cannot_use_the_card(self):
        self.client.force_login(self.mallory)
        self.assertEqual(self.post("remove-card").status_code, 404)
        self.assertEqual(self.post("withdraw-from-card", amount="1").status_code, 404)


class AccessTests(MoneyTestCase):
    def test_anonymous_users_are_sent_to_sign_in(self):
        self.client.logout()
        account, transaction, card = ["1"], ["1", "2"], ["1"]
        for name, args in (
            ("amount-transfer", account), ("amount-transfer-process", account),
            ("transfer-confirmation", transaction), ("transfer-process", transaction),
            ("transfer-completed", transaction), ("amount-request", account),
            ("amount-request-process", account), ("amount-request-confirmation", transaction),
            ("amount-request-dispatch", transaction), ("amount-request-completed", transaction),
            ("settlement-confirmation", transaction), ("settlement-processing", transaction),
            ("settlement-completed", transaction), ("cancel-payment-request", card),
            ("card-details", card), ("fund-card", card),
            ("withdraw-from-card", card), ("remove-card", card),
            ("cards", []), ("new-card", []), ("edit-card", card), ("block-card", card),
            ("card-pay", card), ("card-operation", card), ("refund", card),
            ("transactions", []), ("statement", []), ("insights", []), ("deposit", []),
            ("notifications", []), ("notifications-read", []), ("notification-open", card),
            ("cancel-transfer", card), ("decline-payment-request", card),
        ):
            with self.subTest(name=name):
                response = self.client.post(reverse(f"core:{name}", args=args))
                self.assertEqual(response.status_code, 302)
                self.assertIn(reverse("user_auths:sign-in"), response.url)

    def test_page_links_lead_to_existing_pages(self):
        account = [self.bob.account.account_number]
        transfer = services.create_transfer(self.alice, self.bob.account, "1", "")
        request = services.create_payment_request(self.alice, self.bob.account, "1", "")
        pages = [
            reverse("core:index"), reverse("account:account"), reverse("account:dashboard"),
            reverse("core:transactions"), reverse("core:amount-transfer", args=account),
            reverse("core:amount-request", args=account),
            self.url("transfer-confirmation", self.bob, transfer),
            self.url("amount-request-confirmation", self.bob, request),
        ]
        links = {}
        for page in pages:
            response = self.client.get(page)
            self.assertEqual(response.status_code, 200, page)
            for link in re.findall(r'<a\s[^>]*?href="([^"]*)"', response.content.decode()):
                target = urlsplit(urljoin(page, link.strip()))
                if not target.scheme and not target.path.startswith("/cdn-cgi/"):
                    links.setdefault(target.path, page)
        for link, page in links.items():
            with self.subTest(link=link, page=page):
                self.assertNotEqual(self.client.get(link).status_code, 404)

    def test_saving_a_user_does_not_overwrite_the_balance(self):
        user = CustomUser.objects.get(pk=self.alice.pk)
        user.account  # caches the account with its current balance
        Account.objects.filter(user=user).update(account_balance=Decimal("5.00"))
        user.save()
        self.assertEqual(balance(user), Decimal("5.00"))


@fast_hashing
@skipUnlessDBFeature("has_select_for_update")
class ConcurrencyTests(TransactionTestCase):
    def run_together(self, *operations):
        barrier = threading.Barrier(len(operations))
        unexpected = []

        def run(operation):
            try:
                barrier.wait()
                operation()
            except services.PaymentError:
                pass
            except Exception as error:
                unexpected.append(error)
            finally:
                connection.close()

        threads = [threading.Thread(target=run, args=[op]) for op in operations]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(unexpected, [])

    def executing(self, sender, transfer):
        return lambda: services.execute_transfer(sender, transfer.transaction_id, TEST_PIN)

    def test_concurrent_transfers_cannot_overdraw_or_run_twice(self):
        alice, bob = create_customer("alice"), create_customer("bob")
        first = services.create_transfer(alice, bob.account, "60", "")
        second = services.create_transfer(alice, bob.account, "60", "")
        self.run_together(
            *[self.executing(alice, transfer) for transfer in (first, second) * 4]
        )
        self.assertEqual(balance(alice), Decimal("40.00"))
        self.assertEqual(balance(bob), Decimal("160.00"))

    def test_opposite_transfers_do_not_deadlock_or_lose_money(self):
        alice, bob = create_customer("alice"), create_customer("bob")
        operations = []
        for _ in range(5):
            operations.append(
                self.executing(alice, services.create_transfer(alice, bob.account, "10", ""))
            )
            operations.append(
                self.executing(bob, services.create_transfer(bob, alice.account, "5", ""))
            )
        self.run_together(*operations)
        self.assertEqual(balance(alice), Decimal("75.00"))
        self.assertEqual(balance(bob), Decimal("125.00"))

    def test_simultaneous_wrong_pins_cannot_exceed_the_limit(self):
        alice = create_customer("alice")
        checked = []

        def check(password, encoded):
            checked.append(password)
            return False

        def attempt():
            try:
                pins.verify_pin(alice, WRONG_PIN)
            except pins.PinError:
                pass

        with patch("account.pins.check_password", side_effect=check):
            self.run_together(*[attempt] * 12)
        self.assertEqual(len(checked), pins.MAX_PIN_ATTEMPTS)


class PageTests(MoneyTestCase):
    def test_amounts_are_shown_in_dinars_with_millimes(self):
        Account.objects.filter(user=self.alice).update(account_balance=Decimal("1234.5"))
        response = self.client.get(reverse("account:dashboard"))
        self.assertContains(response, "1,234.500\u00a0DT")
        self.assertContains(response, "Kalesny Pay")

    def test_unconfirmed_transactions_are_hidden_from_the_other_party(self):
        services.create_transfer(self.alice, self.bob.account, "1", "draft transfer")
        request = services.create_payment_request(self.alice, self.bob.account, "1", "draft request")
        url = reverse("core:transactions")
        self.assertContains(self.client.get(url), "draft", count=2)
        self.client.force_login(self.bob)
        self.assertNotContains(self.client.get(url), "draft")
        services.send_payment_request(self.alice, request.transaction_id, TEST_PIN)
        self.assertContains(self.client.get(url), "draft request")

    def test_list_filters(self):
        sent = services.create_transfer(self.alice, self.bob.account, "1", "to bob")
        services.execute_transfer(self.alice, sent.transaction_id, TEST_PIN)
        received = services.create_transfer(self.bob, self.alice.account, "1", "to alice")
        services.execute_transfer(self.bob, received.transaction_id, TEST_PIN)
        services.create_payment_request(self.alice, self.bob.account, "1", "asked")
        for show, expected in (
            ("", {"to bob", "to alice", "asked"}), ("sent", {"to bob"}),
            ("received", {"to alice"}), ("requests", {"asked"}), ("other", {"to bob", "to alice", "asked"}),
        ):
            with self.subTest(show=show):
                items = self.client.get(reverse("core:transactions"), {"show": show}).context["items"]
                self.assertEqual({item["object"].payment_description for item in items}, expected)

    def test_monthly_totals_follow_the_money(self):
        transfer = services.create_transfer(self.alice, self.bob.account, "10", "")
        services.execute_transfer(self.alice, transfer.transaction_id, TEST_PIN)
        request = services.create_payment_request(self.alice, self.bob.account, "4.5", "")
        services.send_payment_request(self.alice, request.transaction_id, TEST_PIN)
        services.settle_payment_request(self.bob, request.transaction_id, TEST_PIN)
        services.create_transfer(self.alice, self.bob.account, "50", "not confirmed")
        for user, money_in, money_out in ((self.alice, "4.5", "10"), (self.bob, "10", "4.5")):
            current = activity.monthly_totals(user)["months"][-1]
            self.assertEqual(
                (current["money_in"], current["money_out"]), (Decimal(money_in), Decimal(money_out))
            )

    def test_card_number_and_cvc_only_appear_on_the_page_of_the_card(self):
        card = CreditCard.objects.create(
            user=self.alice, name="Alice", card_number="4111222233334444", month=1, year=30, cvc="987"
        )
        for url in (reverse("account:dashboard"), reverse("core:cards")):
            response = self.client.get(url)
            self.assertContains(response, "4444")
            self.assertNotContains(response, "4111 2222")
            self.assertNotContains(response, "CVC")
        detail = reverse("core:card-details", args=[card.card_id])
        self.assertContains(self.client.get(detail), "4111 2222 3333 4444")
        self.client.force_login(self.bob)
        self.assertEqual(self.client.get(detail).status_code, 404)

    def test_users_without_kyc_are_sent_to_the_form(self):
        KYC.objects.filter(user=self.alice).delete()
        for name in ("transactions", "search-account", "request-search-users"):
            with self.subTest(name=name):
                self.assertRedirects(
                    self.client.get(reverse(f"core:{name}")), reverse("account:kyc-reg")
                )

    def test_search_accepts_a_spaced_number_and_excludes_oneself(self):
        url = reverse("core:search-account")
        number = self.bob.account.account_number
        response = self.client.post(url, {"account_number": f"{number[:3]}\u00a0{number[3:7]} {number[7:]}"})
        self.assertContains(response, reverse("core:amount-transfer", args=[number]))
        response = self.client.post(url, {"account_number": self.alice.account.account_number})
        self.assertContains(response, "This is your own account")


@fast_hashing
class SeedDemoTests(TestCase):
    def test_seed_is_repeatable_and_only_touches_demo_customers(self):
        other = create_customer("existing")
        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            for _ in range(2):
                call_command("seed_demo", password="Strong-password-923!", stdout=io.StringIO())
                self.assertEqual(CustomUser.objects.count(), 7)
                self.assertEqual(Transaction.objects.count(), 28)
                self.assertEqual(CreditCard.objects.count(), 5)
                self.assertEqual(len(list(Path(media).rglob("*.png"))), 18)
        self.assertEqual(balance(other), Decimal("100.00"))
        amira = CustomUser.objects.get(email="amira@example.com")
        pins.verify_pin(amira, "1956")
        self.assertTrue(self.client.login(email=amira.email, password="Strong-password-923!"))


class DemoCardTests(MoneyTestCase):
    """Issuing, editing, blocking and paying with simulated cards."""

    def create(self, **data):
        self.client.post(reverse("core:new-card"), {
            "card_type": "visa", "design": "sea", "name": "alice", "nickname": "", "monthly_limit": "", **data,
        })
        return CreditCard.objects.order_by("-id").first()

    def card_url(self, name, card):
        return reverse(f"core:{name}", args=[card.card_id])

    def pay(self, card, amount, merchant="zitoun"):
        self.client.post(self.card_url("card-pay", card), {"merchant": merchant, "amount": amount})
        return CardOperation.objects.first()

    def test_new_card_has_fictional_details(self):
        for card_type in ("visa", "master", "verve"):
            card = self.create(card_type=card_type, card_number="4242424242424242", cvc="999")
            self.assertEqual(card.card_type, card_type)
            self.assertNotEqual(card.card_number, "4242424242424242")
            self.assertEqual(len(card.card_number), 16)
            self.assertFalse(demo_cards.passes_luhn(card.card_number))
            self.assertFalse(card.is_expired)
            self.assertEqual(card.name, "ALICE")

    def test_luhn_recognises_published_numbers(self):
        for number in ("4242424242424242", "5555555555554444"):
            self.assertTrue(demo_cards.passes_luhn(number))

    def test_invalid_card_is_refused(self):
        for data in ({"card_type": "amex"}, {"design": "x"}, {"name": " "}, {"monthly_limit": "0"}):
            with self.subTest(data=data):
                self.assertIsNone(self.create(**data))

    def test_number_of_cards_is_limited(self):
        for _ in range(services.MAX_CARDS + 1):
            self.create()
        self.assertEqual(CreditCard.objects.count(), services.MAX_CARDS)

    def test_edit_changes_only_the_settings(self):
        card = self.create()
        CreditCard.objects.update(amount=5)
        self.client.post(self.card_url("edit-card", card), {
            "design": "tiles", "nickname": "Courses", "name": "Alice B", "monthly_limit": "50",
            "amount": "9999", "card_number": "1", "card_status": "",
        })
        edited = CreditCard.objects.get()
        self.assertEqual(
            (edited.design, edited.nickname, edited.name, edited.monthly_limit), ("tiles", "Courses", "ALICE B", 50)
        )
        self.assertEqual((edited.amount, edited.card_number, edited.card_status), (5, card.card_number, True))

    def test_payment_refund_and_history(self):
        card = self.create()
        services.fund_card(self.alice, card.card_id, "50")
        payment = self.pay(card, "20.5")
        self.assertEqual((payment.status, payment.merchant), ("approved", "Épicerie Dar Zitoun"))
        self.assertEqual(CreditCard.objects.get().amount, Decimal("29.5"))

        refund = reverse("core:refund", args=[payment.reference])
        self.client.post(refund)
        self.client.post(refund)
        self.assertEqual(CreditCard.objects.get().amount, Decimal("50"))
        self.assertEqual(CardOperation.objects.filter(kind="refund").count(), 1)

        self.client.post(self.card_url("remove-card", card))
        self.assertEqual(balance(self.alice), Decimal("100"))
        self.assertEqual(CardOperation.objects.count(), 4)
        for operation in CardOperation.objects.all():
            url = reverse("core:card-operation", args=[operation.reference])
            self.assertEqual(self.client.get(url).status_code, 200)

    def test_card_refuses_payments(self):
        card = self.create(monthly_limit="30")
        services.fund_card(self.alice, card.card_id, "40")
        self.assertIn("Not enough", self.pay(card, "40.001").decline_reason)
        self.assertEqual(self.pay(card, "20").status, "approved")
        self.assertIn("limit", self.pay(card, "10.001").decline_reason)
        self.assertEqual(self.pay(card, "10").status, "approved")

        self.client.post(self.card_url("block-card", card), {"block": "1"})
        self.assertIn("blocked", self.pay(card, "1").decline_reason)
        self.client.post(self.card_url("fund-card", card), {"funding-amount": "1"})
        self.assertEqual(CreditCard.objects.get().amount, 10)
        self.client.post(self.card_url("block-card", card), {"block": "0"})

        CreditCard.objects.update(month=1, year=20, monthly_limit=None)
        self.assertIn("expired", self.pay(card, "1").decline_reason)
        self.assertEqual(CreditCard.objects.get().amount, 10)

    def test_invalid_payments_are_not_recorded(self):
        card = self.create()
        self.assertIsNone(self.pay(card, "abc"))
        self.assertIsNone(self.pay(card, "-5"))
        self.assertIsNone(self.pay(card, "5", merchant="unknown"))

    def test_other_users_cannot_touch_a_card(self):
        card = self.create()
        services.fund_card(self.alice, card.card_id, "10")
        payment = self.pay(card, "5")
        self.client.force_login(self.mallory)
        for name in ("card-details", "edit-card", "card-pay", "block-card"):
            with self.subTest(name=name):
                response = self.client.post(self.card_url(name, card), {"merchant": "zitoun", "amount": "1", "block": "1"})
                self.assertEqual(response.status_code, 404)
        self.assertEqual(self.client.post(reverse("core:refund", args=[payment.reference])).status_code, 404)
        self.assertEqual(self.client.get(reverse("core:card-operation", args=[payment.reference])).status_code, 404)
        self.assertEqual(CreditCard.objects.get().amount, 5)


class AccountStatusTests(MoneyTestCase):
    def set_status(self, status):
        Account.objects.filter(user=self.alice).update(account_status=status)

    def test_only_an_active_account_can_pay(self):
        transfer = services.create_transfer(self.alice, self.bob.account, "1", "")
        card = services.create_card(self.alice, CreditCard(card_type="visa", name="ALICE", amount=10))
        for status in ("pending", "inactive"):
            self.set_status(status)
            with self.subTest(status=status):
                for action in (
                    lambda: services.execute_transfer(self.alice, transfer.transaction_id, TEST_PIN),
                    lambda: services.create_transfer(self.alice, self.bob.account, "1", ""),
                    lambda: services.create_payment_request(self.alice, self.bob.account, "1", ""),
                    lambda: services.fund_card(self.alice, card.card_id, "1"),
                    lambda: services.deposit(self.alice, "1"),
                ):
                    with self.assertRaises(services.AccountNotActive):
                        action()
                self.assertEqual(
                    services.pay_with_card(self.alice, card.card_id, "zitoun", "1").status, "declined"
                )
                self.assertRedirects(
                    self.client.get(reverse("core:search-account")), reverse("account:dashboard")
                )
        self.assertBalances("100.00", "100.00")

    def test_deposit_exists_only_in_demo_mode(self):
        url = reverse("core:deposit")
        self.client.post(url, {"amount": "25.5"})
        self.assertEqual(balance(self.alice), Decimal("125.5"))
        self.assertEqual(activity.monthly_totals(self.alice)["months"][-1]["money_in"], Decimal("25.5"))
        for amount in ("5000.001", "-1", "abc"):
            self.client.post(url, {"amount": amount})
        with override_settings(DEMO_MODE=False):
            self.client.post(url, {"amount": "10"})
        self.assertEqual(balance(self.alice), Decimal("125.5"))


class RequestAnswerTests(MoneyTestCase):
    def test_payer_can_decline_and_is_the_only_one(self):
        request = services.create_payment_request(self.alice, self.bob.account, "5", "")
        services.send_payment_request(self.alice, request.transaction_id, TEST_PIN)
        url = reverse("core:decline-payment-request", args=[request.transaction_id])
        for user, status in ((self.mallory, "request_sent"), (self.alice, "request_sent"), (self.bob, "request_declined")):
            self.client.force_login(user)
            self.client.post(url)
            request.refresh_from_db()
            self.assertEqual(request.status, status)
        with self.assertRaises(services.AlreadyProcessed):
            services.settle_payment_request(self.bob, request.transaction_id, TEST_PIN)

    def test_prepared_transfer_can_be_cancelled(self):
        transfer = services.create_transfer(self.alice, self.bob.account, "5", "")
        url = reverse("core:cancel-transfer", args=[transfer.transaction_id])
        self.client.get(url)
        self.assertTrue(Transaction.objects.exists())
        self.client.post(url)
        self.assertFalse(Transaction.objects.exists())

    def test_notifications_reach_the_other_person(self):
        transfer = services.create_transfer(self.alice, self.bob.account, "5", "")
        services.execute_transfer(self.alice, transfer.transaction_id, TEST_PIN)
        self.client.force_login(self.bob)
        response = self.client.get(reverse("core:notifications"))
        self.assertContains(response, "alice sent you 5.000\u00a0DT")
        notification = Notification.objects.get(user=self.bob)
        self.client.force_login(self.mallory)
        self.assertEqual(
            self.client.post(reverse("core:notification-open", args=[notification.pk])).status_code, 404
        )
        self.client.force_login(self.bob)
        response = self.client.post(reverse("core:notification-open", args=[notification.pk]))
        self.assertRedirects(response, reverse("core:transaction-detail", args=[transfer.transaction_id]))
        self.assertFalse(Notification.objects.filter(read=False).exists())


class StatisticsTests(MoneyTestCase):
    def setUp(self):
        super().setUp()
        transfer = services.create_transfer(self.alice, self.bob.account, "10", "=1+1")
        services.execute_transfer(self.alice, transfer.transaction_id, TEST_PIN)
        self.card = services.create_card(self.alice, CreditCard(card_type="visa", name="ALICE"))
        services.fund_card(self.alice, self.card.card_id, "40")
        services.pay_with_card(self.alice, self.card.card_id, "louage", "12.5")
        services.pay_with_card(self.alice, self.card.card_id, "louage", "500")  # declined

    def test_figures_agree_with_the_balances(self):
        current = activity.monthly_totals(self.alice)["months"][-1]
        self.assertEqual((current["money_in"], current["money_out"]), (0, Decimal("22.5")))
        history = activity.balance_history(self.alice)
        self.assertEqual(history[0][1], Decimal("100"))
        self.assertEqual(history[-1][1], Decimal("77.5"))
        self.assertEqual(activity.balance_history(self.bob)[-1][1], Decimal("110"))
        self.assertEqual(
            [(row["key"], row["amount"]) for row in activity.spending_by_category(self.alice)],
            [("transport", Decimal("12.5"))],
        )
        self.assertEqual([row["person"] for row in activity.most_paid_people(self.alice)], [self.bob])
        for months in ("3", "6", "12", "abc", ""):
            self.assertEqual(self.client.get(reverse("core:insights"), {"months": months}).status_code, 200)

    def test_search_and_dates(self):
        url = reverse("core:transactions")
        for query, count in (
            ({"q": "bob"}, 1), ({"q": "sahel"}, 2), ({"q": "alice"}, 0), ({"q": "sahel", "show": "sent"}, 0),
            ({"show": "cards"}, 3), ({"end": "2000-01-01"}, 0), ({"start": "2000-01-01"}, 4),
            ({"start": "nonsense"}, 4), ({"start": "2030-01-01", "end": "2020-01-01"}, 0), ({"page": "99"}, 4),
        ):
            with self.subTest(query=query):
                response = self.client.get(url, query)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(len(response.context["items"]), count)

    def test_statement(self):
        response = self.client.get(reverse("core:statement"))
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
        self.assertEqual(len(rows), 5)
        # A description must not run as a spreadsheet formula.
        self.assertIn("'=1+1", [row[3] for row in rows])
        self.assertEqual(sum(Decimal(row[7]) for row in rows[1:] if row[7]), Decimal("22.5"))


class SecurityTests(MoneyTestCase):
    def test_identity_documents_are_private(self):
        # Windows cannot delete a file that a response still holds open.
        with TemporaryDirectory(ignore_cleanup_errors=True) as media, override_settings(MEDIA_ROOT=media):
            (Path(media) / "identity.png").write_bytes(b"document")
            (Path(media) / "photo.png").write_bytes(b"photo")
            KYC.objects.filter(user=self.alice).update(image="photo.png")
            KYC.objects.exclude(user=self.alice).update(identity_image="other.png")
            document, photo = (reverse("media", args=[name]) for name in ("identity.png", "photo.png"))

            def status(url):
                return self.client.get(url).status_code

            self.assertEqual((status(document), status(photo)), (200, 200))
            self.assertEqual(status("/media/../manage.py"), 404)
            self.client.force_login(self.bob)
            self.assertEqual((status(document), status(photo)), (404, 200))
            self.client.logout()
            self.assertEqual((status(document), status(photo)), (302, 302))

    def test_private_pages_are_not_cached(self):
        self.assertIn("no-store", self.client.get(reverse("account:dashboard"))["Cache-Control"])
        self.client.logout()
        self.assertNotIn("Cache-Control", self.client.get(reverse("core:index")))

    def test_null_characters_are_refused(self):
        self.assertEqual(self.client.get(reverse("core:contacts"), {"q": "a\x00"}).status_code, 400)
        self.assertEqual(self.client.get("/transaction-detail/%00").status_code, 400)
        url = reverse("core:search-account")
        self.assertEqual(self.client.post(url, {"account_number": "\x00"}).status_code, 400)

    def test_error_pages(self):
        response = self.client.get("/nothing-here")
        self.assertContains(response, "This page does not exist", status_code=404)
        self.assertContains(views.server_error(None), "Something went wrong", status_code=500)

    def test_contact_form(self):
        data = {"name": "Alice", "email": "alice@example.com", "message": "Bonjour"}
        self.assertEqual(self.client.post(reverse("core:help"), {**data, "email": "x"}).status_code, 200)
        self.assertFalse(ContactMessage.objects.exists())
        self.assertRedirects(self.client.post(reverse("core:help"), data), reverse("core:help"))
        self.assertEqual(ContactMessage.objects.get().user, self.alice)

    def test_admin_pages_open(self):
        admin = CustomUser.objects.create_superuser(username="admin", email="admin@example.com", password="x")
        services.create_card(self.alice, CreditCard(card_type="visa", name="ALICE"))
        self.client.force_login(admin)
        for model in (
            "core/transaction", "core/cardoperation", "core/creditcard", "core/notification",
            "core/contactmessage", "account/account", "account/kyc", "user_auths/customuser",
        ):
            with self.subTest(model=model):
                self.assertEqual(self.client.get(f"/admin/{model}/").status_code, 200)
        for page in ("account/account/export", "user_auths/customuser/add", f"core/creditcard/{CreditCard.objects.get().pk}/change"):
            with self.subTest(page=page):
                self.assertEqual(self.client.get(f"/admin/{page}/").status_code, 200)


class IdentityFormTests(MoneyTestCase):
    def setUp(self):
        super().setUp()
        KYC.objects.filter(user=self.alice).delete()
        Account.objects.filter(user=self.alice).update(account_status="inactive")
        self.media = TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        override = override_settings(MEDIA_ROOT=self.media.name)
        override.enable()
        self.addCleanup(override.disable)

    def submit(self, **changes):
        def photo():
            buffer = io.BytesIO()
            Image.new("RGB", (8, 8)).save(buffer, "PNG")
            return SimpleUploadedFile("photo.png", buffer.getvalue(), "image/png")

        return self.client.post(reverse("account:kyc-reg"), {
            "full_name": "Alice Example", "nationality": "Tunisian", "marital_status": "single",
            "gender": "female", "identity_type": "national_id_card", "date_of_birth": "1990-05-17",
            "country": "Tunisia", "state": "Tunis", "city": "La Marsa", "mobile": "+216 20 123 456",
            "identity_image": photo(), "signature": photo(), **changes,
        })

    def test_demo_mode_activates_the_account(self):
        self.assertRedirects(self.submit(), reverse("account:dashboard"))
        account = Account.objects.get(user=self.alice)
        self.assertEqual((account.account_status, account.kyc_submitted, account.kyc_confirmed), ("active", True, True))

    @override_settings(DEMO_MODE=False)
    def test_otherwise_an_administrator_approves(self):
        self.submit()
        account = Account.objects.get(user=self.alice)
        self.assertEqual((account.account_status, account.kyc_confirmed), ("pending", False))
        admin = CustomUser.objects.create_superuser(username="admin", email="admin@example.com", password="x")
        self.client.force_login(admin)
        self.client.post("/admin/account/account/", {"action": "approve_identity", "_selected_action": [str(account.pk)]})
        account.refresh_from_db()
        self.assertEqual(account.account_status, "active")

    def test_editing_does_not_reactivate_a_stopped_account(self):
        self.submit()
        Account.objects.filter(user=self.alice).update(account_status="inactive")
        self.submit()
        self.assertEqual(Account.objects.get(user=self.alice).account_status, "inactive")

    def test_invalid_details_are_refused(self):
        for changes in (
            {"date_of_birth": f"{datetime.now().year - 10}-01-01"}, {"date_of_birth": "1800-01-01"},
            {"mobile": "abc"}, {"mobile": "123"}, {"full_name": "A1"},
            {"identity_image": SimpleUploadedFile("x.png", b"not an image", "image/png")},
        ):
            with self.subTest(changes=changes):
                self.assertEqual(self.submit(**changes).status_code, 200)
                self.assertFalse(KYC.objects.filter(user=self.alice).exists())


class ContactTests(MoneyTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.alice)

    def add(self, number, **extra):
        return self.client.post(reverse("core:new-contact"), {"account_number": number, **extra})

    def test_add_edit_and_delete(self):
        number = self.bob.account.account_number
        self.assertRedirects(self.add(f" {number[:3]} {number[3:]} ", nickname="Coloc"), reverse("core:contacts"))
        contact = SavedContact.objects.get(user=self.alice)
        self.assertEqual((contact.account, contact.title), (self.bob.account, "Coloc"))
        for name in ("core:contacts", "core:search-account", "core:request-search-users"):
            self.assertContains(self.client.get(reverse(name)), "Coloc")
        url = reverse("core:edit-contact", args=[contact.pk])
        self.assertContains(self.client.get(url), "Coloc")
        self.assertRedirects(self.client.post(url, {"nickname": "", "note": "Loyer"}), reverse("core:contacts"))
        contact.refresh_from_db()
        self.assertEqual((contact.title, contact.note), ("bob", "Loyer"))
        self.assertRedirects(
            self.client.post(reverse("core:delete-contact", args=[contact.pk])), reverse("core:contacts")
        )
        self.assertFalse(SavedContact.objects.exists())

    def test_refuses_unknown_own_and_duplicate_accounts(self):
        self.add(self.bob.account.account_number)
        for number in ("000", "", self.alice.account.account_number, self.bob.account.account_number):
            with self.subTest(number=number):
                self.assertEqual(self.add(number).status_code, 200)
        self.assertEqual(SavedContact.objects.count(), 1)

    def test_search(self):
        self.add(self.bob.account.account_number, nickname="Coloc", note="Loyer")
        url = reverse("core:contacts")
        for query in ("colo", "loyer", "bob", self.bob.account.account_number):
            self.assertEqual(len(self.client.get(url, {"q": query}).context["contacts"]), 1, query)
        self.assertEqual(len(self.client.get(url, {"q": "zzz"}).context["contacts"]), 0)

    def test_contacts_of_another_customer_are_out_of_reach(self):
        contact = SavedContact.objects.create(user=self.bob, account=self.mallory.account)
        self.assertEqual(self.client.get(reverse("core:edit-contact", args=[contact.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("core:delete-contact", args=[contact.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("core:delete-contact", args=[contact.pk])).status_code, 405)
        self.assertTrue(SavedContact.objects.filter(pk=contact.pk).exists())


class BudgetTests(MoneyTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.alice)
        self.category, self.other = list(CATEGORIES)[:2]

    def test_add_edit_and_delete(self):
        new, home = reverse("core:new-budget"), reverse("core:budgets")
        self.assertEqual(self.client.get(home).status_code, 200)
        self.assertEqual(self.client.get(new).status_code, 200)
        self.assertRedirects(self.client.post(new, {"category": self.category, "amount": "300"}), home)
        for data in (
            {"category": self.category, "amount": "5"}, {"category": self.other, "amount": "0"},
            {"category": self.other, "amount": "NaN"}, {"category": "nothing", "amount": "5"}, {},
        ):
            with self.subTest(data=data):
                self.assertEqual(self.client.post(new, data).status_code, 200)
        budget = Budget.objects.get()
        edit = reverse("core:edit-budget", args=[budget.pk])
        self.assertEqual(self.client.get(edit).status_code, 200)
        self.assertRedirects(self.client.post(edit, {"amount": "450.500"}), home)
        budget.refresh_from_db()
        self.assertEqual(budget.amount, Decimal("450.500"))
        self.assertRedirects(self.client.post(reverse("core:delete-budget", args=[budget.pk])), home)
        self.assertFalse(Budget.objects.exists())

    def test_spending_above_the_budget(self):
        Budget.objects.create(user=self.alice, category=self.category, amount=Decimal("100"))
        spent = [{"key": self.category, "amount": Decimal("130")}]
        with patch("core.budgets.activity.spending_by_category", return_value=spent):
            response = self.client.get(reverse("core:budgets"))
        self.assertContains(response, "30.000\u00a0DT over")
        self.assertNotContains(response, "-30")
        self.assertNotContains(response, "\u221230")

    def test_every_category_used(self):
        for key in CATEGORIES:
            Budget.objects.create(user=self.alice, category=key, amount=10)
        self.assertRedirects(self.client.get(reverse("core:new-budget")), reverse("core:budgets"))

    def test_budgets_of_another_customer_are_out_of_reach(self):
        budget = Budget.objects.create(user=self.bob, category=self.category, amount=10)
        self.assertEqual(self.client.post(reverse("core:edit-budget", args=[budget.pk]), {"amount": 1}).status_code, 404)
        self.assertEqual(self.client.post(reverse("core:delete-budget", args=[budget.pk])).status_code, 404)
        self.assertNotContains(self.client.get(reverse("core:budgets")), f"delete-{budget.pk}")


class SupportTests(MoneyTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.client.force_login(self.alice)

    def test_add_edit_and_delete(self):
        home = reverse("core:support")
        self.assertEqual(self.client.get(home).status_code, 200)
        self.assertEqual(self.client.get(reverse("core:new-support")).status_code, 200)
        self.assertEqual(self.client.post(reverse("core:new-support"), {"message": " "}).status_code, 200)
        self.assertRedirects(self.client.post(reverse("core:new-support"), {"message": "Bonjour"}), home)
        sent = ContactMessage.objects.get()
        self.assertEqual((sent.user, sent.email), (self.alice, self.alice.email))
        edit = reverse("core:edit-support", args=[sent.pk])
        self.assertContains(self.client.get(edit), "Bonjour")
        self.assertRedirects(self.client.post(edit, {"message": "Bonsoir"}), home)
        self.assertContains(self.client.get(home), "Bonsoir")
        self.assertRedirects(self.client.post(reverse("core:delete-support", args=[sent.pk])), home)
        self.assertFalse(ContactMessage.objects.exists())

    def test_handled_or_foreign_messages_cannot_change(self):
        for user, handled in ((self.alice, True), (self.bob, False)):
            sent = ContactMessage.objects.create(
                user=user, name="x", email="x@example.com", message="Original", handled=handled
            )
            with self.subTest(user=user.username):
                self.client.post(reverse("core:edit-support", args=[sent.pk]), {"message": "Autre"})
                self.client.post(reverse("core:delete-support", args=[sent.pk]))
                sent.refresh_from_db()
                self.assertEqual(sent.message, "Original")


class NotificationDeletionTests(MoneyTestCase):
    def test_delete_one_and_delete_read(self):
        self.client.force_login(self.alice)
        mine, read, unread = (
            Notification.objects.create(user=self.alice, kind="account_active", read=state)
            for state in (False, True, False)
        )
        foreign = Notification.objects.create(user=self.bob, kind="account_active", read=True)
        home = reverse("core:notifications")
        self.assertEqual(self.client.get(home).status_code, 200)
        self.assertRedirects(self.client.post(reverse("core:notification-delete", args=[mine.pk])), home)
        self.assertEqual(self.client.post(reverse("core:notification-delete", args=[foreign.pk])).status_code, 404)
        self.assertRedirects(self.client.post(reverse("core:notifications-delete-read")), home)
        self.assertEqual(set(Notification.objects.values_list("pk", flat=True)), {unread.pk, foreign.pk})


class AdminPageTests(MoneyTestCase):
    """Every list, search, form and filter of the administration answers."""

    def setUp(self):
        super().setUp()
        self.boss = CustomUser.objects.create_superuser(
            username="boss", email="boss@example.com", password="Strong-password-923!"
        )
        Transaction.objects.create(user=self.alice, sender=self.alice, recipient=self.bob, amount=5)
        SavedContact.objects.create(user=self.alice, account=self.bob.account)
        Budget.objects.create(user=self.alice, category=next(iter(CATEGORIES)), amount=10)
        Notification.objects.create(user=self.alice, kind="account_active")
        ContactMessage.objects.create(user=self.alice, name="x", email="x@example.com", message="Bonjour")
        self.client.force_login(self.boss)

    def test_every_page(self):
        self.assertContains(self.client.get(reverse("admin:index")), "Accounts to review")
        for model, options in admin.site._registry.items():
            name = f"admin:{model._meta.app_label}_{model._meta.model_name}"
            urls = [reverse(f"{name}_changelist"), reverse(f"{name}_changelist") + "?q=alice"]
            first = model._default_manager.first()
            if first is not None:
                urls += [reverse(f"{name}_{page}", args=[first.pk]) for page in ("change", "history", "delete")]
            request = RequestFactory().get("/")
            request.user = self.boss
            if options.has_add_permission(request):
                urls.append(reverse(f"{name}_add"))
            for page in ("export", "import"):
                if hasattr(options, f"{page}_action"):
                    urls.append(reverse(f"{name}_{page}"))
            for url in urls:
                with self.subTest(url=url):
                    self.assertEqual(self.client.get(url).status_code, 200)

    def test_links_of_the_key_figures(self):
        for figure in overview(self.boss):
            with self.subTest(figure=figure["label"]):
                self.assertEqual(self.client.get(figure["url"]).status_code, 200)

    def test_add_and_change_a_person(self):
        url = reverse("admin:user_auths_customuser_add")
        data = {"username": "lina", "email": "lina@example.com", "password1": "Strong-password-923!",
                "password2": "Strong-password-923!"}
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertTrue(Account.objects.filter(user__username="lina").exists())

    def test_staff_without_permission_sees_no_figure(self):
        clerk = CustomUser.objects.create_user(
            username="clerk", email="clerk@example.com", password="Strong-password-923!", is_staff=True
        )
        self.client.force_login(clerk)
        self.assertNotContains(self.client.get(reverse("admin:index")), "Accounts to review")
