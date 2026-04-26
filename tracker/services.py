"""حسابات التقييم وتجميع المصاريف للتصنيفات الهرمية."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db.models import Q, Sum

from .models import Category, Expense, MonthlyIncomeLine


def category_is_leaf(cat: Category) -> bool:
    return not Category.objects.filter(parent=cat).exists()


def leaf_category_ids_under(cat: Category) -> list[int]:
    """كل التصنيفات النهائية (أوراق) تحت هذا العقد — يشمل `cat` إن كان ورقة."""
    children = list(Category.objects.filter(parent=cat))
    if not children:
        return [cat.id]
    out: list[int] = []
    for ch in children:
        out.extend(leaf_category_ids_under(ch))
    return out


def category_path_label(cat: Category) -> str:
    parts: list[str] = []
    cur: Category | None = cat
    while cur is not None:
        parts.append(cur.name)
        cur = cur.parent
    return " › ".join(reversed(parts))


def root_category(cat: Category) -> Category:
    cur = cat
    while cur.parent_id:
        cur = cur.parent
    return cur


def aggregate_spent_by_category_id(user, start, end) -> dict[int, Decimal]:
    rows = (
        Expense.objects.filter(user=user, date__gte=start, date__lte=end)
        .values("category_id")
        .annotate(s=Sum("amount"))
    )
    return {row["category_id"]: row["s"] or Decimal("0") for row in rows}


def spent_for_category_node(spent_map: dict[int, Decimal], cat: Category) -> Decimal:
    total = Decimal("0")
    for lid in leaf_category_ids_under(cat):
        total += spent_map.get(lid, Decimal("0"))
    return total


def in_range(
    value: Decimal,
    rmin: Decimal | None,
    rmax: Decimal | None,
) -> bool | None:
    """True ضمن النطاق، False خارج، None إن لم يُعرّف نطاق."""
    if rmin is None and rmax is None:
        return None
    if rmin is not None and value < rmin:
        return False
    if rmax is not None and value > rmax:
        return False
    return True


def evaluate_month(
    *,
    total_income: Decimal,
    total_spent: Decimal,
    spending_min: Decimal | None,
    spending_max: Decimal | None,
    savings_min: Decimal | None,
    savings_max: Decimal | None,
) -> dict:
    """تقييم تلقائي + درجة 0–100 ونجوم 1–5."""
    net_savings = total_income - total_spent

    spend_ok = in_range(total_spent, spending_min, spending_max)
    save_ok = in_range(net_savings, savings_min, savings_max)

    items: list[dict] = []

    if spend_ok is None:
        items.append({"key": "spend", "ok": True, "text": "لم تُحدَّد حدود للصرف هذا الشهر.", "neutral": True})
    elif spend_ok:
        items.append({"key": "spend", "ok": True, "text": "الإنفاق ضمن النطاق الذي خططت له.", "neutral": False})
    else:
        items.append({"key": "spend", "ok": False, "text": "الإنفاق خارج نطاق الصرف المحدد.", "neutral": False})

    if save_ok is None:
        items.append({"key": "save", "ok": True, "text": "لم تُحدَّد أهداف ادخار للشهر.", "neutral": True})
    elif save_ok:
        items.append(
            {
                "key": "save",
                "ok": True,
                "text": f"صافي الادخار ({net_savings:.2f} ج.م) ضمن النطاق.",
                "neutral": False,
            }
        )
    else:
        items.append(
            {
                "key": "save",
                "ok": False,
                "text": f"صافي الادخار ({net_savings:.2f} ج.م) خارج النطاق المطلوب.",
                "neutral": False,
            }
        )

    overspent_income = total_income > 0 and total_spent > total_income
    if overspent_income:
        items.append(
            {
                "key": "over",
                "ok": False,
                "text": "أنفقت أكثر من إجمالي مدخلات الشهر.",
                "neutral": False,
            }
        )

    score = 50
    if spend_ok is True:
        score += 22
    elif spend_ok is False:
        score -= 18
    if save_ok is True:
        score += 22
    elif save_ok is False:
        score -= 18
    if overspent_income:
        score -= 15

    score = max(0, min(100, score))

    if score >= 86:
        stars = 5
        label = "ممتاز"
    elif score >= 71:
        stars = 4
        label = "جيد جداً"
    elif score >= 56:
        stars = 3
        label = "جيد"
    elif score >= 41:
        stars = 2
        label = "يحتاج انتباه"
    else:
        stars = 1
        label = "يبدأ من جديد"

    return {
        "score": score,
        "stars": stars,
        "label": label,
        "net_savings": net_savings,
        "items": items,
        "spend_ok": spend_ok,
        "save_ok": save_ok,
        "overspent_income": overspent_income,
    }


def opening_balance_before_month(user, sel_year: int, sel_month: int, balance_now: Decimal) -> Decimal:
    """
    تقدير الرصيد قبل أول يوم من الشهر المختار، انطلاقاً من الرصيد الحالي في التطبيق:
    يُعاد إضافة كل مصروف مسجّل من ذلك اليوم حتى اليوم، ويُخصم كل مدخل شهري
    من ذلك الشهر فصاعداً (لأن الأثر على الرصيد كان العكس عند التسجيل).
    """
    sel_start = date(sel_year, sel_month, 1)
    exp_after = Expense.objects.filter(user=user, date__gte=sel_start).aggregate(t=Sum("amount"))["t"] or Decimal(
        "0"
    )
    income_after = (
        MonthlyIncomeLine.objects.filter(user=user)
        .filter(Q(year__gt=sel_year) | Q(year=sel_year, month__gte=sel_month))
        .aggregate(t=Sum("amount"))["t"]
        or Decimal("0")
    )
    return balance_now + exp_after - income_after
