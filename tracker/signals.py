"""تحديث رصيد الحساب تلقائياً مع المصاريف ومدخلات الدخل."""

from decimal import Decimal

from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

from .models import Expense, MonthlyIncomeLine, UserProfile


def _adjust_balance(user, delta: Decimal) -> None:
    """يزيد الرصيد بمقدار delta (سالب يعني نقصان)."""
    with transaction.atomic():
        profile, _ = UserProfile.objects.select_for_update().get_or_create(
            user=user,
            defaults={"current_balance": Decimal("0")},
        )
        profile.current_balance = profile.current_balance + delta
        profile.save(update_fields=["current_balance", "balance_updated_at"])


@receiver(pre_save, sender=Expense)
def expense_cache_previous_amount(sender, instance, **kwargs):
    if instance.pk:
        try:
            prev = Expense.objects.only("amount").get(pk=instance.pk)
            instance._prev_expense_amount = prev.amount
        except Expense.DoesNotExist:
            instance._prev_expense_amount = None
    else:
        instance._prev_expense_amount = None


@receiver(post_save, sender=Expense)
def expense_touch_balance(sender, instance, created, **kwargs):
    """مصروف جديد أو معدّل: الرصيد ينقص بمقدار المصروف (والفرق عند التعديل)."""
    prev = getattr(instance, "_prev_expense_amount", None)
    if created:
        delta = -instance.amount
    else:
        if prev is None:
            return
        delta = -(instance.amount - prev)
    _adjust_balance(instance.user, delta)


@receiver(post_delete, sender=Expense)
def expense_restore_balance_on_delete(sender, instance, **kwargs):
    """عند حذف مصروف يُعاد المبلغ للرصيد."""
    _adjust_balance(instance.user, instance.amount)


@receiver(pre_save, sender=MonthlyIncomeLine)
def income_line_cache_previous_amount(sender, instance, **kwargs):
    if instance.pk:
        try:
            prev = MonthlyIncomeLine.objects.only("amount").get(pk=instance.pk)
            instance._prev_income_amount = prev.amount
        except MonthlyIncomeLine.DoesNotExist:
            instance._prev_income_amount = None
    else:
        instance._prev_income_amount = None


@receiver(post_save, sender=MonthlyIncomeLine)
def income_line_touch_balance(sender, instance, created, **kwargs):
    """إيداع / مدخل: الرصيد يزيد بمقدار المبلغ."""
    prev = getattr(instance, "_prev_income_amount", None)
    if created:
        delta = instance.amount
    else:
        if prev is None:
            return
        delta = instance.amount - prev
    _adjust_balance(instance.user, delta)


@receiver(post_delete, sender=MonthlyIncomeLine)
def income_line_restore_on_delete(sender, instance, **kwargs):
    """حذف سطر مدخل يخصم المبلغ من الرصيد."""
    _adjust_balance(instance.user, -instance.amount)
