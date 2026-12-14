"""From a submitted identity form to an active account."""
from django.conf import settings
from django.db import transaction

from account.models import Account
from core.models import Notification


@transaction.atomic
def identity_submitted(account, first_time):
    """Accept the identity at once in demo mode, leave it to an administrator otherwise.

    An account that an administrator made inactive stays inactive.
    """
    account = Account.objects.select_for_update().get(pk=account.pk)
    if not first_time and account.account_status != "pending":
        return account
    account.kyc_submitted = True
    account.account_status = "pending"
    account.save(update_fields=["kyc_submitted", "account_status"])
    if settings.DEMO_MODE:
        activate(account)
    return account


def activate(account):
    account.kyc_confirmed = True
    account.account_status = "active"
    account.save(update_fields=["kyc_confirmed", "account_status"])
    Notification.objects.create(user=account.user, kind="account_active")
