"""The messages a customer sent to the team. They can change until we handle them."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from core.forms import SupportMessageForm
from core.models import ContactMessage
from core.templatetags.kalesny import display_name
from core.throttle import too_many

TOO_LATE = "This message cannot change any more: the team has handled it, or it was deleted."


def _waiting(request, pk):
    return ContactMessage.objects.filter(pk=pk, user=request.user, handled=False)


@login_required
def message_list(request):
    sent = ContactMessage.objects.filter(user=request.user).order_by("-date", "-id")
    page = Paginator(sent, 10).get_page(request.GET.get("page"))
    return render(request, "support/message-list.html", {"page": page})


@login_required
def new_message(request):
    form = SupportMessageForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        # The same counter as the form of the help page.
        if too_many("contact", request.META.get("REMOTE_ADDR"), limit=5, seconds=3600):
            form.add_error(None, "You have sent several messages already. Try again in an hour.")
        else:
            form.instance.user = request.user
            form.instance.name = display_name(request.user)[:100]
            form.instance.email = request.user.email
            form.save()
            messages.success(request, "Your message was sent. We will answer by email.")
            return redirect("core:support")
    return render(request, "support/message-form.html", {"form": form})


@login_required
def edit_message(request, pk):
    message = _waiting(request, pk).first()
    if message is None:
        messages.warning(request, TOO_LATE)
        return redirect("core:support")
    form = SupportMessageForm(request.POST or None, instance=message)
    if request.method == "POST" and form.is_valid():
        # Asked again: the team may have handled it in the meantime.
        if _waiting(request, pk).update(message=form.cleaned_data["message"]):
            messages.success(request, "Your message was updated.")
        else:
            messages.warning(request, TOO_LATE)
        return redirect("core:support")
    return render(request, "support/message-form.html", {"form": form, "message": message})


@require_POST
@login_required
def delete_message(request, pk):
    deleted, _ = _waiting(request, pk).delete()
    if deleted:
        messages.success(request, "Your message was deleted.")
    else:
        messages.warning(request, TOO_LATE)
    return redirect("core:support")
