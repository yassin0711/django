from datetime import timedelta

from django import template
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

from core.admin_display import overview

register = template.Library()

NBSP = " "


@register.filter
def money(value):
    """Tunisian dinar, always with its 1,000 millimes: 1,234.500 DT."""
    if value in (None, ""):
        return ""
    return f"{value:,.3f}{NBSP}DT".replace("-", "−")


@register.filter
def millimes(value):
    """Same as `money`, for table columns whose header already gives the unit."""
    return f"{value:,.3f}"


@register.filter
def unlocalized(value):
    """Plain number for an HTML attribute that a script reads."""
    return str(value)


@register.filter
def last4(card_number):
    return str(card_number)[-4:]


@register.filter
def spaced(number):
    """Group an account number to make it easier to read: 217 2730 766 227."""
    text = str(number)
    return NBSP.join([text[:3], text[3:7], text[7:10], text[10:]]).strip(NBSP)


@register.filter
def display_name(user):
    if user is None:
        return "Closed account"
    kyc = getattr(user, "kyc", None)
    return (kyc.full_name if kyc else "") or user.username


@register.inclusion_tag("partials/avatar.html")
def avatar(user, size="md"):
    kyc = getattr(user, "kyc", None)
    name = display_name(user)
    has_photo = kyc and kyc.image and kyc.image.name != "default.jpg"
    return {
        "image": kyc.image if has_photo else None,
        "initials": "".join(word[0] for word in name.split()[:2]).upper(),
        "size": size,
    }


# status: (label for the sender, label for the recipient, tone)
STATUSES = {
    "processing": ("To confirm", "Not confirmed", "warn"),
    "completed": ("Completed", "Completed", "good"),
    "pending": ("Pending", "Pending", "warn"),
    "failed": ("Failed", "Failed", "bad"),
    "request_processing": ("To confirm", "Not confirmed", "warn"),
    "request_sent": ("Waiting", "To pay", "warn"),
    "request_settled": ("Paid", "Paid", "good"),
    "request_declined": ("Declined", "Declined", "bad"),
}


@register.simple_tag
def describe(transaction, user):
    """A transaction as seen by `user`, one of its two parties."""
    if transaction.transaction_type == "deposit":
        return {
            "other": user,
            "title": "Simulated deposit",
            "outgoing": False,
            "moved": transaction.status == "completed",
            "label": "Simulated deposit",
            "status": transaction.get_status_display(),
            "tone": STATUSES.get(transaction.status, ("", "", "warn"))[2],
            "is_deposit": True,
        }

    is_sender = transaction.sender_id == user.pk
    is_request = transaction.transaction_type == "request"
    mine, theirs, tone = STATUSES.get(
        transaction.status, (transaction.get_status_display(),) * 2 + ("warn",)
    )
    if is_request:
        label = "Payment request sent" if is_sender else "Payment request received"
    else:
        label = "Transfer sent" if is_sender else "Transfer received"

    action = None
    if transaction.sender_account and transaction.recipient_account:
        payer_or_payee, step = {
            ("processing", True): (transaction.recipient_account, "transfer-confirmation"),
            ("request_processing", True): (
                transaction.recipient_account, "amount-request-confirmation",
            ),
            ("request_sent", False): (transaction.sender_account, "settlement-confirmation"),
        }.get((transaction.status, is_sender), (None, None))
        if step:
            action = {
                "url": reverse(
                    f"core:{step}",
                    args=[payer_or_payee.account_number, transaction.transaction_id],
                ),
                "label": "Pay" if transaction.status == "request_sent" else "Confirm",
            }

    refusal = {
        ("processing", True): ("cancel-transfer", "Cancel transfer"),
        ("request_processing", True): ("cancel-payment-request", "Cancel request"),
        ("request_sent", True): ("cancel-payment-request", "Cancel request"),
        ("request_sent", False): ("decline-payment-request", "Decline"),
    }.get((transaction.status, is_sender))
    other = transaction.recipient if is_sender else transaction.sender
    return {
        "other": other,
        "title": display_name(other),
        "outgoing": is_sender != is_request,
        "moved": transaction.status in ("completed", "request_settled"),
        "label": label,
        "status": mine if is_sender else theirs,
        "tone": tone,
        "action": action,
        "refusal": refusal
        and {
            "url": reverse(f"core:{refusal[0]}", args=[transaction.transaction_id]),
            "label": refusal[1],
        },
    }


# category: icon
CATEGORY_ICONS = {
    "groceries": "basket",
    "restaurants": "cup-hot",
    "transport": "bus-front",
    "health": "capsule",
    "shopping": "bag",
    "leisure": "film",
    "bills": "lightning",
}


@register.filter
def category_icon(category):
    return f"icons/{CATEGORY_ICONS.get(category, 'credit-card-2-front')}.svg"


@register.simple_tag
def describe_operation(operation):
    """Same as `describe`, for an operation with a card."""
    internal = operation.kind in ("top_up", "withdrawal")
    approved = operation.status == "approved"
    return {
        "title": operation.merchant or operation.get_kind_display(),
        "label": operation.get_kind_display(),
        "icon": category_icon(operation.category)
        if operation.merchant
        else "icons/arrow-left-right.svg",
        # Money that stays with the customer, only in another place.
        "internal": internal,
        "outgoing": operation.kind == "payment",
        "moved": approved,
        "status": "Moved" if internal else operation.get_status_display(),
        "tone": "plain" if internal else ("good" if approved else "bad"),
    }


NOTIFICATION_TEXTS = {
    "money_received": ("icons/arrow-down-left.svg", "{sender} sent you {amount}"),
    "request_received": ("icons/hourglass-split.svg", "{sender} asks you for {amount}"),
    "request_paid": ("icons/check-circle.svg", "{recipient} paid your request of {amount}"),
    "request_declined": ("icons/x-lg.svg", "{recipient} declined your request of {amount}"),
    "account_active": ("icons/person-circle.svg", "Your identity is confirmed and your account is active"),
    "pin_changed": ("icons/shield-lock.svg", "A new transfer PIN was sent to your email"),
    "password_changed": ("icons/shield-lock.svg", "Your password was changed"),
}


@register.simple_tag
def describe_notification(notification):
    icon, text = NOTIFICATION_TEXTS[notification.kind]
    transaction = notification.transaction
    if transaction:
        text = text.format(
            sender=display_name(transaction.sender),
            recipient=display_name(transaction.recipient),
            amount=money(transaction.amount),
        )
    return {"icon": icon, "text": text}


@register.filter
def day_name(day):
    """Today, Yesterday, or the date."""
    today = timezone.localdate()
    if day == today:
        return "Today"
    if day == today - timedelta(days=1):
        return "Yesterday"
    return date_format(day, "l j F" if day.year == today.year else "j F Y")


@register.filter
def grouped(card_number):
    """4000 0012 3456 7890"""
    text = str(card_number)
    return " ".join(text[start:start + 4] for start in range(0, len(text), 4))


@register.filter
def first_name(user):
    return display_name(user).split()[0]


@register.simple_tag
def admin_overview(user):
    return overview(user)
