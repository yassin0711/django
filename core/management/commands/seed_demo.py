"""Fill the database with clear, fictional Tunisian data.

    python manage.py seed_demo --password "a password of your choice"

Running it again replaces the demo customers, and only them.
"""
import io
import random
from datetime import datetime, timedelta
from decimal import Decimal

from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from PIL import Image, ImageDraw, ImageFont

from account.models import KYC, Account
from account.pins import PIN_LENGTH, hash_pin
from core import demo_cards
from core.merchants import MERCHANTS
from core.models import Budget, CardOperation, CreditCard, Notification, SavedContact, Transaction
from user_auths.models import CustomUser

# key: name, gender, marital status, birth date, city, governorate, mobile, PIN,
# opening balance, avatar colour
CUSTOMERS = {
    "amira": ("Amira Ben Salah", "female", "married", (1991, 4, 12), "La Marsa", "Tunis", "+216 20 100 201", "1956", "2850.000", "#1257B0"),
    "youssef": ("Youssef Trabelsi", "male", "single", (1996, 9, 3), "Sfax", "Sfax", "+216 22 100 202", "2011", "1640.500", "#146B48"),
    "nour": ("Nour Gharbi", "female", "single", (1999, 1, 27), "Sousse", "Sousse", "+216 25 100 203", "3003", "980.000", "#8A3B6B"),
    "mehdi": ("Mehdi Jaziri", "male", "married", (1984, 11, 18), "Bizerte", "Bizerte", "+216 50 100 204", "4004", "6400.000", "#7D5200"),
    "salma": ("Salma Chaabane", "female", "married", (1988, 6, 8), "Hammamet", "Nabeul", "+216 55 100 205", "5005", "3120.750", "#5B4BA3"),
    "karim": ("Karim Mansouri", "male", "single", (1993, 2, 21), "Houmt Souk", "Médenine", "+216 98 100 206", "6006", "760.000", "#AE2F2B"),
}

# Amira's contacts and monthly budgets.
CONTACTS = [
    ("youssef", "Youssef (coloc)", "Factures STEG, SONEDE et Internet"),
    ("salma", "Propriétaire", "Loyer, le 5 du mois"),
    ("mehdi", "", "Cours particuliers de maths"),
]
BUDGETS = {"groceries": "250.000", "restaurants": "80.000", "transport": "60.000"}

# days ago, payer, payee, amount, description. Each one is a completed transfer.
TRANSFERS = [
    (158, "mehdi", "amira", "850.000", "Cours particuliers de maths"),
    (151, "amira", "salma", "620.000", "Loyer, appartement La Marsa"),
    (139, "amira", "youssef", "45.500", "Louage Tunis–Sfax"),
    (126, "karim", "amira", "120.000", "Remboursement billets de ferry"),
    (121, "amira", "salma", "620.000", "Loyer, appartement La Marsa"),
    (113, "nour", "youssef", "62.300", "Dîner à Sidi Bou Saïd"),
    (104, "mehdi", "amira", "900.000", "Cours particuliers de maths"),
    (97, "amira", "nour", "150.000", "Cadeau de mariage"),
    (91, "amira", "salma", "620.000", "Loyer, appartement La Marsa"),
    (82, "youssef", "karim", "210.000", "Poterie de Guellala"),
    (74, "mehdi", "amira", "780.000", "Cours particuliers de maths"),
    (66, "amira", "karim", "96.000", "Huile d'olive, 4 litres"),
    (61, "amira", "salma", "620.000", "Loyer, appartement La Marsa"),
    (52, "salma", "nour", "340.000", "Photos de l'appartement"),
    (45, "mehdi", "amira", "850.000", "Cours particuliers de maths"),
    (38, "amira", "youssef", "38.750", "Facture STEG, ma part"),
    (31, "amira", "salma", "620.000", "Loyer, appartement La Marsa"),
    (24, "nour", "amira", "74.200", "Courses au marché central"),
    (16, "mehdi", "amira", "900.000", "Cours particuliers de maths"),
    (9, "karim", "amira", "55.000", "Dattes Deglet Nour, 5 kg"),
    (3, "amira", "youssef", "27.900", "Facture Internet, ma part"),
    (1, "amira", "salma", "620.000", "Loyer, appartement La Marsa"),
]

# days ago, who asks, who pays, amount, description, status
REQUESTS = [
    (57, "nour", "amira", "48.000", "Billets de train Sousse–Tunis", "request_settled"),
    (20, "amira", "mehdi", "130.000", "Livres scolaires", "request_settled"),
    (2, "youssef", "amira", "32.500", "Facture SONEDE, ta part", "request_sent"),
    (0, "nour", "amira", "18.000", "Café et bambalouni", "request_sent"),
    (4, "amira", "karim", "65.000", "Location de vélos à Djerba", "request_sent"),
    (12, "amira", "nour", "40.000", "Cadeau pour Salma, ta part", "request_declined"),
]

# card: owner, type, design, name of the card, monthly limit, blocked
CARDS = {
    "courses": ("amira", "visa", "tiles", "Courses", "400.000", False),
    "vacances": ("amira", "master", "sea", "Vacances", None, False),
    "abonnements": ("amira", "visa", "margoum", "Abonnements", "60.000", True),
    "quotidien": ("youssef", "visa", "door", "Quotidien", None, False),
    "sorties": ("nour", "master", "margoum", "Sorties", "200.000", False),
}

# days ago, card, kind, shop (see core/merchants.py), amount, reason of a refusal
CARD_OPERATIONS = [
    (95, "courses", "top_up", "", "300.000", ""),
    (93, "courses", "payment", "zitoun", "64.350", ""),
    (80, "courses", "payment", "marche", "38.200", ""),
    (72, "vacances", "top_up", "", "400.000", ""),
    (70, "vacances", "payment", "louage", "29.000", ""),
    (69, "vacances", "payment", "brik", "41.500", ""),
    (68, "vacances", "payment", "fouta", "89.000", ""),
    (64, "vacances", "refund", "fouta", "89.000", ""),
    (58, "courses", "payment", "zitoun", "52.780", ""),
    (44, "courses", "payment", "pharmacie", "23.900", ""),
    (40, "abonnements", "top_up", "", "120.000", ""),
    (39, "abonnements", "payment", "internet", "45.000", ""),
    (30, "courses", "top_up", "", "200.000", ""),
    (27, "courses", "payment", "marche", "47.650", ""),
    (19, "vacances", "payment", "cine", "16.000", ""),
    (10, "vacances", "payment", "librairie", "34.500", ""),
    (8, "courses", "payment", "zitoun", "58.120", ""),
    (5, "courses", "payment", "pharmacie", "900.000", "Not enough money on the card"),
    (2, "vacances", "payment", "jasmins", "9.800", ""),
    (36, "quotidien", "top_up", "", "150.000", ""),
    (21, "quotidien", "payment", "louage", "14.500", ""),
    (6, "quotidien", "payment", "jasmins", "7.200", ""),
    (25, "sorties", "top_up", "", "120.000", ""),
    (13, "sorties", "payment", "cine", "16.000", ""),
]


def email_of(key):
    return f"{key}@example.com"


def font(size):
    return ImageFont.load_default(size=size)


def png(image):
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return ContentFile(buffer.getvalue())


def avatar(name, colour):
    image = Image.new("RGB", (240, 240), colour)
    initials = "".join(word[0] for word in name.split()[:2])
    ImageDraw.Draw(image).text((120, 120), initials, "white", font(96), anchor="mm")
    return png(image)


def identity_card(name):
    image = Image.new("RGB", (640, 400), "#E4EEF9")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((36, 110, 206, 320), 12, "#B9CCE3")
    draw.text((36, 36), "SPECIMEN", "#AE2F2B", font(44))
    draw.text((240, 130), name, "#10243A", font(36))
    draw.text((240, 190), "Demo data, not a real document", "#52657A", font(22))
    return png(image)


def signature(name):
    image = Image.new("RGB", (640, 240), "white")
    draw = ImageDraw.Draw(image)
    draw.text((320, 110), name, "#10243A", font(52), anchor="mm")
    draw.line((110, 165, 530, 150), "#10243A", 4)
    return png(image)


class Command(BaseCommand):
    help = "Create fictional Tunisian customers, cards and transactions."

    def add_arguments(self, parser):
        parser.add_argument(
            "--password", required=True, help="Password of every demo customer."
        )

    def handle(self, *args, password, **options):
        if len(password) < 8:
            raise CommandError("Choose a password with at least 8 characters.")
        for customer in CUSTOMERS.values():
            assert len(customer[7]) == PIN_LENGTH

        emails = [email_of(key) for key in CUSTOMERS]
        old_images = [
            (image.storage, image.name)
            for kyc in KYC.objects.filter(user__email__in=emails)
            for image in (kyc.image, kyc.identity_image, kyc.signature)
            if image and image.name != "default.jpg"
        ]
        with transaction.atomic():
            demo_users = CustomUser.objects.filter(email__in=emails)
            Transaction.objects.filter(
                Q(sender__in=demo_users) | Q(recipient__in=demo_users)
            ).delete()
            demo_users.delete()
            users = {key: self.create_customer(key, password) for key in CUSTOMERS}
            balances = self.create_transactions(users)
            self.create_cards(users, balances)
            self.create_notifications()
            self.create_contacts_and_budgets(users)
            for key, balance in balances.items():
                Account.objects.filter(user=users[key]).update(account_balance=balance)
        for storage, name in old_images:
            storage.delete(name)
        self.report(users, balances)

    def create_customer(self, key, password):
        (name, gender, marital, born, city, state, mobile, pin, _, colour) = CUSTOMERS[key]
        user = CustomUser.objects.create_user(
            username=name, email=email_of(key), password=password
        )
        Account.objects.filter(user=user).update(
            # Easy to recognise, and the same each time the command runs.
            account_number=f"217{list(CUSTOMERS).index(key) + 1:010d}",
            account_status="active",
            kyc_submitted=True,
            kyc_confirmed=True,
            pin_hash=hash_pin(pin),
            date=timezone.now() - timedelta(days=200),
        )
        user = CustomUser.objects.get(pk=user.pk)  # with its updated account
        kyc = KYC(
            user=user, account=user.account, full_name=name, nationality="Tunisian",
            gender=gender, marital_status=marital, identity_type="national_id_card",
            date_of_birth=timezone.make_aware(datetime(*born)),
            country="Tunisia", state=state, city=city, mobile=mobile, fax="",
        )
        kyc.image.save(f"{key}.png", avatar(name, colour), save=False)
        kyc.identity_image.save(f"{key}-id.png", identity_card(name), save=False)
        kyc.signature.save(f"{key}-signature.png", signature(name), save=False)
        kyc.save()
        return user

    def create_transactions(self, users):
        """Create the history in order and return the resulting balances."""
        balances = {key: Decimal(customer[8]) for key, customer in CUSTOMERS.items()}
        history = [
            (days, payer, payee, payer, payee, amount, description, "transfer", "completed")
            for days, payer, payee, amount, description in TRANSFERS
        ] + [
            (days, asker, payer, payer, asker, amount, description, "request", status)
            for days, asker, payer, amount, description, status in REQUESTS
        ]
        now = timezone.localtime()
        for index, row in enumerate(sorted(history, key=lambda row: -row[0])):
            days, sender, recipient, payer, payee, amount, description, kind, status = row
            amount = Decimal(amount)
            created = Transaction.objects.create(
                user=users[sender], sender=users[sender], recipient=users[recipient],
                sender_account=users[sender].account,
                recipient_account=users[recipient].account,
                amount=amount, payment_description=description,
                transaction_type=kind, status=status,
            )
            date = now - timedelta(minutes=25)
            if days:
                date = (now - timedelta(days=days)).replace(
                    hour=9 + index * 5 % 12, minute=index * 17 % 60
                )
            Transaction.objects.filter(pk=created.pk).update(date=date)
            if status in ("completed", "request_settled"):
                balances[payer] -= amount
                balances[payee] += amount
                if balances[payer] < 0:
                    raise CommandError(f"{payer} cannot afford: {description}")
        return balances

    def create_cards(self, users, balances):
        rng = random.Random("kalesny")  # the same cards each time the command runs
        today = timezone.localdate()
        cards, funds, payments = {}, {}, {}
        for key, (owner, card_type, design, nickname, limit, blocked) in CARDS.items():
            funds[key] = Decimal(0)
            cards[key] = CreditCard.objects.create(
                user=users[owner], name=CUSTOMERS[owner][0].upper(), nickname=nickname,
                card_type=card_type, design=design, card_status=not blocked,
                monthly_limit=limit and Decimal(limit),
                card_number=demo_cards.new_number(card_type, rng), cvc=demo_cards.new_cvc(rng),
                month=rng.randint(1, 12), year=(today.year + rng.randint(2, 4)) % 100,
            )
        now = timezone.localtime()
        for index, row in enumerate(sorted(CARD_OPERATIONS, key=lambda row: -row[0])):
            days, key, kind, shop, amount, refusal = row
            card, amount = cards[key], Decimal(amount)
            merchant, category = MERCHANTS[shop] if shop else ("", "")
            operation = CardOperation.objects.create(
                user=card.user, card=card,
                card_label=f"{card.get_card_type_display()} {card.last4}",
                kind=kind, merchant=merchant, category=category, amount=amount,
                status="declined" if refusal else "approved", decline_reason=refusal,
                refund_of=payments.get((key, shop)) if kind == "refund" else None,
                date=(now - timedelta(days=days)).replace(
                    hour=10 + index * 3 % 10, minute=index * 23 % 60
                ),
            )
            if refusal:
                continue
            if kind == "payment":
                payments[key, shop] = operation
            funds[key] += -amount if kind == "payment" else amount
            owner = CARDS[key][0]
            if kind == "top_up":
                balances[owner] -= amount
            if funds[key] < 0 or balances[owner] < 0:
                raise CommandError(f"The card {key} cannot afford: {amount} on day -{days}")
        for key, card in cards.items():
            CreditCard.objects.filter(pk=card.pk).update(amount=funds[key])

    def create_notifications(self):
        """One for each recent event, as if it had happened in the app."""
        since = timezone.now() - timedelta(days=30)
        for found in Transaction.objects.filter(
            date__gte=since, sender__email__in=[email_of(key) for key in CUSTOMERS]
        ):
            user, kind = {
                "completed": (found.recipient, "money_received"),
                "request_sent": (found.recipient, "request_received"),
                "request_settled": (found.sender, "request_paid"),
                "request_declined": (found.sender, "request_declined"),
            }[found.status]
            Notification.objects.create(
                user=user, kind=kind, transaction=found, date=found.date,
                read=found.date < timezone.now() - timedelta(days=5),
            )

    def create_contacts_and_budgets(self, users):
        for key, nickname, note in CONTACTS:
            SavedContact.objects.create(
                user=users["amira"], account=users[key].account, nickname=nickname, note=note
            )
        for category, amount in BUDGETS.items():
            Budget.objects.create(user=users["amira"], category=category, amount=Decimal(amount))

    def report(self, users, balances):
        self.stdout.write(self.style.SUCCESS("Demo data created. Same password for all."))
        for key, user in users.items():
            self.stdout.write(
                f"{user.email:<22} PIN {CUSTOMERS[key][7]}  account "
                f"{user.account.account_number}  {balances[key]:>10,.3f} DT"
            )
