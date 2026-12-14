from django.contrib import admin
from django.utils.text import Truncator

from core.admin_display import dinars, pill
from core.models import (
    Budget, CardOperation, ContactMessage, CreditCard, Notification, SavedContact, Transaction,
)

STATUS_TONES = {
    "completed": "good", "request_settled": "good", "approved": "good",
    "failed": "bad", "declined": "bad", "request_declined": "bad",
}


class MoneyColumns:
    """Amounts in dinars and coloured statuses, for the lists."""

    @admin.display(description="Amount", ordering="amount")
    def money(self, obj):
        return dinars(obj.amount)

    @admin.display(description="Status", ordering="status")
    def state(self, obj):
        return pill(obj.get_status_display(), STATUS_TONES.get(obj.status, "warn"))


class ReadOnlyAdmin(admin.ModelAdmin):
    """Money movements are a history: changing one here would not change any balance."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Transaction)
class TransactionAdmin(MoneyColumns, ReadOnlyAdmin):
    list_display = ["transaction_id", "transaction_type", "sender", "recipient", "money", "state", "date"]
    list_filter = ["transaction_type", "status"]
    list_select_related = ["sender", "recipient"]
    search_fields = ["transaction_id", "sender__email", "recipient__email", "payment_description"]
    date_hierarchy = "date"


@admin.register(CardOperation)
class CardOperationAdmin(MoneyColumns, ReadOnlyAdmin):
    list_display = ["reference", "user", "card_label", "kind", "merchant", "money", "state", "date"]
    list_filter = ["kind", "status", "category"]
    list_select_related = ["user"]
    search_fields = ["reference", "user__email", "merchant"]


@admin.register(CreditCard)
class CreditCardAdmin(MoneyColumns, admin.ModelAdmin):
    list_display = ["card_id", "user", "card_type", "last4", "money", "state"]
    list_filter = ["card_type", "card_status"]
    list_select_related = ["user"]
    exclude = ["card_number", "cvc"]
    readonly_fields = ["card_id", "last4", "user", "amount"]
    search_fields = ["card_id", "user__email", "nickname"]

    @admin.display(description="Status", ordering="card_status")
    def state(self, obj):
        return pill("Active", "good") if obj.card_status else pill("Blocked", "bad")

    def has_add_permission(self, request):
        return False


@admin.register(Notification)
class NotificationAdmin(ReadOnlyAdmin):
    list_display = ["user", "kind", "read", "date"]
    list_filter = ["kind", "read"]
    list_select_related = ["user"]


@admin.register(ContactMessage)
class ContactMessageAdmin(admin.ModelAdmin):
    list_display = ["name", "email", "excerpt", "date", "handled"]
    search_fields = ["name", "email", "message"]
    list_editable = ["handled"]
    list_filter = ["handled"]
    readonly_fields = ["user", "name", "email", "message", "date"]

    @admin.display(description="Message")
    def excerpt(self, obj):
        return Truncator(obj.message).chars(70)

    def has_add_permission(self, request):
        return False


@admin.register(SavedContact)
class SavedContactAdmin(ReadOnlyAdmin):
    list_display = ["user", "account", "nickname", "date"]
    list_select_related = ["user", "account__user"]
    search_fields = ["user__email", "nickname", "account__account_number"]


@admin.register(Budget)
class BudgetAdmin(MoneyColumns, ReadOnlyAdmin):
    list_display = ["user", "category", "money", "date"]
    list_filter = ["category"]
    list_select_related = ["user"]
    search_fields = ["user__email"]
