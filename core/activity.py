"""Read-only queries behind the dashboard, the activity list and the statistics."""
from datetime import datetime, timedelta
from decimal import Decimal

from django.db.models import Max, Q, Sum, Value
from django.db.models.functions import Coalesce, TruncMonth
from django.utils import timezone

from account.models import Account
from core.merchants import CATEGORIES
from core.models import CardOperation, CreditCard, Transaction

# In a transfer the sender pays. In a payment request the sender asks for money
# and the recipient pays. A deposit only has a recipient.
MOVED = Q(transaction_type__in=("transfer", "deposit"), status="completed") | Q(
    transaction_type="request", status="request_settled"
)
# Prepared by the sender, not confirmed with the PIN yet.
DRAFT_STATUSES = ("processing", "request_processing")


def movements(user, start):
    """Transactions that really moved money since `start`, dated by `moved_at`.

    `updated` is the payment date; transactions made before it was recorded only
    have their creation date.
    """
    return Transaction.objects.annotate(moved_at=Coalesce("updated", "date")).filter(
        MOVED, incoming(user) | outgoing(user), moved_at__gte=start
    )


def incoming(user):
    return Q(transaction_type__in=("transfer", "deposit"), recipient=user) | Q(
        transaction_type="request", sender=user
    )


def outgoing(user):
    return Q(transaction_type="transfer", sender=user) | Q(
        transaction_type="request", recipient=user
    )


def transactions_of(user):
    """Transactions of `user`, without the other party's unconfirmed drafts."""
    return (
        Transaction.objects.filter(
            Q(sender=user) | Q(recipient=user) & ~Q(status__in=DRAFT_STATUSES),
            transaction_type__in=("transfer", "request", "deposit"),
        )
        .select_related(
            "sender__kyc", "recipient__kyc", "sender_account", "recipient_account"
        )
        .order_by("-date", "-id")
    )


def filtered(user, show):
    transactions = transactions_of(user)
    if show == "sent":
        return transactions.filter(transaction_type="transfer", sender=user)
    if show == "received":
        return transactions.filter(
            transaction_type__in=("transfer", "deposit"), recipient=user
        )
    if show == "requests":
        return transactions.filter(transaction_type="request")
    if show == "cards":
        return transactions.none()
    return transactions


def feed(user, show="", search="", start=None, end=None):
    """Transactions and card operations together, newest first.

    Returns light (pk, date, source) rows that can be counted and sliced;
    load() turns a slice into objects.
    """
    transactions = filtered(user, show)
    operations = CardOperation.objects.filter(user=user)
    if show not in ("", "cards"):
        operations = operations.none()
    if search:
        transactions = transactions.filter(
            Q(payment_description__icontains=search)
            | Q(transaction_id__iexact=search)
            | Q(sender=user) & _named("recipient", search)
            | Q(recipient=user) & _named("sender", search)
        )
        operations = operations.filter(
            Q(merchant__icontains=search)
            | Q(card_label__icontains=search)
            | Q(reference__iexact=search)
        )
    if start:
        transactions = transactions.filter(date__date__gte=start)
        operations = operations.filter(date__date__gte=start)
    if end:
        transactions = transactions.filter(date__date__lte=end)
        operations = operations.filter(date__date__lte=end)
    # .order_by() first: the parts of a union cannot have their own order.
    return (
        transactions.order_by()
        .values_list("pk", "date", Value("transaction"))
        .union(operations.order_by().values_list("pk", "date", Value("card")), all=True)
        .order_by("-date", "-pk")
    )


def load(user, rows):
    rows = list(rows)
    transactions = transactions_of(user).in_bulk(
        [pk for pk, _, source in rows if source == "transaction"]
    )
    operations = (
        CardOperation.objects.filter(user=user)
        .select_related("card")
        .in_bulk([pk for pk, _, source in rows if source == "card"])
    )
    items = []
    for pk, date, source in rows:
        found = (transactions if source == "transaction" else operations).get(pk)
        if found:
            items.append({
                "source": source,
                "object": found,
                "date": date,
                "day": timezone.localtime(date).date(),
            })
    return items


def recent_people(user, limit=6):
    """The people `user` most recently exchanged money with, without duplicates."""
    latest = {}
    transfers = Transaction.objects.filter(
        MOVED, transaction_type__in=("transfer", "request")
    )
    for me, other in (("sender", "recipient"), ("recipient", "sender")):
        rows = (
            transfers.filter(**{me: user})
            .exclude(**{f"{other}_account": None})
            .values_list(f"{other}_account")
            .annotate(last=Max("date"))
        )
        for account_id, date in rows:
            latest[account_id] = max(date, latest.get(account_id, date))
    newest = sorted(latest, key=latest.get, reverse=True)[:limit]
    accounts = Account.objects.select_related("user__kyc").in_bulk(newest)
    return [accounts[pk] for pk in newest if pk in accounts]


def month_keys(months):
    today = timezone.localdate()
    first = today.year * 12 + today.month - months
    return [(index // 12, index % 12 + 1) for index in range(first, first + months)]


def monthly_totals(user, months=6):
    """Money in and out for the last `months` months, card payments included."""
    keys = month_keys(months)
    start = timezone.make_aware(datetime(*keys[0], 1))
    totals = {key: {"money_in": Decimal(0), "money_out": Decimal(0)} for key in keys}

    sums = [
        movements(user, start)
        .annotate(month=TruncMonth("moved_at"))
        .values_list("month")
        .annotate(
            money_in=Sum("amount", filter=incoming(user)),
            money_out=Sum("amount", filter=outgoing(user)),
        )
        .order_by("month"),
        CardOperation.objects.filter(
            user=user, status="approved", kind__in=("payment", "refund"), date__gte=start
        )
        .annotate(month=TruncMonth("date"))
        .values_list("month")
        .annotate(
            money_in=Sum("amount", filter=Q(kind="refund")),
            money_out=Sum("amount", filter=Q(kind="payment")),
        )
        .order_by("month"),
    ]
    for rows in sums:
        for month, money_in, money_out in rows:
            total = totals.get((month.year, month.month))
            if total:
                total["money_in"] += money_in or 0
                total["money_out"] += money_out or 0

    result = [{"month": datetime(*key, 1), **totals[key]} for key in keys]
    highest = max(max(row["money_in"], row["money_out"]) for row in result)
    for row in result:
        for name in ("money_in", "money_out"):
            row[f"{name}_percent"] = float(row[name] / highest * 100) if highest else 0
    return {
        "months": result,
        "highest": highest,
        "total_in": sum(row["money_in"] for row in result),
        "total_out": sum(row["money_out"] for row in result),
    }


def total_balance(user):
    cards = CreditCard.objects.filter(user=user).aggregate(Sum("amount"))["amount__sum"]
    return Account.objects.get(user=user).account_balance + (cards or 0)


def balance_history(user, months=6):
    """Account and cards together at the end of each day, oldest first.

    Worked out backwards from today's balance. Moving money between the account
    and a card does not change the total.
    """
    year, month = month_keys(months)[0]
    start = timezone.make_aware(datetime(year, month, 1))
    first = start.date()
    changes = {}
    for date, amount, kind, sender_id in movements(user, start).values_list(
        "moved_at", "amount", "transaction_type", "sender_id"
    ):
        is_outgoing = (sender_id == user.pk) == (kind == "transfer") and kind != "deposit"
        day = timezone.localtime(date).date()
        changes[day] = changes.get(day, 0) + (-amount if is_outgoing else amount)
    for date, amount, kind in CardOperation.objects.filter(
        user=user, status="approved", kind__in=("payment", "refund"), date__gte=start
    ).values_list("date", "amount", "kind"):
        day = timezone.localtime(date).date()
        changes[day] = changes.get(day, 0) + (amount if kind == "refund" else -amount)

    balance = total_balance(user)
    day = timezone.localdate()
    history = []
    while day >= first:
        history.append((day, balance))
        balance -= changes.get(day, 0)
        day -= timedelta(days=1)
    return history[::-1]


def spending_by_category(user, months=6):
    """Card payments less refunds, largest category first."""
    start = timezone.make_aware(datetime(*month_keys(months)[0], 1))
    rows = (
        CardOperation.objects.filter(
            user=user, status="approved", kind__in=("payment", "refund"), date__gte=start
        )
        .values_list("category")
        .annotate(
            paid=Sum("amount", filter=Q(kind="payment")),
            refunded=Sum("amount", filter=Q(kind="refund")),
        )
        .order_by()
    )
    totals = [
        {"key": key, "label": CATEGORIES.get(key, "Other"), "amount": (paid or 0) - (refunded or 0)}
        for key, paid, refunded in rows
    ]
    return _shares([row for row in totals if row["amount"] > 0])


def most_paid_people(user, months=6, limit=5):
    start = timezone.make_aware(datetime(*month_keys(months)[0], 1))
    totals = {}
    payments = movements(user, start).filter(outgoing(user)).select_related(
        "sender__kyc", "recipient__kyc"
    )
    for payment in payments:
        person = payment.recipient if payment.transaction_type == "transfer" else payment.sender
        if person:
            row = totals.setdefault(person.pk, {"person": person, "amount": 0, "count": 0})
            row["amount"] += payment.amount
            row["count"] += 1
    return _shares(list(totals.values()))[:limit]


def _named(party, search):
    return Q(**{f"{party}__kyc__full_name__icontains": search}) | Q(
        **{f"{party}__username__icontains": search}
    )


def _shares(rows):
    rows.sort(key=lambda row: -row["amount"])
    for row in rows:
        row["percent"] = float(row["amount"] / rows[0]["amount"] * 100)
    return rows
