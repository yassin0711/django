from django.shortcuts import render

from account.decorators import kyc_required
from core import activity

PERIODS = (3, 6, 12)
WIDTH, HEIGHT = 720, 220


@kyc_required
def insights(request):
    months = request.GET.get("months", "")
    months = int(months) if months in ("3", "6", "12") else 6
    totals = activity.monthly_totals(request.user, months)
    context = {
        "periods": PERIODS,
        "months": months,
        "chart": totals,
        "net": totals["total_in"] - totals["total_out"],
        "balance": _line(activity.balance_history(request.user, months)),
        "categories": activity.spending_by_category(request.user, months),
        "people": activity.most_paid_people(request.user, months),
    }
    return render(request, "core/insights.html", context)


def _line(history):
    """Coordinates of the balance line in a WIDTH x HEIGHT drawing."""
    highest = max(balance for _, balance in history)
    lowest = min(min(balance for _, balance in history), 0)
    spread = (highest - lowest) or 1
    last = max(len(history) - 1, 1)
    points = [
        {
            "x": round(index / last * WIDTH, 1),
            "y": round(float((highest - balance) / spread) * HEIGHT, 1),
            "day": day,
            "balance": balance,
        }
        for index, (day, balance) in enumerate(history)
    ]
    path = " ".join(f"{point['x']},{point['y']}" for point in points)
    months = [point for point in points if point["day"].day == 1]
    return {
        "width": WIDTH,
        "height": HEIGHT,
        "path": path,
        "highest": highest,
        "has_history": any(balance != history[0][1] for _, balance in history),
        "points": [
            [point["x"], point["y"], point["day"].strftime("%d %b %Y").lstrip("0"), str(point["balance"])]
            for point in points
        ],
        "months": [{**point, "percent": point["x"] / WIDTH * 100} for point in months],
        "last": points[-1],
        "start": points[0],
    }
