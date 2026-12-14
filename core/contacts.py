"""The people a customer saved, to pay them without typing their number again."""
from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from account.decorators import kyc_required
from core.forms import ContactSettingsForm, NewContactForm
from core.models import SavedContact


def _contact(request, pk):
    return get_object_or_404(
        SavedContact.objects.select_related("account__user__kyc"), pk=pk, user=request.user
    )


@kyc_required
def contact_list(request):
    query = request.GET.get("q", "").strip()[:100]
    contacts = SavedContact.objects.filter(user=request.user).select_related("account__user__kyc")
    if query:
        contacts = contacts.filter(
            Q(nickname__icontains=query)
            | Q(note__icontains=query)
            | Q(account__user__kyc__full_name__icontains=query)
            | Q(account__account_number__contains="".join(query.split()))
        )
    return render(request, "contacts/contact-list.html", {"contacts": contacts, "query": query})


@kyc_required
def new_contact(request):
    form = NewContactForm(
        request.POST or None,
        user=request.user,
        initial={"account_number": request.GET.get("account", "")[:40]},
    )
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                form.save()
        except IntegrityError:
            pass  # Sent twice at the same moment: the contact is already there.
        messages.success(request, f"{form.instance.title} is in your contacts.")
        return redirect("core:contacts")
    return render(request, "contacts/contact-form.html", {"form": form})


@kyc_required
def edit_contact(request, pk):
    contact = _contact(request, pk)
    form = ContactSettingsForm(request.POST or None, instance=contact)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "The contact was updated.")
        return redirect("core:contacts")
    return render(request, "contacts/contact-form.html", {"form": form, "contact": contact})


@require_POST
@kyc_required
def delete_contact(request, pk):
    _contact(request, pk).delete()
    messages.success(request, "The contact was removed.")
    return redirect("core:contacts")
