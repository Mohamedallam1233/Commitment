import calendar
import json
from collections import defaultdict
from datetime import date
from decimal import Decimal

from django import forms as django_forms
from django.contrib import messages
from django.db import IntegrityError
from django.db.models import Count, Prefetch, Sum
from django.db.models.deletion import ProtectedError
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from .forms import (
    CategoryForm,
    ExpenseForm,
    IncomeLineForm,
    MonthlyBudgetForm,
    MonthlyPlanForm,
    StyledLoginForm,
    UserProfileBalanceForm,
    UserRegistrationForm,
)
from .models import Category, Expense, MonthlyBudget, MonthlyIncomeLine, MonthlyPlan, UserProfile
from .services import (
    aggregate_spent_by_category_id,
    category_path_label,
    evaluate_month,
    opening_balance_before_month,
    root_category,
    spent_for_category_node,
)

AR_MONTHS = (
    "",
    "يناير",
    "فبراير",
    "مارس",
    "أبريل",
    "مايو",
    "يونيو",
    "يوليو",
    "أغسطس",
    "سبتمبر",
    "أكتوبر",
    "نوفمبر",
    "ديسمبر",
)


def add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    month += delta
    while month > 12:
        month -= 12
        year += 1
    while month < 1:
        month += 12
        year -= 1
    return year, month


def year_dropdown_choices(center_year: int) -> list[int]:
    return list(range(center_year - 5, center_year + 4))


def parse_year_month(request) -> tuple[int, int]:
    today = timezone.localdate()
    try:
        year = int(request.GET.get("year", today.year))
        month = int(request.GET.get("month", today.month))
    except (TypeError, ValueError):
        year, month = today.year, today.month
    month = max(1, min(12, month))
    if year < 2000 or year > 2100:
        year = today.year
    return year, month


def month_date_range(year: int, month: int) -> tuple[date, date]:
    last = calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last)


def hide_monthly_plan_period_fields(form) -> None:
    form.fields["year"].widget = django_forms.HiddenInput()
    form.fields["month"].widget = django_forms.HiddenInput()


def default_expense_date(year: int, month: int) -> date:
    today = timezone.localdate()
    last = calendar.monthrange(year, month)[1]
    if today.year == year and today.month == month:
        return date(year, month, min(today.day, last))
    return date(year, month, 1)


def register_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    if request.method == "POST":
        form = UserRegistrationForm(request.POST)
        if form.is_valid():
            try:
                u = User.objects.create_user(
                    username=form.cleaned_data["username"],
                    password=form.cleaned_data["password1"],
                )
            except IntegrityError:
                messages.error(request, "اسم المستخدم مستخدم بالفعل.")
            else:
                UserProfile.objects.get_or_create(user=u, defaults={"current_balance": Decimal("0")})
                defaults = [
                    ("طعام", "#22c55e"),
                    ("مواصلات", "#3b82f6"),
                    ("فواتير واشتراكات", "#f59e0b"),
                    ("ترفيه", "#a855f7"),
                ]
                for name, color in defaults:
                    Category.objects.get_or_create(
                        user=u, name=name, parent=None, defaults={"color": color}
                    )
                login(request, u)
                messages.success(request, "تم إنشاء الحساب وتسجيل الدخول.")
                return redirect("dashboard")
    else:
        form = UserRegistrationForm()
    return render(request, "registration/register.html", {"form": form})


def login_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    if request.method == "POST":
        form = StyledLoginForm(request, data=request.POST)
        if form.is_valid():
            login(request, form.get_user())
            next_url = request.GET.get("next") or reverse("dashboard")
            return HttpResponseRedirect(next_url)
    else:
        form = StyledLoginForm()
    return render(request, "registration/login.html", {"form": form})


@login_required
def dashboard(request):
    UserProfile.objects.get_or_create(user=request.user, defaults={"current_balance": Decimal("0")})
    profile = request.user.profile

    year, month = parse_year_month(request)
    start, end = month_date_range(year, month)

    if request.method == "POST" and request.POST.get("action") == "balance":
        bal_form = UserProfileBalanceForm(request.POST, instance=profile)
        if bal_form.is_valid():
            bal_form.save()
            messages.success(request, "تم تحديث الرصيد.")
            return redirect(f"{reverse('dashboard')}?year={year}&month={month}")

    expenses = Expense.objects.filter(user=request.user, date__gte=start, date__lte=end).select_related(
        "category"
    )

    total_spent = expenses.aggregate(t=Sum("amount"))["t"] or Decimal("0")

    spent_map = aggregate_spent_by_category_id(request.user, start, end)

    cat_ids = list(spent_map.keys())
    cats_by_id = {c.id: c for c in Category.objects.filter(user=request.user, id__in=cat_ids)}

    by_cat_rows = []
    for cid, s in sorted(spent_map.items(), key=lambda x: x[1], reverse=True):
        c = cats_by_id.get(cid)
        if not c:
            continue
        by_cat_rows.append(
            {
                "path": category_path_label(c),
                "name": c.name,
                "color": c.color or "#94a3b8",
                "s": s,
            }
        )

    chart_labels = [r["path"] for r in by_cat_rows]
    chart_data = [float(r["s"]) for r in by_cat_rows]
    chart_colors = [r["color"] for r in by_cat_rows]

    root_agg: dict = defaultdict(lambda: {"total": Decimal("0"), "color": "#6366f1", "name": ""})
    for cid, s in spent_map.items():
        c = cats_by_id.get(cid)
        if not c:
            continue
        root = root_category(c)
        root_agg[root.id]["total"] += s
        root_agg[root.id]["color"] = root.color
        root_agg[root.id]["name"] = root.name

    root_chart_labels = [root_agg[k]["name"] for k in sorted(root_agg.keys(), key=lambda x: root_agg[x]["total"], reverse=True)]
    root_chart_data = [float(root_agg[k]["total"]) for k in sorted(root_agg.keys(), key=lambda x: root_agg[x]["total"], reverse=True)]
    root_chart_colors = [root_agg[k]["color"] for k in sorted(root_agg.keys(), key=lambda x: root_agg[x]["total"], reverse=True)]

    income_lines = MonthlyIncomeLine.objects.filter(user=request.user, year=year, month=month)
    total_income = income_lines.aggregate(t=Sum("amount"))["t"] or Decimal("0")

    plan = MonthlyPlan.objects.filter(user=request.user, year=year, month=month).first()

    evaluation = evaluate_month(
        total_income=total_income,
        total_spent=total_spent,
        spending_min=plan.spending_min if plan else None,
        spending_max=plan.spending_max if plan else None,
        savings_min=plan.savings_min if plan else None,
        savings_max=plan.savings_max if plan else None,
    )

    overall_budget = MonthlyBudget.objects.filter(
        user=request.user, year=year, month=month, category__isnull=True
    ).first()

    overall_limit = overall_budget.limit_amount if overall_budget else None
    overall_pct = None
    if overall_limit and overall_limit > 0:
        overall_pct = min(100.0, float(total_spent / overall_limit * 100))

    cat_budget_rows = []
    cat_budgets = MonthlyBudget.objects.filter(
        user=request.user, year=year, month=month, category__isnull=False
    ).select_related("category")

    for b in cat_budgets:
        spent = spent_for_category_node(spent_map, b.category)
        pct = None
        if b.limit_amount and b.limit_amount > 0:
            pct = min(100.0, float(spent / b.limit_amount * 100))
        cat_budget_rows.append(
            {
                "category": b.category,
                "path": category_path_label(b.category),
                "limit": b.limit_amount,
                "spent": spent,
                "pct": pct,
            }
        )

    prev_y, prev_m = add_months(year, month, -1)
    next_y, next_m = add_months(year, month, 1)

    months_for_select = [(i, AR_MONTHS[i]) for i in range(1, 13)]

    bal_form = UserProfileBalanceForm(instance=profile)

    spending_range_pct = None
    if plan and plan.spending_max and plan.spending_max > 0:
        spending_range_pct = min(130.0, float(total_spent / plan.spending_max * 100))

    opening_balance = opening_balance_before_month(request.user, year, month, profile.current_balance)
    closing_balance = opening_balance + total_income - total_spent
    today_d = timezone.localdate()
    is_selected_current_month = today_d.year == year and today_d.month == month

    context = {
        "year": year,
        "month": month,
        "month_name": AR_MONTHS[month],
        "years_options": year_dropdown_choices(year),
        "months_for_select": months_for_select,
        "profile": profile,
        "bal_form": bal_form,
        "total_spent": total_spent,
        "total_income": total_income,
        "income_lines": income_lines,
        "expense_count": expenses.count(),
        "by_category": by_cat_rows,
        "chart_labels_json": json.dumps(chart_labels, ensure_ascii=False),
        "chart_data_json": json.dumps(chart_data),
        "chart_colors_json": json.dumps(chart_colors),
        "root_labels_json": json.dumps(root_chart_labels, ensure_ascii=False),
        "root_data_json": json.dumps(root_chart_data),
        "root_colors_json": json.dumps(root_chart_colors),
        "has_root_chart": len(root_chart_labels) > 0,
        "overall_budget": overall_budget,
        "overall_pct": overall_pct,
        "cat_budget_rows": cat_budget_rows,
        "evaluation": evaluation,
        "month_plan": plan,
        "manual_rating": plan.manual_rating if plan else None,
        "spending_range_pct": spending_range_pct,
        "prev_y": prev_y,
        "prev_m": prev_m,
        "next_y": next_y,
        "next_m": next_m,
        "opening_balance": opening_balance,
        "closing_balance": closing_balance,
        "is_selected_current_month": is_selected_current_month,
    }
    return render(request, "tracker/dashboard.html", context)


@login_required
def month_plan(request):
    year, month = parse_year_month(request)
    plan, _ = MonthlyPlan.objects.get_or_create(user=request.user, year=year, month=month)
    income_lines = MonthlyIncomeLine.objects.filter(user=request.user, year=year, month=month).order_by("id")

    q = f"?year={year}&month={month}"

    plan_form = None
    income_form = IncomeLineForm()

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "plan":
            pf = MonthlyPlanForm(request.POST, instance=plan)
            hide_monthly_plan_period_fields(pf)
            if pf.is_valid():
                obj = pf.save(commit=False)
                obj.user = request.user
                obj.save()
                messages.success(request, "تم حفظ خطة الشهر والنطاقات.")
                return redirect(f"{reverse('month_plan')}{q}")
            plan_form = pf
        elif action == "income_add":
            income_form = IncomeLineForm(request.POST)
            if income_form.is_valid():
                line = income_form.save(commit=False)
                line.user = request.user
                line.year = year
                line.month = month
                line.save()
                messages.success(request, "تمت إضافة مدخل.")
                return redirect(f"{reverse('month_plan')}{q}")
        elif action == "income_delete":
            lid = request.POST.get("income_id")
            try:
                lid = int(lid)
            except (TypeError, ValueError):
                lid = None
            if lid:
                line = MonthlyIncomeLine.objects.filter(pk=lid, user=request.user).first()
                if line:
                    line.delete()
                    messages.success(request, "تم حذف المدخل.")
            return redirect(f"{reverse('month_plan')}{q}")

    if plan_form is None:
        plan_form = MonthlyPlanForm(instance=plan)
        hide_monthly_plan_period_fields(plan_form)

    prev_y, prev_m = add_months(year, month, -1)
    next_y, next_m = add_months(year, month, 1)

    return render(
        request,
        "tracker/month_plan.html",
        {
            "plan_form": plan_form,
            "income_form": income_form,
            "income_lines": income_lines,
            "year": year,
            "month": month,
            "month_name": AR_MONTHS[month],
            "years_options": year_dropdown_choices(year),
            "months_for_select": [(i, AR_MONTHS[i]) for i in range(1, 13)],
            "prev_y": prev_y,
            "prev_m": prev_m,
            "next_y": next_y,
            "next_m": next_m,
        },
    )


@login_required
def expense_list(request):
    year, month = parse_year_month(request)
    start, end = month_date_range(year, month)
    expenses = Expense.objects.filter(user=request.user, date__gte=start, date__lte=end).select_related(
        "category"
    )
    prev_y, prev_m = add_months(year, month, -1)
    next_y, next_m = add_months(year, month, 1)

    expense_rows = [{"expense": e, "path": category_path_label(e.category)} for e in expenses]

    return render(
        request,
        "tracker/expense_list.html",
        {
            "expense_rows": expense_rows,
            "year": year,
            "month": month,
            "month_name": AR_MONTHS[month],
            "years_options": year_dropdown_choices(year),
            "months_for_select": [(i, AR_MONTHS[i]) for i in range(1, 13)],
            "prev_y": prev_y,
            "prev_m": prev_m,
            "next_y": next_y,
            "next_m": next_m,
        },
    )


@login_required
def expense_create(request):
    year, month = parse_year_month(request)
    initial = {"date": default_expense_date(year, month)}
    if request.method == "POST":
        form = ExpenseForm(request.POST, user=request.user)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.user = request.user
            if obj.category.user_id != request.user.id:
                messages.error(request, "تصنيف غير صالح.")
                return redirect("expense_create")
            obj.save()
            messages.success(request, "تم حفظ المصروف.")
            return redirect(f"{reverse('expense_list')}?year={obj.date.year}&month={obj.date.month}")
    else:
        form = ExpenseForm(initial=initial, user=request.user)
    no_leaf = (
        not Category.objects.filter(user=request.user)
        .annotate(_ch=Count("children"))
        .filter(_ch=0)
        .exists()
    )
    return render(
        request,
        "tracker/expense_form.html",
        {
            "form": form,
            "title": "مصروف جديد",
            "year": year,
            "month": month,
            "no_leaf_categories": no_leaf,
        },
    )


@login_required
def expense_edit(request, pk):
    expense = get_object_or_404(Expense, pk=pk, user=request.user)
    if request.method == "POST":
        form = ExpenseForm(request.POST, instance=expense, user=request.user)
        if form.is_valid():
            obj = form.save(commit=False)
            if obj.category.user_id != request.user.id:
                messages.error(request, "تصنيف غير صالح.")
                return redirect("expense_edit", pk=pk)
            obj.save()
            messages.success(request, "تم تحديث المصروف.")
            return redirect(f"{reverse('expense_list')}?year={obj.date.year}&month={obj.date.month}")
    else:
        form = ExpenseForm(instance=expense, user=request.user)
    no_leaf = (
        not Category.objects.filter(user=request.user)
        .annotate(_ch=Count("children"))
        .filter(_ch=0)
        .exists()
    )
    return render(
        request,
        "tracker/expense_form.html",
        {
            "form": form,
            "title": "تعديل مصروف",
            "year": expense.date.year,
            "month": expense.date.month,
            "no_leaf_categories": no_leaf,
        },
    )


@login_required
def expense_delete(request, pk):
    expense = get_object_or_404(Expense, pk=pk, user=request.user)
    if request.method == "POST":
        y, m = expense.date.year, expense.date.month
        expense.delete()
        messages.success(request, "تم حذف المصروف.")
        return redirect(f"{reverse('expense_list')}?year={y}&month={m}")
    return render(request, "tracker/expense_confirm_delete.html", {"expense": expense})


def _category_tree(user):
    return (
        Category.objects.filter(user=user, parent__isnull=True)
        .order_by("name")
        .prefetch_related(Prefetch("children", queryset=Category.objects.order_by("name")))
    )


@login_required
def category_list(request):
    roots = _category_tree(request.user)
    return render(request, "tracker/category_list.html", {"roots": roots})


@login_required
def category_create(request):
    initial = {}
    pid = request.GET.get("parent")
    if pid:
        try:
            parent_cat = Category.objects.get(pk=int(pid), user=request.user)
            initial["parent"] = parent_cat.pk
        except (Category.DoesNotExist, TypeError, ValueError):
            pass

    if request.method == "POST":
        form = CategoryForm(request.POST, user=request.user)
        if form.is_valid():
            c = form.save(commit=False)
            c.user = request.user
            try:
                c.save()
                messages.success(request, "تمت إضافة التصنيف.")
                return redirect("category_list")
            except IntegrityError:
                messages.error(request, "هذا الاسم موجود مسبقاً في نفس المستوى.")
    else:
        form = CategoryForm(initial=initial, user=request.user)
    return render(request, "tracker/category_form.html", {"form": form, "title": "تصنيف جديد"})


@login_required
def category_edit(request, pk):
    cat = get_object_or_404(Category, pk=pk, user=request.user)
    if request.method == "POST":
        form = CategoryForm(request.POST, instance=cat, user=request.user, editing=cat)
        if form.is_valid():
            try:
                form.save()
                messages.success(request, "تم التحديث.")
                return redirect("category_list")
            except IntegrityError:
                messages.error(request, "هذا الاسم مستخدم بالفعل.")
    else:
        form = CategoryForm(instance=cat, user=request.user, editing=cat)
    return render(request, "tracker/category_form.html", {"form": form, "title": "تعديل تصنيف"})


@login_required
def category_delete(request, pk):
    cat = get_object_or_404(Category, pk=pk, user=request.user)
    if request.method == "POST":
        try:
            cat.delete()
            messages.success(request, "تم حذف التصنيف.")
            return redirect("category_list")
        except ProtectedError:
            messages.error(request, "لا يمكن الحذف: توجد مصاريف مرتبطة بهذا التصنيف أو بتصنيف فرعي.")
            return redirect("category_list")
    return render(request, "tracker/category_confirm_delete.html", {"category": cat})


@login_required
def budget_list(request):
    year, month = parse_year_month(request)
    start, end = month_date_range(year, month)
    spent_map = aggregate_spent_by_category_id(request.user, start, end)

    budgets = MonthlyBudget.objects.filter(user=request.user, year=year, month=month).select_related(
        "category"
    )
    form = MonthlyBudgetForm(user=request.user)
    form.fields["year"].initial = year
    form.fields["month"].initial = month

    prev_y, prev_m = add_months(year, month, -1)
    next_y, next_m = add_months(year, month, 1)

    if request.method == "POST":
        form = MonthlyBudgetForm(request.POST, user=request.user)
        if form.is_valid():
            b = form.save(commit=False)
            b.user = request.user
            cat = form.cleaned_data.get("category")
            b.category = cat if cat else None
            if b.category and b.category.user_id != request.user.id:
                messages.error(request, "تصنيف غير صالح.")
                return redirect(f"{reverse('budget_list')}?year={year}&month={month}")
            MonthlyBudget.objects.update_or_create(
                user=request.user,
                year=b.year,
                month=b.month,
                category=b.category,
                defaults={"limit_amount": b.limit_amount},
            )
            messages.success(request, "تم حفظ الميزانية.")
            return redirect(f"{reverse('budget_list')}?year={b.year}&month={b.month}")

    budget_rows = []
    for b in budgets:
        spent = Decimal("0")
        if b.category_id:
            spent = spent_for_category_node(spent_map, b.category)
        else:
            spent = sum(spent_map.values()) if spent_map else Decimal("0")
        pct = None
        if b.limit_amount and b.limit_amount > 0:
            pct = min(100.0, float(spent / b.limit_amount * 100))
        budget_rows.append(
            {
                "obj": b,
                "spent": spent,
                "pct": pct,
                "path": category_path_label(b.category) if b.category else "إجمالي الشهر",
            }
        )

    return render(
        request,
        "tracker/budget_list.html",
        {
            "budgets": budget_rows,
            "form": form,
            "year": year,
            "month": month,
            "month_name": AR_MONTHS[month],
            "years_options": year_dropdown_choices(year),
            "months_for_select": [(i, AR_MONTHS[i]) for i in range(1, 13)],
            "prev_y": prev_y,
            "prev_m": prev_m,
            "next_y": next_y,
            "next_m": next_m,
        },
    )


@login_required
def budget_delete(request, pk):
    b = get_object_or_404(MonthlyBudget, pk=pk, user=request.user)
    y, m = b.year, b.month
    if request.method == "POST":
        b.delete()
        messages.success(request, "تم حذف الميزانية.")
        return redirect(f"{reverse('budget_list')}?year={y}&month={m}")
    return render(request, "tracker/budget_confirm_delete.html", {"budget": b})
