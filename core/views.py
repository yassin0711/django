from django.contrib import messages
from django.http import HttpResponseServerError
from django.shortcuts import redirect, render
from django.template.loader import render_to_string

from core.forms import ContactForm
from core.throttle import too_many


def index(request):
    return render(request, "core/index.html")


def about(request):
    return render(request, "core/about.html")


def help_page(request):
    """Questions and answers, and a form to write to the team."""
    user = request.user if request.user.is_authenticated else None
    if request.method == "POST":
        form = ContactForm(request.POST)
        if form.is_valid():
            if too_many("contact", request.META.get("REMOTE_ADDR"), limit=5, seconds=3600):
                form.add_error(None, "You have sent several messages already. Try again in an hour.")
            else:
                form.instance.user = user
                form.save()
                messages.success(request, "Your message was sent. We will answer by email.")
                return redirect("core:help")
    else:
        kyc = getattr(user, "kyc", None)
        form = ContactForm(
            initial={"name": kyc.full_name if kyc else user.username, "email": user.email}
            if user
            else None
        )
    return render(request, "core/help.html", {"form": form})


def not_found(request, exception=None):
    return render(request, "errors/404.html", status=404)


def forbidden(request, exception=None):
    return render(request, "errors/403.html", status=403)


def csrf_failure(request, reason=""):
    return render(request, "errors/csrf.html", status=403)


def server_error(request):
    # Without the context processors: the database may be the cause of the error.
    return HttpResponseServerError(render_to_string("errors/500.html"))
