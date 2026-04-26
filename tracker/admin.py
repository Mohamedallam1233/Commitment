from django.contrib import admin

from .models import (
    Category,
    Expense,
    MonthlyBudget,
    MonthlyIncomeLine,
    MonthlyPlan,
    UserProfile,
)


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "current_balance", "balance_updated_at")


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "parent", "user", "color", "created_at")
    search_fields = ("name",)
    list_filter = ("user",)


@admin.register(Expense)
class ExpenseAdmin(admin.ModelAdmin):
    list_display = ("date", "amount", "category", "user", "note")
    list_filter = ("date", "category")
    search_fields = ("note",)


@admin.register(MonthlyBudget)
class MonthlyBudgetAdmin(admin.ModelAdmin):
    list_display = ("year", "month", "limit_amount", "category", "user")


@admin.register(MonthlyIncomeLine)
class MonthlyIncomeLineAdmin(admin.ModelAdmin):
    list_display = ("year", "month", "label", "amount", "user")


@admin.register(MonthlyPlan)
class MonthlyPlanAdmin(admin.ModelAdmin):
    list_display = ("year", "month", "user", "manual_rating")
