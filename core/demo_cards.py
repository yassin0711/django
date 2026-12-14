"""Fictional card details.

Every real card number passes the Luhn checksum. The numbers made here fail it
on purpose, so none of them can belong to a real card.
"""
import random

from django.utils import timezone

VALID_YEARS = 4
PREFIXES = {"visa": "400000", "master": "555555", "verve": "506100"}

_system_random = random.SystemRandom()


def passes_luhn(number):
    total = 0
    for index, digit in enumerate(reversed(number)):
        value = int(digit) * (2 if index % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def new_number(card_type, rng=_system_random):
    body = PREFIXES[card_type] + f"{rng.randrange(10 ** 9):09d}"
    return rng.choice([n for n in (body + str(d) for d in range(10)) if not passes_luhn(n)])


def new_cvc(rng=_system_random):
    return f"{rng.randrange(1000):03d}"


def new_expiry():
    """(month, two-digit year)"""
    today = timezone.localdate()
    return today.month, (today.year + VALID_YEARS) % 100
