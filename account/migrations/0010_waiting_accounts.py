"""The status of an account now matters: only an active one can pay.

Until now nothing ever updated `kyc_submitted` or the status when a customer
sent the identity form. Those accounts become "pending": an administrator can
approve them, or in demo mode the customer activates the account by saving the
form again.
"""
from django.db import migrations


def mark_waiting(apps, schema_editor):
    Account = apps.get_model("account", "Account")
    KYC = apps.get_model("account", "KYC")
    submitted = Account.objects.filter(user__in=KYC.objects.values("user"))
    submitted.update(kyc_submitted=True)
    submitted.filter(account_status="inactive", kyc_confirmed=False).update(
        account_status="pending"
    )


class Migration(migrations.Migration):

    dependencies = [("account", "0009_millimes")]

    operations = [migrations.RunPython(mark_waiting, migrations.RunPython.noop)]
