from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from account.decorators import active_required, kyc_required
from account.models import Account
from core import services
from core.forms import CardSettingsForm, NewCardForm
from core.merchants import CATEGORIES, MERCHANTS
from core.models import CardOperation, CreditCard


def _card(request, card_id):
    return get_object_or_404(CreditCard, card_id=card_id, user=request.user)


@kyc_required
def card_list(request):
    cards = CreditCard.objects.filter(user=request.user).order_by("-id")
    context = {
        "cards": cards,
        "total": sum(card.amount for card in cards),
        "can_add": len(cards) < services.MAX_CARDS,
        "max_cards": services.MAX_CARDS,
        "operations": CardOperation.objects.filter(user=request.user).select_related("card")[:6],
    }
    return render(request, "cards/card-list.html", context)


@active_required
def new_card(request):
    if request.method == "POST":
        form = NewCardForm(request.POST)
        if form.is_valid():
            try:
                card = services.create_card(request.user, form.save(commit=False))
            except services.PaymentError as error:
                form.add_error(None, str(error))
            else:
                messages.success(request, "Your demo card is ready. Add money to start paying with it.")
                return redirect("core:card-details", card.card_id)
    else:
        form = NewCardForm(
            initial={"name": request.user.kyc.full_name.upper()[:26], "card_type": "visa"}
        )
    return render(request, "cards/card-form.html", {"form": form})


@login_required
def card_detail(request, card_id):
    card = _card(request, card_id)
    spent = services.spent_this_month(card)
    context = {
        "card": card,
        "account": Account.objects.get(user=request.user),
        "operations": CardOperation.objects.filter(card=card)[:10],
        "spent": spent,
        "spent_percent": min(float(spent / card.monthly_limit * 100), 100) if card.monthly_limit else 0,
    }
    return render(request, "cards/card-details.html", context)


@login_required
def edit_card(request, card_id):
    card = _card(request, card_id)
    form = CardSettingsForm(request.POST or None, instance=card)
    if request.method == "POST" and form.is_valid():
        # Only these columns: the balance may be changing at the same time.
        card.save(update_fields=form.Meta.fields)
        messages.success(request, "Your card was updated.")
        return redirect("core:card-details", card_id)
    return render(request, "cards/card-form.html", {"form": form, "card": card})


@require_POST
@login_required
def block_card(request, card_id):
    blocked = request.POST.get("block") == "1"
    services.set_card_blocked(request.user, card_id, blocked)
    messages.success(
        request,
        "The card is blocked. Every payment will be refused."
        if blocked
        else "The card is unblocked. It can pay again.",
    )
    return redirect("core:card-details", card_id)


@login_required
def pay(request, card_id):
    card = _card(request, card_id)
    chosen = request.POST.get("merchant", "")
    error = ""
    if request.method == "POST":
        try:
            operation = services.pay_with_card(
                request.user, card_id, chosen, request.POST.get("amount")
            )
        except services.PaymentError as refused:
            error = str(refused)
        else:
            return redirect("core:card-operation", operation.reference)
    context = {
        "card": card,
        "merchants": [
            {"key": key, "name": name, "category": category, "label": CATEGORIES[category]}
            for key, (name, category) in MERCHANTS.items()
        ],
        "chosen": chosen,
        "amount": request.POST.get("amount", ""),
        "error": error,
    }
    return render(request, "cards/pay.html", context)


@login_required
def operation_detail(request, reference):
    operation = get_object_or_404(
        CardOperation.objects.select_related("card", "refund_of", "refunded_by"),
        reference=reference,
        user=request.user,
    )
    return render(request, "cards/operation.html", {"operation": operation})


@require_POST
@login_required
def refund(request, reference):
    try:
        operation = services.refund_payment(request.user, reference)
    except services.PaymentError as error:
        messages.warning(request, str(error))
        return redirect("core:card-operation", reference)
    messages.success(request, "The payment was refunded to your card.")
    return redirect("core:card-operation", operation.reference)


@login_required
def fund_card(request, card_id):
    if request.method == "POST":
        try:
            services.fund_card(request.user, card_id, request.POST.get("funding-amount"))
        except services.PaymentError as error:
            messages.warning(request, str(error))
        else:
            messages.success(request, "The money is on your card.")
    return redirect("core:card-details", card_id)


@login_required
def withdraw_from_card(request, card_id):
    if request.method == "POST":
        try:
            services.withdraw_from_card(request.user, card_id, request.POST.get("amount"))
        except services.PaymentError as error:
            messages.warning(request, str(error))
        else:
            messages.success(request, "The money is back in your account.")
    return redirect("core:card-details", card_id)


@login_required
def remove_card(request, card_id):
    if request.method == "POST":
        try:
            services.remove_card(request.user, card_id)
        except services.PaymentError as error:
            messages.warning(request, str(error))
        else:
            messages.success(request, "The card was removed.")
            return redirect("core:cards")
    return redirect("core:card-details", card_id)
