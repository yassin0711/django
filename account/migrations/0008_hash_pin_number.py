from django.contrib.auth.hashers import make_password
from django.db import migrations, models
from django.utils.crypto import salted_hmac


def hash_existing_pins(apps, schema_editor):
    Account = apps.get_model("account", "Account")
    accounts = Account.objects.using(schema_editor.connection.alias)
    for account in accounts.only("pk", "pin_number").iterator():
        peppered = salted_hmac(
            "account.transfer_pin", account.pin_number, algorithm="sha256"
        ).hexdigest()
        accounts.filter(pk=account.pk).update(pin_hash=make_password(peppered))


class Migration(migrations.Migration):
    """Existing PINs keep working. Irreversible: a hash cannot be turned back."""

    dependencies = [
        ("account", "0007_alter_kyc_identity_type"),
    ]

    operations = [
        migrations.AddField(
            model_name="account",
            name="pin_hash",
            field=models.CharField(blank=True, default="", editable=False, max_length=128),
        ),
        migrations.AddField(
            model_name="account",
            name="failed_pin_attempts",
            field=models.PositiveSmallIntegerField(default=0, editable=False),
        ),
        migrations.AddField(
            model_name="account",
            name="pin_sent_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.RunPython(hash_existing_pins),
        migrations.RemoveField(model_name="account", name="pin_number"),
    ]
