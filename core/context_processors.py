from django.conf import settings
from django.utils.functional import cached_property

from account.models import KYC, Account
from core.models import Notification, Transaction


class Customer:
    """What the page layout shows about the signed-in user.

    Views may use `account` and `kyc` for somebody else, so the layout relies on
    `customer` only. Nothing is queried until a template reads it.
    """

    def __init__(self, user):
        self.user = user

    @cached_property
    def account(self):
        return Account.objects.filter(user=self.user).first()

    @cached_property
    def kyc(self):
        return KYC.objects.filter(user=self.user).first()

    @cached_property
    def requests_to_pay(self):
        return Transaction.objects.filter(
            recipient=self.user, transaction_type="request", status="request_sent"
        ).count()

    @cached_property
    def unread_notifications(self):
        return Notification.objects.filter(user=self.user, read=False).count()


def customer(request):
    context = {"demo_mode": settings.DEMO_MODE}
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        context["customer"] = Customer(user)
    return context
