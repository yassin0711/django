import logging
import smtplib

from django.conf import settings
from django.core import signing
from django.core.mail import send_mail
from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.views import PasswordResetConfirmView, PasswordResetView
from django.contrib import messages
from django.urls import reverse, reverse_lazy
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from account.models import Account
from account.pins import send_new_pin
from core.models import Notification
from core.throttle import reset, too_many
from user_auths.models import CustomUser
from user_auths.forms import CustomUserRegistrationForm, SignInForm


EMAIL_VERIFICATION_SALT = "user_auths.verify_email"
EMAIL_VERIFICATION_MAX_AGE = 60 * 60 * 24
# Proves that the password of an account waiting for its email was just entered.
RESEND_SALT = "user_auths.resend_verification"
RESEND_MAX_AGE = 60 * 60
MAX_SIGN_IN_ATTEMPTS = 8
SIGN_IN_WAIT = 15 * 60

logger = logging.getLogger(__name__)


def _send_verification_email(request, user):
    token = signing.dumps(
        {"user_id": user.pk, "email": user.email},
        salt=EMAIL_VERIFICATION_SALT,
    )
    verification_url = request.build_absolute_uri(
        reverse("user_auths:verify-email", kwargs={"token": token})
    )
    send_mail(
        subject="Verify your Kalesny Pay email address",
        message=(
            f"Hello {user.username},\n\n"
            "Confirm your email address to activate your Kalesny Pay account:\n"
            f"{verification_url}\n\n"
            "This link expires in 24 hours."
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[user.email],
        fail_silently=False,
    )


def RegisterView(request):
    if request.user.is_authenticated:
        return redirect("account:dashboard")

    if request.method == "POST":
        form = CustomUserRegistrationForm(request.POST)
        if form.is_valid():
            new_user = form.save(commit=False)
            new_user.is_active = False
            new_user.save()

            try:
                _send_verification_email(request, new_user)
            except (OSError, smtplib.SMTPException):
                logger.exception(
                    "Could not send email verification for user id %s",
                    new_user.pk,
                )
                messages.error(
                    request,
                    "Your account is pending verification, but the email could not "
                    "be sent. Correct the email settings and submit the same "
                    "registration details again to resend the link.",
                )
                return redirect("user_auths:sign-up")
            messages.success(
                request,
                "Your account was created. Check your email to activate it.",
            )
            return redirect("user_auths:sign-in")

        if set(form.errors) == {"email"}:
            # A refused field is not in cleaned_data, hence form.data.
            pending_user = CustomUser.objects.filter(
                email__iexact=form.data.get("email", "").strip(),
                is_active=False,
                last_login=None,
            ).first()
            password = form.data.get("password1")
            if (
                pending_user
                and pending_user.username == form.cleaned_data.get("username")
                and password
                and password == form.data.get("password2")
                and pending_user.check_password(password)
            ):
                try:
                    _send_verification_email(request, pending_user)
                except (OSError, smtplib.SMTPException):
                    logger.exception(
                        "Could not resend email verification for user id %s",
                        pending_user.pk,
                    )
                    messages.error(
                        request,
                        "The verification email could not be sent. Check the email "
                        "settings and try again.",
                    )
                    return redirect("user_auths:sign-up")
                messages.success(
                    request,
                    "We sent a new verification link. Check your email.",
                )
                return redirect("user_auths:sign-in")
    else:
        form = CustomUserRegistrationForm()

    context = {
        "signup_form": form
    }
    return render(request, "user_auths/sign-up.html", context)


def VerifyEmailView(request, token):
    try:
        payload = signing.loads(
            token,
            salt=EMAIL_VERIFICATION_SALT,
            max_age=EMAIL_VERIFICATION_MAX_AGE,
        )
    except signing.SignatureExpired:
        messages.error(request, "This verification link has expired.")
        return redirect("user_auths:sign-in")
    except signing.BadSignature:
        messages.error(request, "This verification link is invalid.")
        return redirect("user_auths:sign-in")

    try:
        user = CustomUser.objects.get(
            pk=payload["user_id"],
            email=payload["email"],
        )
    except (CustomUser.DoesNotExist, KeyError, TypeError):
        messages.error(request, "This verification link is invalid.")
        return redirect("user_auths:sign-in")

    if user.is_active:
        messages.info(request, "This email address has already been verified.")
    else:
        try:
            user.account
        except Account.DoesNotExist:
            logger.exception(
                "Account is missing for user id %s during email verification",
                user.pk,
            )
            messages.error(
                request,
                "The account could not be activated. Please contact support.",
            )
            return redirect("user_auths:sign-in")

        try:
            send_new_pin(user, enforce_cooldown=False)
        except (OSError, smtplib.SMTPException):
            logger.exception(
                "Could not send transfer PIN for user id %s",
                user.pk,
            )
            messages.error(
                request,
                "Your PIN email could not be sent. The account remains inactive. "
                "Please try the verification link again after correcting the "
                "email settings.",
            )
            return redirect("user_auths:sign-in")

        user.is_active = True
        user.save(update_fields=["is_active"])
        messages.success(
            request,
            "Your email address is verified. We sent your transfer PIN; you can "
            "now sign in.",
        )
    return redirect("user_auths:sign-in")


def LoginView(request):
    next_url = request.POST.get("next") or request.GET.get("next", "")
    if not url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        next_url = ""
    if request.user.is_authenticated:
        return redirect(next_url or "account:dashboard")

    form = SignInForm(request.POST or None)
    resend_token = ""
    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"]
        password = form.cleaned_data["password"]
        identity = (email.lower(), request.META.get("REMOTE_ADDR"))
        if too_many("sign-in", identity, MAX_SIGN_IN_ATTEMPTS, SIGN_IN_WAIT):
            form.add_error(None, "Too many attempts. Wait 15 minutes, or reset your password.")
        else:
            known = CustomUser.objects.filter(email__iexact=email).first()
            user = authenticate(request, email=known.email if known else email, password=password)
            if user is not None:
                reset("sign-in", identity)
                login(request, user)
                if not form.cleaned_data["remember"]:
                    request.session.set_expiry(0)  # until the browser is closed
                return redirect(next_url or "account:dashboard")
            if _is_waiting_for_verification(known) and known.check_password(password):
                resend_token = signing.dumps(known.pk, salt=RESEND_SALT)
            else:
                # The same message in every case: do not reveal who has an account.
                form.add_error(None, "The email or the password is incorrect.")

    context = {"form": form, "next": next_url, "resend_token": resend_token}
    return render(request, "user_auths/sign-in.html", context)


def _is_waiting_for_verification(user):
    # Somebody an administrator deactivated has usually signed in before.
    return user is not None and not user.is_active and user.last_login is None


@require_POST
def ResendVerificationView(request):
    try:
        pk = signing.loads(
            request.POST.get("token", ""), salt=RESEND_SALT, max_age=RESEND_MAX_AGE
        )
    except signing.BadSignature:
        messages.error(request, "Enter your email and password again.")
        return redirect("user_auths:sign-in")
    user = CustomUser.objects.filter(pk=pk).first()
    if _is_waiting_for_verification(user):
        if too_many("resend", pk, limit=3, seconds=3600):
            messages.warning(request, "We already sent several links. Check your inbox and your spam.")
            return redirect("user_auths:sign-in")
        try:
            _send_verification_email(request, user)
        except OSError:  # includes smtplib.SMTPException
            logger.exception("Could not resend email verification for user id %s", pk)
            messages.error(request, "The email could not be sent. Try again later.")
            return redirect("user_auths:sign-in")
    messages.success(request, "We sent a new verification link. Check your email.")
    return redirect("user_auths:sign-in")


def LogoutView(request):
    # With a link, any other site could sign the visitor out.
    if request.method != "POST":
        if not request.user.is_authenticated:
            return redirect("user_auths:sign-in")
        return render(request, "user_auths/sign-out.html")
    logout(request)
    messages.success(request, "You are signed out.")
    return redirect("user_auths:sign-in")


class ForgotPasswordView(PasswordResetView):
    template_name = "user_auths/password-reset.html"
    subject_template_name = "user_auths/password-reset-subject.txt"
    email_template_name = "user_auths/password-reset-email.txt"
    success_url = reverse_lazy("user_auths:sign-in")

    def form_valid(self, form):
        if too_many("password-reset", self.request.META.get("REMOTE_ADDR"), 5, 3600):
            form.add_error(None, "Too many requests. Try again in an hour.")
            return self.form_invalid(form)
        response = super().form_valid(form)
        messages.success(
            self.request,
            "If an account uses this address, we sent it a link to choose a new password.",
        )
        return response


class NewPasswordView(PasswordResetConfirmView):
    template_name = "user_auths/password-reset-confirm.html"
    success_url = reverse_lazy("user_auths:sign-in")

    def form_valid(self, form):
        response = super().form_valid(form)
        Notification.objects.create(user=self.user, kind="password_changed")
        messages.success(self.request, "Your password was changed. You can sign in.")
        return response
