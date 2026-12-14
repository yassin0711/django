import logging
import mimetypes

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import PasswordChangeView
from django.core.exceptions import SuspiciousFileOperation
from django.core.files.storage import default_storage
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils import timezone

from account import onboarding, pins
from account.decorators import kyc_required
from account.forms import KYCForm
from account.models import KYC, Account
from core import activity
from core.models import CreditCard, Notification


logger = logging.getLogger(__name__)


@kyc_required
def AccountView(request):
    account = Account.objects.get(user=request.user)
    context = {
        "kyc": KYC.objects.get(user=request.user),
        "account": account,
        "pin_blocked": account.failed_pin_attempts >= pins.MAX_PIN_ATTEMPTS,
        "max_pin_attempts": pins.MAX_PIN_ATTEMPTS,
    }
    return render(request, "account/account.html", context)


@login_required
def kyc_registration(request):
    account = Account.objects.get(user=request.user)
    kyc = KYC.objects.filter(user=request.user).first()

    if request.method == "POST":
        form = KYCForm(request.POST, request.FILES, instance=kyc)
        if form.is_valid():
            saved = form.save(commit=False)
            saved.user = request.user
            saved.account = account
            saved.save()
            account = onboarding.identity_submitted(account, first_time=kyc is None)
            if kyc:
                messages.success(request, "Your details were updated.")
                return redirect("account:account")
            if account.account_status == "active":
                messages.success(request, "Your identity is confirmed. Your account is ready.")
            else:
                messages.success(request, "Thank you. We are now checking your identity.")
            return redirect("account:dashboard")
    else:
        form = KYCForm(
            instance=kyc,
            initial=None if kyc else {"full_name": request.user.username, "country": "Tunisia"},
        )
    context = {
        "account": account,
        "form": form,
        "kyc": kyc,
    }
    return render(request, "account/kyc-form.html", context)


@login_required
def new_pin(request):
    if request.method == "POST":
        try:
            pins.send_new_pin(request.user)
        except pins.NewPinTooSoon as error:
            messages.warning(request, str(error))
        except OSError:  # includes smtplib.SMTPException
            logger.exception("Could not send transfer PIN for user id %s", request.user.pk)
            messages.error(
                request,
                "The email could not be sent. Your PIN was not changed. Try again later.",
            )
        else:
            messages.success(request, "We sent a new transfer PIN to your email address.")
    return redirect("account:account")


class ChangePasswordView(PasswordChangeView):
    """Changing the password also signs the user out of every other device."""

    template_name = "account/password.html"
    success_url = reverse_lazy("account:account")

    def form_valid(self, form):
        response = super().form_valid(form)
        Notification.objects.create(user=self.request.user, kind="password_changed")
        messages.success(
            self.request, "Your password was changed. Your other devices were signed out."
        )
        return response


@kyc_required
def dashboard(request):
    cards = list(CreditCard.objects.filter(user=request.user).order_by("-card_status", "-id"))
    on_cards = sum(card.amount for card in cards)
    account = Account.objects.get(user=request.user)
    chart = activity.monthly_totals(request.user)
    context = {
        "account": account,
        "cards": cards,
        # The last one is drawn in front: the newest card that is not blocked.
        "stacked_cards": cards[:3][::-1],
        "on_cards": on_cards,
        "total": account.account_balance + on_cards,
        "recent": activity.load(request.user, activity.feed(request.user)[:6]),
        "people": activity.recent_people(request.user, limit=5),
        "chart": chart,
        "this_month": chart["months"][-1],
        "last_month": chart["months"][-2],
        "hour": timezone.localtime().hour,
    }
    return render(request, "account/dashboard.html", context)


@login_required
def media(request, path):
    """Serve an uploaded file to the people who may see it.

    A profile photo is shown to other customers. An identity document or a
    signature is only for its owner and the staff.
    """
    owner = Q(user=request.user)
    if request.user.is_staff:
        owner = Q()
    allowed = KYC.objects.filter(
        Q(image=path) | (Q(identity_image=path) | Q(signature=path)) & owner
    )
    if not allowed.exists():
        raise Http404
    try:
        file = default_storage.open(path)
    except (OSError, SuspiciousFileOperation):
        raise Http404 from None
    response = FileResponse(
        file, content_type=mimetypes.guess_type(path)[0] or "application/octet-stream"
    )
    response["Cache-Control"] = "private, max-age=3600"
    return response
