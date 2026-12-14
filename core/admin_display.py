"""How amounts, statuses and key figures look in the administration."""
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html


def dinars(amount):
    return format_html('<span class="kp-num">{} DT</span>', f"{amount:,.3f}")


def pill(text, tone):
    """`tone` is good, warn or bad."""
    return format_html('<span class="kp-pill kp-pill--{}">{}</span>', tone, text)


def overview(user):
    """The figures at the top of the home page, only those `user` may see."""
    # Imported here: the admin modules load before every model is ready.
    from account.models import Account
    from core.models import CardOperation, ContactMessage, CreditCard, Transaction

    month_ago = timezone.now() - timedelta(days=30)
    figures = [
        (Account, "Active accounts", "fa-wallet", {"account_status": "active"}, "account_status__exact=active"),
        (Account, "Accounts to review", "fa-user-clock", {"account_status": "pending"}, "account_status__exact=pending"),
        (ContactMessage, "Messages to answer", "fa-envelope", {"handled": False}, "handled__exact=0"),
        (Transaction, "Transactions in 30 days", "fa-exchange-alt", {"date__gte": month_ago}, ""),
        (CardOperation, "Card operations in 30 days", "fa-receipt", {"date__gte": month_ago}, ""),
        (CreditCard, "Blocked cards", "fa-lock", {"card_status": False}, "card_status__exact=0"),
    ]
    return [
        {
            "label": label,
            "icon": icon,
            "value": model.objects.filter(**condition).count(),
            "url": reverse(f"admin:{model._meta.app_label}_{model._meta.model_name}_changelist")
            + (f"?{query}" if query else ""),
        }
        for model, label, icon, condition, query in figures
        if user.has_perm(f"{model._meta.app_label}.view_{model._meta.model_name}")
        or user.has_perm(f"{model._meta.app_label}.change_{model._meta.model_name}")
    ]
