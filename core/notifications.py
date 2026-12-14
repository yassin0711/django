from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from core.models import Notification


@login_required
def notification_list(request):
    notifications = Notification.objects.filter(user=request.user).select_related(
        "transaction__sender__kyc", "transaction__recipient__kyc"
    )
    page = Paginator(notifications, 15).get_page(request.GET.get("page"))
    return render(request, "core/notifications.html", {"page": page})


@require_POST
@login_required
def open_notification(request, pk):
    notification = get_object_or_404(Notification, pk=pk, user=request.user)
    Notification.objects.filter(pk=pk).update(read=True)
    if notification.transaction:
        return redirect("core:transaction-detail", notification.transaction.transaction_id)
    if notification.kind == "account_active":
        return redirect("account:dashboard")
    return redirect("account:account")


@require_POST
@login_required
def mark_all_read(request):
    Notification.objects.filter(user=request.user, read=False).update(read=True)
    return redirect("core:notifications")


@require_POST
@login_required
def delete_notification(request, pk):
    get_object_or_404(Notification, pk=pk, user=request.user).delete()
    messages.success(request, "The notification was deleted.")
    return redirect("core:notifications")


@require_POST
@login_required
def delete_read(request):
    Notification.objects.filter(user=request.user, read=True).delete()
    messages.success(request, "Your read notifications were deleted.")
    return redirect("core:notifications")
