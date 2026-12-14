from django.shortcuts import get_object_or_404, render, redirect
from account.decorators import active_required, kyc_required
from account.models import KYC, Account
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.contrib import messages
from account import pins
from core import activity, services
from core.models import SavedContact, Transaction


# In a payment request, `sender` is the user asking for money and `recipient`
# is the user who pays.

def _get_sent_request(user, account_number, transaction_id):
    """A request created by `user`. `account_number` is the payer's account."""
    return get_object_or_404(
        Transaction.objects.select_related("sender_account", "recipient_account"),
        transaction_id=transaction_id,
        sender=user,
        recipient_account__account_number=account_number,
        transaction_type="request",
    )


def _get_received_request(user, account_number, transaction_id):
    """A request `user` has to pay. `account_number` is the requester's account."""
    return get_object_or_404(
        Transaction.objects.select_related("sender_account", "recipient_account"),
        transaction_id=transaction_id,
        recipient=user,
        sender_account__account_number=account_number,
        transaction_type="request",
    )


@active_required
def search_users_request(request):
    kyc = KYC.objects.get(user=request.user)
    account = Account.objects.get(user=request.user)
    account_query = Account.objects.select_related("user__kyc").exclude(user=request.user)
    query = "".join((request.POST.get("account_number") or "").split())
    
    if query:
        account_query = account_query.filter(
            Q(account_number=query) | Q(account_id=query)
        ).distinct()
        
    context = {
        "kyc": kyc,
        "account": account,
        "account_query": account_query,
        "query": query,
        "recent_people": activity.recent_people(request.user),
        "contacts": SavedContact.objects.filter(user=request.user).select_related("account__user__kyc"),
    }
    
    return render(request, "payment_request/search_user.html", context)

@active_required
def amount_request(request, account_number):
    context = {
        "kyc": KYC.objects.get(user=request.user),
        "account": Account.objects.get(user=request.user),
        "account_query": get_object_or_404(Account, account_number=account_number),
    }
    
    return render(request, "payment_request/amount-request.html", context)

@login_required
def amount_request_process(request, account_number):
    payer_account = get_object_or_404(Account, account_number=account_number)
    
    if request.method != "POST":
        messages.warning(request, "Error occurred. Try again later.")
        return redirect("account:dashboard")

    try:
        transaction = services.create_payment_request(
            request.user,
            payer_account,
            request.POST.get("amount-request"),
            request.POST.get("description"),
        )
    except services.PaymentError as error:
        messages.warning(request, str(error))
        return redirect("core:amount-request", account_number)
    return redirect("core:amount-request-confirmation", account_number, transaction.transaction_id)

@kyc_required
def amount_request_confirmation(request, account_number, transaction_id):
    transaction = _get_sent_request(request.user, account_number, transaction_id)
    if transaction.status != "request_processing":
        messages.warning(request, "This transaction has already been processed.")
        return redirect("core:transactions")
    
    context = {
        "kyc": KYC.objects.get(user=request.user),
        "account": transaction.sender_account,
        "account_query": transaction.recipient_account,
        "transaction": transaction,
    }
    
    return render(request, "payment_request/amount-request-confirmation.html", context)

@login_required
def amount_request_dispatch(request, account_number, transaction_id):
    if request.method != "POST":
        messages.warning(request, "An error occurred, please try again later.") 
        return redirect("account:dashboard")

    _get_sent_request(request.user, account_number, transaction_id)
    try:
        services.send_payment_request(
            request.user, transaction_id, request.POST.get("pin-number")
        )
    except pins.PinUnavailable as error:
        messages.warning(request, str(error))
        return redirect("account:account")
    except pins.IncorrectPin as error:
        messages.warning(request, str(error))
        return redirect("core:amount-request-confirmation", account_number, transaction_id)
    except services.PaymentError as error:
        messages.warning(request, str(error))
        return redirect("core:transactions")

    messages.success(request, "Your payment request has been sent successfully.")
    return redirect("core:amount-request-completed", account_number, transaction_id)

@kyc_required
def amount_request_completed(request, account_number, transaction_id):
    transaction = _get_sent_request(request.user, account_number, transaction_id)
    if transaction.status not in ("request_sent", "request_settled"):
        messages.warning(request, "This payment request has not been sent.")
        return redirect("core:transactions")
    
    context = {
        "kyc": KYC.objects.get(user=request.user),
        "account": transaction.sender_account,
        "account_query": transaction.recipient_account,
        "transaction": transaction,
    }
    
    return render(request, "payment_request/amount-request-completed.html", context)

@kyc_required
def settlement_confirmation(request, account_number, transaction_id):
    transaction = _get_received_request(request.user, account_number, transaction_id)
    if transaction.status != "request_sent":
        messages.warning(request, "This payment request cannot be settled.")
        return redirect("core:transactions")
    
    context = {
        "kyc": KYC.objects.get(user=request.user),
        "account": transaction.recipient_account,
        "account_query": transaction.sender_account,
        "transaction": transaction,
    }
    
    return render(request, "payment_request/settlement-confirmation.html", context)

@login_required
def settlement_processing(request, account_number, transaction_id):
    if request.method != "POST":
        messages.warning(request, "An error occurred. Please try again later.")
        return redirect("account:dashboard")

    transaction = _get_received_request(request.user, account_number, transaction_id)
    try:
        services.settle_payment_request(
            request.user, transaction_id, request.POST.get("pin-number")
        )
    except services.AlreadyProcessed:
        messages.warning(request, "This payment request cannot be settled.")
        return redirect("core:transactions")
    except pins.PinUnavailable as error:
        messages.warning(request, str(error))
        return redirect("account:account")
    except (pins.PinError, services.PaymentError) as error:
        messages.warning(request, str(error))
        return redirect("core:settlement-confirmation", account_number, transaction_id)

    requester_kyc = getattr(transaction.sender, "kyc", None)
    requester_name = requester_kyc.full_name if requester_kyc else transaction.sender.username
    messages.success(request, f"Payment request from {requester_name} was settled successfully.")
    return redirect("core:settlement-completed", account_number, transaction_id)

@kyc_required
def settlement_completed(request, account_number, transaction_id):
    transaction = _get_received_request(request.user, account_number, transaction_id)
    if transaction.status != "request_settled":
        messages.warning(request, "This payment request is not settled.")
        return redirect("core:transactions")
    
    context = {
        "account": transaction.sender_account,
        "transaction": transaction,
    }
    
    return render(request, "payment_request/settlement-completed.html", context)

@login_required
def cancel_payment_request(request, transaction_id):
    if request.method != "POST":
        messages.warning(request, "Use the Cancel button to cancel a payment request.")
        return redirect("core:transactions")

    try:
        services.cancel_payment_request(request.user, transaction_id)
    except services.PaymentError as error:
        messages.warning(request, str(error))
    else:
        messages.success(request, "Payment request successfully cancelled.")
    return redirect("core:transactions")


@login_required
def decline_payment_request(request, transaction_id):
    if request.method == "POST":
        try:
            services.decline_payment_request(request.user, transaction_id)
        except services.PaymentError as error:
            messages.warning(request, str(error))
        else:
            messages.success(request, "You declined the request. The other person was told.")
    return redirect("core:transactions")
