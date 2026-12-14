from django.db import models
from django.utils import timezone
from shortuuid.django_fields import ShortUUIDField

from account.models import Account
from core.merchants import CATEGORIES
from user_auths.models import CustomUser

TRANSACTION_TYPES = (
    ("transfer", "Transfer"),
    ("receive", "Receive"),
    ("withdraw", "Withdraw"),
    ("refund", "Refund"),
    ("request", "Payment Request"),
    ("deposit", "Simulated Deposit"),
    ("none", "None"),
)

TRANSACTION_STATUS = (
    ("failed", "Failed"),
    ("completed", "Completed"),
    ("pending", "Pending"),
    ("processing", "Processing"),
    ("request_sent", "Request Sent"),
    ("request_processing", "Request Processing"),
    ("request_settled", "Request Settled"),
    ("request_declined", "Request Declined"),
)

CARD_TYPE = (
    ("master", "Mastercard"),
    ("visa", "Visa"),
    ("verve", "Verve"),
)

CARD_DESIGNS = (
    ("door", "Medina door"),
    ("tiles", "Nabeul tiles"),
    ("margoum", "Margoum rug"),
    ("sea", "Gulf of Hammamet"),
)


class Transaction(models.Model):
    transaction_id = ShortUUIDField(unique=True, length=15, max_length=20, prefix="TRN")

    user = models.ForeignKey(CustomUser, on_delete=models.SET_NULL, null=True, related_name="user")
    amount = models.DecimalField(max_digits=13, decimal_places=3, default=0.00)
    payment_description = models.CharField(max_length=1000, null=True, blank=True)

    sender = models.ForeignKey(CustomUser, on_delete=models.SET_NULL, null=True, related_name="sender")
    recipient = models.ForeignKey(CustomUser, on_delete=models.SET_NULL, null=True, related_name="recipient")

    sender_account = models.ForeignKey(Account, on_delete=models.SET_NULL, null=True, related_name="sender_account")
    recipient_account = models.ForeignKey(Account, on_delete=models.SET_NULL, null=True, related_name="recipient_account")

    status = models.CharField(choices=TRANSACTION_STATUS, max_length=100, default="pending")
    transaction_type = models.CharField(choices=TRANSACTION_TYPES, max_length=100, default="none")

    date = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now_add=False, null=True, blank=True)

    def __str__(self):
        return self.transaction_id


class CreditCard(models.Model):
    """A simulated card. Its number, expiry date and CVC come from core/demo_cards.py."""

    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE)
    card_id = ShortUUIDField(unique=True, length=5, max_length=20, prefix="CARD", alphabet="1234567890")

    name = models.CharField(max_length=100)
    nickname = models.CharField(max_length=40, blank=True, default="")
    card_number = models.CharField(max_length=19)
    month = models.IntegerField()
    year = models.IntegerField()
    cvc = models.CharField(max_length=4)

    amount = models.DecimalField(max_digits=13, decimal_places=3, default=0.00)
    # Highest total of payments in a calendar month. Empty: no limit.
    monthly_limit = models.DecimalField(max_digits=13, decimal_places=3, null=True, blank=True)

    card_type = models.CharField(choices=CARD_TYPE, max_length=20, default="master")
    design = models.CharField(choices=CARD_DESIGNS, max_length=20, default="door")
    # False while the card is blocked by its owner.
    card_status = models.BooleanField(default=True)

    date = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.title} {self.last4}"

    @property
    def last4(self):
        return str(self.card_number)[-4:]

    @property
    def title(self):
        return self.nickname or self.get_card_type_display()

    @property
    def is_expired(self):
        today = timezone.localdate()
        return (2000 + self.year, self.month) < (today.year, today.month)


class CardOperation(models.Model):
    """A simulated payment with a card, or money moved between card and account."""

    KINDS = (
        ("payment", "Card payment"),
        ("refund", "Refund"),
        ("top_up", "Added to the card"),
        ("withdrawal", "Moved back to the account"),
    )
    STATUSES = (("approved", "Approved"), ("declined", "Declined"))

    reference = ShortUUIDField(unique=True, length=15, max_length=20, prefix="CRD")
    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="card_operations")
    # The history stays when the card is removed.
    card = models.ForeignKey(CreditCard, on_delete=models.SET_NULL, null=True, related_name="operations")
    card_label = models.CharField(max_length=60)

    kind = models.CharField(choices=KINDS, max_length=20)
    merchant = models.CharField(max_length=100, blank=True, default="")
    category = models.CharField(choices=list(CATEGORIES.items()), max_length=20, blank=True, default="")
    amount = models.DecimalField(max_digits=13, decimal_places=3)
    status = models.CharField(choices=STATUSES, max_length=20, default="approved")
    decline_reason = models.CharField(max_length=200, blank=True, default="")
    refund_of = models.OneToOneField("self", on_delete=models.CASCADE, null=True, blank=True, related_name="refunded_by")
    date = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-date", "-id"]
        indexes = [models.Index(fields=["user", "-date"])]

    def __str__(self):
        return self.reference


class Notification(models.Model):
    KINDS = (
        ("money_received", "Money received"),
        ("request_received", "Payment request received"),
        ("request_paid", "Payment request paid"),
        ("request_declined", "Payment request declined"),
        ("account_active", "Account active"),
        ("pin_changed", "New transfer PIN"),
        ("password_changed", "Password changed"),
    )

    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(choices=KINDS, max_length=30)
    # A cancelled payment request takes its notification with it.
    transaction = models.ForeignKey(Transaction, on_delete=models.CASCADE, null=True, blank=True)
    read = models.BooleanField(default=False)
    date = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-date", "-id"]
        indexes = [models.Index(fields=["user", "read"])]

    def __str__(self):
        return self.get_kind_display()


class ContactMessage(models.Model):
    """Sent with the form of the help page, read in the administration."""

    user = models.ForeignKey(CustomUser, on_delete=models.SET_NULL, null=True, blank=True)
    name = models.CharField(max_length=100)
    email = models.EmailField()
    message = models.TextField(max_length=3000)
    handled = models.BooleanField(default=False)
    date = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["handled", "-date"]

    def __str__(self):
        return f"{self.name}: {self.message[:50]}"


class SavedContact(models.Model):
    """Somebody the customer pays often, under the name they chose."""

    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="saved_contacts")
    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="saved_by")
    nickname = models.CharField(max_length=60, blank=True, default="")
    note = models.CharField(max_length=200, blank=True, default="")
    date = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        constraints = [models.UniqueConstraint(fields=["user", "account"], name="one_contact_per_account")]

    def __str__(self):
        return self.title

    @property
    def title(self):
        if self.nickname:
            return self.nickname
        kyc = getattr(self.account.user, "kyc", None)
        return kyc.full_name if kyc else self.account.user.username


class Budget(models.Model):
    """What the customer plans to spend by card each month in one category."""

    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="budgets")
    category = models.CharField(choices=list(CATEGORIES.items()), max_length=20)
    amount = models.DecimalField(max_digits=13, decimal_places=3)
    date = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["category"]
        constraints = [models.UniqueConstraint(fields=["user", "category"], name="one_budget_per_category")]

    def __str__(self):
        return self.get_category_display()
