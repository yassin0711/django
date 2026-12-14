from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render

from account.decorators import active_required, kyc_required
from account.models import KYC, Account
from account import pins
from core import activity, services
from core.models import SavedContact, Transaction


def _get_transfer(user, account_number, transaction_id):
    return get_object_or_404(
        Transaction.objects.select_related("sender_account", "recipient_account"),
        transaction_id=transaction_id,
        sender=user,
        recipient_account__account_number=account_number,
        transaction_type="transfer",
    )


@active_required
def search_users_by_account_number(request):
    
    kyc = KYC.objects.get(user=request.user)
    account = Account.objects.get(user=request.user)
    account_query = Account.objects.select_related("user__kyc").exclude(user=request.user)
    query = "".join((request.POST.get("account_number") or "").split())
    
    if query:
        account_query = account_query.filter(
            Q(account_number=query)|
            Q(account_id=query) 
        ).distinct()
    
    context = {
        "kyc": kyc,
        "account": account,
        "account_query": account_query,
        "query": query,
        "recent_people": activity.recent_people(request.user),
        "contacts": SavedContact.objects.filter(user=request.user).select_related("account__user__kyc"),
    }
    return render(request, "transfer/search-user-by-account-number.html", context)

@active_required
def amount_transfer(request, account_number):
    kyc = KYC.objects.get(user=request.user)
    account = Account.objects.get(user=request.user)
    
    try:
        account_query = Account.objects.get(account_number=account_number)
    except Account.DoesNotExist:
        messages.warning(request, "Account does not exist.")
        return redirect("core:search-account")
    
    context = { 
        "kyc": kyc,
        "account": account,
        "account_query": account_query,
    }
    return render(request, "transfer/amount-transfer.html", context)

@login_required
def amount_transfer_process(request, account_number): 
    recipient_account = get_object_or_404(Account, account_number=account_number)
    
    if request.method != "POST":
        messages.warning(request, "Error occurred. Try again later.")
        return redirect("account:account")

    try:
        transaction = services.create_transfer(
            request.user,
            recipient_account,
            request.POST.get("amount-send"),
            request.POST.get("description"),
        )
    except services.PaymentError as error:
        messages.warning(request, str(error))
        return redirect("core:amount-transfer", account_number)
    return redirect("core:transfer-confirmation", account_number, transaction.transaction_id)

@kyc_required
def transfer_confirmation(request, account_number, transaction_id):
    transaction = _get_transfer(request.user, account_number, transaction_id)
    if transaction.status != "processing":
        messages.warning(request, "This transaction has already been processed.")
        return redirect("core:transactions")
    
    context = {
        "kyc": KYC.objects.get(user=request.user),
        "account": transaction.sender_account,
        "account_query": transaction.recipient_account,
        "transaction": transaction,
    }
    return render(request, "transfer/transfer-confirmation.html", context)

@login_required
def transfer_process(request, account_number, transaction_id):
    if request.method != "POST":
        messages.warning(request, "An error occurred, try again later.")
        return redirect("account:account")

    _get_transfer(request.user, account_number, transaction_id)
    try:
        services.execute_transfer(
            request.user, transaction_id, request.POST.get("pin-number")
        )
    except services.AlreadyProcessed as error:
        messages.warning(request, str(error))
        return redirect("core:transactions")
    except pins.PinUnavailable as error:
        messages.warning(request, str(error))
        return redirect("account:account")
    except (pins.PinError, services.PaymentError) as error:
        messages.warning(request, str(error))
        return redirect("core:transfer-confirmation", account_number, transaction_id)

    messages.success(request, "Transfer Successful.")
    return redirect("core:transfer-completed", account_number, transaction_id)


@kyc_required
def transfer_completed(request, account_number, transaction_id):
    transaction = _get_transfer(request.user, account_number, transaction_id)
    if transaction.status != "completed":
        messages.warning(request, "This transfer is not completed.")
        return redirect("core:transactions")
    
    context = {
        "kyc": KYC.objects.get(user=request.user),
        "account": transaction.sender_account,
        "account_query": transaction.recipient_account,
        "transaction": transaction,
    }
    return render(request, "transfer/transfer-completed.html", context)
