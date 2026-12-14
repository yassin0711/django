"""Every operation that moves money goes through this module.

Rules shared by all operations:
- they run in a database transaction: everything is saved, or nothing is;
- rows are locked, then re-read, before balances and statuses are checked;
- locks are always taken in the same order (transaction or card first, then
  accounts by primary key) so that concurrent operations cannot deadlock;
- the PIN is verified before the database transaction starts, because a
  rollback would also forget the failed attempt.
"""
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db import transaction as db_transaction
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone

from account.models import Account
from account.pins import verify_pin
from core import demo_cards
from core.merchants import MERCHANTS
from core.models import CardOperation, CreditCard, Notification, Transaction


MAX_AMOUNT = Decimal("9999999999.999")
MAX_CARDS = 8
MAX_DEPOSIT = Decimal("5000")
MAX_BALANCE_AFTER_DEPOSIT = Decimal("100000")


class PaymentError(Exception):
    """The operation was refused. The message can be shown to the user."""


class InvalidAmount(PaymentError):
    pass


class InsufficientFunds(PaymentError):
    pass


class AlreadyProcessed(PaymentError):
    pass


class AccountNotActive(PaymentError):
    pass


def parse_amount(value):
    """Convert user input to a positive Decimal with at most three decimals (millimes)."""
    try:
        amount = Decimal(str(value or "").strip())
    except InvalidOperation:
        raise InvalidAmount("Please enter a valid amount.") from None
    if not amount.is_finite():
        raise InvalidAmount("Please enter a valid amount.")
    if amount <= 0:
        raise InvalidAmount("The amount must be greater than zero.")
    if amount > MAX_AMOUNT:
        raise InvalidAmount("The amount is too large.")
    if amount != amount.quantize(Decimal("0.001")):
        raise InvalidAmount("The amount cannot have more than three decimals (millimes).")
    return amount


def create_transfer(user, recipient_account, amount, description):
    """Prepare a transfer. No money moves until execute_transfer()."""
    amount = parse_amount(amount)
    sender_account = Account.objects.get(user=user)
    require_active(sender_account)
    if sender_account.pk == recipient_account.pk:
        raise PaymentError("You cannot transfer money to your own account.")
    if sender_account.account_balance < amount:
        raise InsufficientFunds("You do not have enough money for this transfer.")
    return Transaction.objects.create(
        user=user,
        amount=amount,
        payment_description=(description or "").strip()[:1000],
        sender=user,
        recipient=recipient_account.user,
        sender_account=sender_account,
        recipient_account=recipient_account,
        status="processing",
        transaction_type="transfer",
    )


def create_payment_request(user, payer_account, amount, description):
    """Prepare a payment request: `user` asks `payer_account` for money."""
    amount = parse_amount(amount)
    require_active(Account.objects.get(user=user))
    if user.account.pk == payer_account.pk:
        raise PaymentError("You cannot request money from your own account.")
    return Transaction.objects.create(
        user=user,
        amount=amount,
        payment_description=(description or "").strip()[:1000],
        sender=user,
        recipient=payer_account.user,
        sender_account=user.account,
        recipient_account=payer_account,
        status="request_processing",
        transaction_type="request",
    )


def execute_transfer(user, transaction_id, pin):
    verify_pin(user, pin)
    with db_transaction.atomic():
        transfer = _lock_transaction(
            transaction_id, "processing", sender=user, transaction_type="transfer"
        )
        _pay(
            user,
            payer_id=transfer.sender_account_id,
            payee_id=transfer.recipient_account_id,
            amount=transfer.amount,
        )
        transfer.status = "completed"
        transfer.updated = timezone.now()
        transfer.save(update_fields=["status", "updated"])
        notify(transfer.recipient, "money_received", transfer)
    return transfer


def send_payment_request(user, transaction_id, pin):
    verify_pin(user, pin)
    with db_transaction.atomic():
        payment_request = _lock_transaction(
            transaction_id, "request_processing", sender=user, transaction_type="request"
        )
        payment_request.status = "request_sent"
        payment_request.updated = timezone.now()
        payment_request.save(update_fields=["status", "updated"])
        notify(payment_request.recipient, "request_received", payment_request)
    return payment_request


def settle_payment_request(user, transaction_id, pin):
    """Pay a request. Its recipient pays, its sender receives the money."""
    verify_pin(user, pin)
    with db_transaction.atomic():
        payment_request = _lock_transaction(
            transaction_id, "request_sent", recipient=user, transaction_type="request"
        )
        _pay(
            user,
            payer_id=payment_request.recipient_account_id,
            payee_id=payment_request.sender_account_id,
            amount=payment_request.amount,
        )
        payment_request.status = "request_settled"
        payment_request.updated = timezone.now()
        payment_request.save(update_fields=["status", "updated"])
        notify(payment_request.sender, "request_paid", payment_request)
    return payment_request


@db_transaction.atomic
def decline_payment_request(user, transaction_id):
    """The person asked to pay refuses. No money moves."""
    payment_request = _lock_transaction(
        transaction_id, "request_sent", recipient=user, transaction_type="request"
    )
    payment_request.status = "request_declined"
    payment_request.updated = timezone.now()
    payment_request.save(update_fields=["status", "updated"])
    notify(payment_request.sender, "request_declined", payment_request)


@db_transaction.atomic
def cancel_payment_request(user, transaction_id):
    payment_request = _lock_transaction(
        transaction_id,
        "request_processing",
        "request_sent",
        sender=user,
        transaction_type="request",
    )
    payment_request.delete()


@db_transaction.atomic
def cancel_transfer(user, transaction_id):
    """Forget a transfer that was prepared but never confirmed."""
    _lock_transaction(
        transaction_id, "processing", sender=user, transaction_type="transfer"
    ).delete()


@db_transaction.atomic
def deposit(user, amount):
    """Add simulated money to the account. Only exists in demo mode."""
    if not settings.DEMO_MODE:
        raise PaymentError("Simulated deposits are turned off.")
    amount = parse_amount(amount)
    if amount > MAX_DEPOSIT:
        raise InvalidAmount(f"You can add up to {MAX_DEPOSIT:,} DT at a time.")
    account = Account.objects.select_for_update().get(user=user)
    require_active(account)
    if account.account_balance + amount > MAX_BALANCE_AFTER_DEPOSIT:
        raise InvalidAmount(
            f"Demo deposits stop at a balance of {MAX_BALANCE_AFTER_DEPOSIT:,} DT."
        )
    account.account_balance += amount
    account.save(update_fields=["account_balance"])
    return Transaction.objects.create(
        user=user,
        amount=amount,
        payment_description="Simulated deposit",
        recipient=user,
        recipient_account=account,
        status="completed",
        transaction_type="deposit",
        updated=timezone.now(),
    )


@db_transaction.atomic
def create_card(user, card):
    """Issue `card`, an unsaved CreditCard, with fictional details."""
    # The lock makes simultaneous requests respect the maximum.
    require_active(Account.objects.select_for_update().get(user=user))
    if CreditCard.objects.filter(user=user).count() >= MAX_CARDS:
        raise PaymentError(f"You can have up to {MAX_CARDS} cards. Remove one first.")
    card.user = user
    card.card_number = demo_cards.new_number(card.card_type)
    card.cvc = demo_cards.new_cvc()
    card.month, card.year = demo_cards.new_expiry()
    card.save()
    return card


@db_transaction.atomic
def fund_card(user, card_id, amount):
    amount = parse_amount(amount)
    card, account = _lock_card_and_account(user, card_id)
    require_active(account)
    if not card.card_status:
        raise PaymentError("This card is blocked. Unblock it to add money.")
    if account.account_balance < amount:
        raise InsufficientFunds("You do not have enough money in your account.")
    account.account_balance -= amount
    account.save(update_fields=["account_balance"])
    card.amount += amount
    card.save(update_fields=["amount"])
    _record(card, "top_up", amount)


@db_transaction.atomic
def withdraw_from_card(user, card_id, amount):
    amount = parse_amount(amount)
    card, account = _lock_card_and_account(user, card_id)
    if card.amount < amount:
        raise InsufficientFunds("There is not enough money on this card.")
    card.amount -= amount
    card.save(update_fields=["amount"])
    account.account_balance += amount
    account.save(update_fields=["account_balance"])
    _record(card, "withdrawal", amount)


@db_transaction.atomic
def remove_card(user, card_id):
    """Delete a card and return its remaining funds to the account."""
    card, account = _lock_card_and_account(user, card_id)
    if card.amount < 0:
        raise PaymentError("This card has a negative balance and cannot be removed.")
    if card.amount:
        account.account_balance += card.amount
        account.save(update_fields=["account_balance"])
        _record(card, "withdrawal", card.amount)
    card.delete()


@db_transaction.atomic
def set_card_blocked(user, card_id, blocked):
    card = _lock_card(user, card_id)
    card.card_status = not blocked
    card.save(update_fields=["card_status"])
    return card


@db_transaction.atomic
def pay_with_card(user, card_id, merchant_key, amount):
    """Simulate a payment in a fictional shop.

    A refusal by the card is a result, not an error: it is recorded and returned
    like an accepted payment.
    """
    amount = parse_amount(amount)
    if merchant_key not in MERCHANTS:
        raise PaymentError("Choose a shop from the list.")
    merchant, category = MERCHANTS[merchant_key]
    card, account = _lock_card_and_account(user, card_id)
    reason = _decline_reason(card, account, amount)
    if not reason:
        card.amount -= amount
        card.save(update_fields=["amount"])
    return _record(
        card,
        "payment",
        amount,
        merchant=merchant,
        category=category,
        status="declined" if reason else "approved",
        decline_reason=reason,
    )


@db_transaction.atomic
def refund_payment(user, reference):
    """Simulate the shop giving the money back, once."""
    found = get_object_or_404(CardOperation, reference=reference, user=user)
    if found.card is None:
        raise PaymentError("This card was removed, so the payment cannot be refunded.")
    card = _lock_card(user, found.card.card_id)
    payment = CardOperation.objects.select_for_update().get(pk=found.pk)
    if payment.kind != "payment" or payment.status != "approved":
        raise PaymentError("Only an approved payment can be refunded.")
    if CardOperation.objects.filter(refund_of=payment).exists():
        raise AlreadyProcessed("This payment has already been refunded.")
    card.amount += payment.amount
    card.save(update_fields=["amount"])
    return _record(
        card,
        "refund",
        payment.amount,
        merchant=payment.merchant,
        category=payment.category,
        refund_of=payment,
    )


def spent_this_month(card):
    """Approved payments of the current month. Refunds free the limit again."""
    start = timezone.localtime().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    totals = CardOperation.objects.filter(card=card, date__gte=start, status="approved").aggregate(
        paid=Sum("amount", filter=Q(kind="payment")),
        refunded=Sum("amount", filter=Q(kind="refund", refund_of__date__gte=start)),
    )
    return (totals["paid"] or Decimal(0)) - (totals["refunded"] or Decimal(0))


def require_active(account):
    if account.account_status == "active":
        return
    if account.account_status == "pending":
        raise AccountNotActive("Your identity is still being checked. You cannot do this yet.")
    raise AccountNotActive("Your account is not active, so you cannot do this.")


def notify(user, kind, transaction=None):
    if user is not None:
        Notification.objects.create(user=user, kind=kind, transaction=transaction)


def _decline_reason(card, account, amount):
    if account.account_status != "active":
        return "Your account is not active"
    if not card.card_status:
        return "The card is blocked"
    if card.is_expired:
        return "The card has expired"
    if card.amount < amount:
        return "Not enough money on the card"
    if card.monthly_limit is not None and spent_this_month(card) + amount > card.monthly_limit:
        return "Over the monthly limit of the card"
    return ""


def _record(card, kind, amount, **details):
    return CardOperation.objects.create(
        user_id=card.user_id,
        card=card,
        card_label=f"{card.get_card_type_display()} {card.last4}",
        kind=kind,
        amount=amount,
        **details,
    )


def _lock_transaction(transaction_id, *expected_statuses, **owner):
    # No join here: on PostgreSQL it would also lock the joined account rows,
    # outside the order that _pay() relies on.
    locked = get_object_or_404(
        Transaction.objects.select_for_update(),
        transaction_id=transaction_id,
        **owner,
    )
    if locked.status not in expected_statuses:
        raise AlreadyProcessed("This transaction has already been processed.")
    return locked


def _lock_card(user, card_id):
    return get_object_or_404(
        CreditCard.objects.select_for_update(), card_id=card_id, user=user
    )


def _lock_card_and_account(user, card_id):
    card = _lock_card(user, card_id)
    account = Account.objects.select_for_update().get(user=user)
    return card, account


def _pay(user, payer_id, payee_id, amount):
    accounts = {
        account.pk: account
        for account in Account.objects.select_for_update()
        .filter(pk__in=[payer_id, payee_id])
        .order_by("pk")
    }
    payer = accounts.get(payer_id)
    payee = accounts.get(payee_id)
    if payer is None or payee is None or payer.user_id != user.pk:
        raise PaymentError("This transaction can no longer be processed.")
    require_active(payer)
    # Transactions created before amounts were validated may still be pending.
    if payer.pk == payee.pk or amount <= 0:
        raise PaymentError("This transaction is invalid and cannot be processed.")

    if payer.account_balance < amount:
        raise InsufficientFunds(
            "You do not have enough money in your account for this payment."
        )

    payer.account_balance -= amount
    payer.save(update_fields=["account_balance"])
    payee.account_balance += amount
    payee.save(update_fields=["account_balance"])
