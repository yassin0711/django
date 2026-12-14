import csv

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import urlencode
from django.views.decorators.http import require_POST

from account.decorators import active_required, kyc_required
from account.models import Account
from core import activity, services
from core.forms import ActivitySearchForm
from core.models import Transaction
from core.templatetags.kalesny import describe, describe_operation, display_name

FILTERS = (
    ("", "All"),
    ("sent", "Sent"),
    ("received", "Received"),
    ("requests", "Requests"),
    ("cards", "Cards"),
)


def _search(request):
    """The feed described by the query string, and what the page needs to show it."""
    show = request.GET.get("show", "")
    if show not in dict(FILTERS):
        show = ""
    form = ActivitySearchForm(request.GET)
    form.is_valid()
    criteria = {
        "search": form.cleaned_data.get("q", "").strip(),
        "start": form.cleaned_data.get("start"),
        "end": form.cleaned_data.get("end"),
    }
    active = {
        name: value
        for name, value in (
            ("q", criteria["search"]), ("start", criteria["start"]), ("end", criteria["end"]),
        )
        if value
    }
    return activity.feed(request.user, show, **criteria), show, form, active


@kyc_required
def transaction_list(request):
    feed, show, form, active = _search(request)
    page = Paginator(feed, 15).get_page(request.GET.get("page"))
    context = {
        "filters": FILTERS,
        "show": show,
        "form": form,
        "searching": bool(active),
        "search_query": urlencode(active),
        "page_query": urlencode({**({"show": show} if show else {}), **active}),
        "page": page,
        "items": activity.load(request.user, page.object_list),
    }
    return render(request, "transaction/transaction-list.html", context)


@kyc_required
def statement(request):
    """The same list as a CSV file."""
    feed, *_ = _search(request)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="kalesny-pay-{timezone.localdate():%Y-%m-%d}.csv"'
    )
    response.write("﻿")  # so that Excel reads the accents correctly
    writer = csv.writer(response)
    writer.writerow([
        "Date", "Type", "With", "Description", "Status",
        "Amount (DT)", "Money in (DT)", "Money out (DT)", "Reference",
    ])
    for item in activity.load(request.user, feed):
        found = item["object"]
        if item["source"] == "transaction":
            view = describe(found, request.user)
            who, what, reference = view["title"], found.payment_description, found.transaction_id
        else:
            view = describe_operation(found)
            who, what, reference = view["title"], found.card_label, found.reference
        counted = view["moved"] and not view.get("internal")
        writer.writerow([_cell(value) for value in (
            timezone.localtime(item["date"]).strftime("%Y-%m-%d %H:%M"),
            view["label"], who, what or "", view["status"], found.amount,
            found.amount if counted and not view["outgoing"] else "",
            found.amount if counted and view["outgoing"] else "",
            reference,
        )])
    return response


def _cell(value):
    """A spreadsheet runs a cell that starts like a formula: make it plain text."""
    text = str(value)
    return f"'{text}" if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


@login_required
def transaction_detail(request, transaction_id):
    transaction = get_object_or_404(
        Transaction,
        Q(sender=request.user)
        | Q(recipient=request.user) & ~Q(status__in=activity.DRAFT_STATUSES),
        transaction_id=transaction_id,
    )
    return render(
        request, "transaction/transaction-detail.html", {"transaction": transaction}
    )


@active_required
def deposit(request):
    """Add simulated money to the account (demo mode only)."""
    if request.method == "POST":
        try:
            services.deposit(request.user, request.POST.get("amount"))
        except services.PaymentError as error:
            messages.warning(request, str(error))
        else:
            messages.success(request, "The simulated money is in your account.")
            return redirect("account:dashboard")
    context = {
        "account": Account.objects.get(user=request.user),
        "maximum": services.MAX_DEPOSIT,
        "amount": request.POST.get("amount", ""),
    }
    return render(request, "core/deposit.html", context)


@require_POST
@login_required
def cancel_transfer(request, transaction_id):
    try:
        services.cancel_transfer(request.user, transaction_id)
    except services.PaymentError as error:
        messages.warning(request, str(error))
    else:
        messages.success(request, "The transfer was cancelled. No money moved.")
    return redirect("core:transactions")
