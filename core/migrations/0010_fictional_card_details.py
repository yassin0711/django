"""Replace the number and the CVC of every card with fictional ones.

They used to be typed by customers, who may have entered a real card. The new
numbers fail the Luhn checksum, so they cannot belong to anybody. The holder,
the expiry date and the balance do not change. This cannot be undone.
"""
import secrets

from django.db import migrations

PREFIXES = {"visa": "400000", "master": "555555", "verve": "506100"}


def passes_luhn(number):
    total = 0
    for index, digit in enumerate(reversed(number)):
        value = int(digit) * (2 if index % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def replace_details(apps, schema_editor):
    CreditCard = apps.get_model("core", "CreditCard")
    for card in CreditCard.objects.all():
        body = PREFIXES.get(card.card_type, "400000") + f"{secrets.randbelow(10 ** 9):09d}"
        number = body + "0"
        card.card_number = body + "1" if passes_luhn(number) else number
        card.cvc = f"{secrets.randbelow(1000):03d}"
        card.save(update_fields=["card_number", "cvc"])


class Migration(migrations.Migration):

    dependencies = [("core", "0009_simulated_cards")]

    operations = [migrations.RunPython(replace_details, migrations.RunPython.noop)]
