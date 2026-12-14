"""A monthly amount for each category of card spending.

A budget only informs: it never refuses a payment, unlike the limit of a card.
"""
from decimal import Decimal

from django.contrib import messages
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from account.decorators import kyc_required
from core import activity
from core.forms import BudgetForm, NewBudgetForm
from core.merchants import CATEGORIES
from core.models import Budget


@kyc_required
def budget_list(request):
    spending = {
        row["key"]: row["amount"] for row in activity.spending_by_category(request.user, months=1)
    }
    budgets = list(Budget.objects.filter(user=request.user))
    for budget in budgets:
        budget.spent = spending.get(budget.category, Decimal(0))
        budget.left = budget.amount - budget.spent
        budget.over = -budget.left
        budget.percent = min(float(budget.spent / budget.amount * 100), 100)
    total = sum((budget.amount for budget in budgets), Decimal(0))
    spent = sum((budget.spent for budget in budgets), Decimal(0))
    context = {
        "budgets": budgets,
        "total": total,
        "spent": spent,
        "left": abs(total - spent),
        "over": spent > total,
        "can_add": len(budgets) < len(CATEGORIES),
    }
    return render(request, "budgets/budget-list.html", context)


@kyc_required
def new_budget(request):
    form = NewBudgetForm(request.POST or None, user=request.user)
    if not form.fields["category"].choices:
        messages.info(request, "Every category already has a budget.")
        return redirect("core:budgets")
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                form.save()
        except IntegrityError:
            pass  # Sent twice at the same moment: the budget is already there.
        messages.success(request, f"Your budget for {form.instance.get_category_display()} is ready.")
        return redirect("core:budgets")
    return render(request, "budgets/budget-form.html", {"form": form})


@kyc_required
def edit_budget(request, pk):
    budget = get_object_or_404(Budget, pk=pk, user=request.user)
    form = BudgetForm(request.POST or None, instance=budget)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "The budget was updated.")
        return redirect("core:budgets")
    return render(request, "budgets/budget-form.html", {"form": form, "budget": budget})


@require_POST
@kyc_required
def delete_budget(request, pk):
    get_object_or_404(Budget, pk=pk, user=request.user).delete()
    messages.success(request, "The budget was removed.")
    return redirect("core:budgets")
