from django.contrib import admin
from .models import Account, KYC
from .onboarding import activate
from user_auths.models import CustomUser
from import_export.admin import ImportExportModelAdmin
from import_export.resources import ModelResource

class AccountResource(ModelResource):
    class Meta:
        model = Account
        exclude = ["pin_hash", "failed_pin_attempts", "pin_sent_at"]

class AccountAdminModel(ImportExportModelAdmin):
    resource_classes = [AccountResource]
    readonly_fields = ["failed_pin_attempts", "pin_sent_at"]
    list_editable = ["account_status", "account_balance"]
    list_display = ["user", "account_number", "account_status", "account_balance"]
    list_filter = ["account_status", "kyc_submitted", "kyc_confirmed"]
    search_fields = ["user__email", "user__username", "account_number"]
    actions = ["approve_identity"]

    @admin.action(description="Approve the identity and activate the account")
    def approve_identity(self, request, queryset):
        waiting = queryset.filter(account_status="pending", kyc__isnull=False)
        count = 0
        for account in waiting.select_related("user"):
            activate(account)
            count += 1
        self.message_user(request, f"{count} account(s) activated.")

class KYCAdmin(ImportExportModelAdmin):
    search_fields = ["full_name"]
    list_display = ["user", "full_name"]

admin.site.register(Account, AccountAdminModel)
admin.site.register(KYC, KYCAdmin)
