"""Transfer PIN: creation, verification and blocking.

The PIN is never stored, only a hash of it. It is known when it is created,
which is why a forgotten PIN is replaced, not sent again.
"""
import secrets
import unicodedata
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone
from django.utils.crypto import salted_hmac

from account.models import Account
from core.models import Notification


PIN_LENGTH = 4
MAX_PIN_ATTEMPTS = 5
# Limits how many PINs can be tried by blocking and renewing in a loop.
NEW_PIN_COOLDOWN = timedelta(hours=1)


class PinError(Exception):
    """The PIN was refused. The message can be shown to the user."""


class IncorrectPin(PinError):
    pass


class PinUnavailable(PinError):
    """The account has no usable PIN: the user has to request a new one."""


class NewPinTooSoon(PinError):
    pass


def normalize_pin(value):
    try:
        normalized = "".join(
            str(unicodedata.decimal(character)) for character in (value or "").strip()
        )
    except ValueError:
        return ""
    return normalized if len(normalized) == PIN_LENGTH else ""


def hash_pin(pin):
    return make_password(_peppered(pin))


def verify_pin(user, value):
    """Raise PinError unless `value` is the PIN of `user`.

    Must not be called inside a database transaction: rolling it back would
    also forget the failed attempt.
    """
    pin = normalize_pin(value)
    if not pin:
        raise IncorrectPin(f"The PIN must contain {PIN_LENGTH} digits.")

    accounts = Account.objects.filter(user=user)
    with transaction.atomic(durable=True):
        # The attempt is counted before the PIN is checked, in a single query,
        # so that simultaneous requests cannot get extra attempts.
        counted = (
            accounts.exclude(pin_hash="")
            .filter(failed_pin_attempts__lt=MAX_PIN_ATTEMPTS)
            .update(failed_pin_attempts=F("failed_pin_attempts") + 1)
        )
        account = accounts.get()

    if not account.pin_hash:
        raise PinUnavailable(
            "You do not have a PIN yet. Request one from your account page."
        )
    if not counted:
        raise PinUnavailable(_BLOCKED_MESSAGE)
    if not check_password(_peppered(pin), account.pin_hash):
        remaining = MAX_PIN_ATTEMPTS - account.failed_pin_attempts
        if remaining <= 0:
            raise PinUnavailable(_BLOCKED_MESSAGE)
        raise IncorrectPin(f"Incorrect PIN. Attempts remaining: {remaining}.")
    accounts.update(failed_pin_attempts=0)


def send_new_pin(user, enforce_cooldown=True):
    """Email a new PIN, then replace the current one and unblock the account.

    If the email cannot be sent, the error is raised and nothing changes.
    """
    now = timezone.now()
    accounts = Account.objects.filter(user=user)
    with transaction.atomic():
        due = accounts
        if enforce_cooldown:
            due = accounts.filter(
                Q(pin_sent_at=None) | Q(pin_sent_at__lte=now - NEW_PIN_COOLDOWN)
            )
        # The update locks the row: a simultaneous request waits, then is refused.
        pin = f"{secrets.randbelow(10 ** PIN_LENGTH):0{PIN_LENGTH}d}"
        if not due.update(
            pin_hash=hash_pin(pin), failed_pin_attempts=0, pin_sent_at=now
        ):
            raise NewPinTooSoon(
                "A PIN was already sent to you recently. You can request a new "
                "one an hour after the last one."
            )
        Notification.objects.create(user=user, kind="pin_changed")
        send_mail(
            subject="Your Kalesny Pay transfer PIN",
            message=(
                f"Hello {user.username},\n\n"
                f"Your Kalesny Pay transfer PIN is: {pin}\n\n"
                "It replaces any previous PIN. Keep it secret. Kalesny Pay support "
                "will never ask you to share it."
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[user.email],
            fail_silently=False,
        )


_BLOCKED_MESSAGE = (
    "Your PIN is blocked after too many incorrect attempts. Request a new one "
    "from your account page."
)


def _peppered(pin):
    # There are only 10,000 PINs: without a secret kept outside the database,
    # a stolen hash would be easy to reverse by trying them all.
    # Changing SECRET_KEY therefore invalidates every PIN.
    # Keep in sync with migration 0008, which hashes the existing PINs.
    return salted_hmac("account.transfer_pin", pin, algorithm="sha256").hexdigest()
