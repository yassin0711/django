from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect

from account.models import KYC, Account
from core.services import AccountNotActive, require_active


def kyc_required(view):
    """Sign-in required, then a submitted KYC form."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not KYC.objects.filter(user=request.user).exists():
            messages.info(request, "Confirm your identity first. It takes two minutes.")
            return redirect("account:kyc-reg")
        return view(request, *args, **kwargs)

    return login_required(wrapper)


def active_required(view):
    """Same, and the account must be active: for pages that start a payment."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        try:
            require_active(Account.objects.get(user=request.user))
        except AccountNotActive as error:
            messages.warning(request, str(error))
            return redirect("account:dashboard")
        return view(request, *args, **kwargs)

    return kyc_required(wrapper)
