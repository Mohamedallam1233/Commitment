from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q


class UserProfile(models.Model):
    """رصيد الحساب الحالي — يتحدَّث تلقائياً مع المصاريف والمدخلات، ويمكن ضبطه يدوياً للمطابقة مع البنك."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )
    current_balance = models.DecimalField("الرصيد الحالي", max_digits=14, decimal_places=2, default=0)
    balance_updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "ملف مالي"
        verbose_name_plural = "الملفات المالية"

    def __str__(self):
        return f"{self.user.username} — {self.current_balance}"


class Category(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="expense_categories",
    )
    parent = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="children",
        verbose_name="تصنيف أب (اختياري)",
    )
    name = models.CharField("الاسم", max_length=100)
    color = models.CharField("لون التصنيف", max_length=7, default="#6366f1")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "تصنيف"
        verbose_name_plural = "تصنيفات"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "name"],
                condition=Q(parent__isnull=True),
                name="unique_root_category_name_per_user",
            ),
            models.UniqueConstraint(
                fields=["user", "parent", "name"],
                condition=Q(parent__isnull=False),
                name="unique_child_category_name_per_parent",
            ),
        ]

    def __str__(self):
        return self.name


class Expense(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="expenses",
    )
    category = models.ForeignKey(
        Category,
        on_delete=models.PROTECT,
        related_name="expenses",
        verbose_name="التصنيف",
    )
    amount = models.DecimalField("المبلغ", max_digits=12, decimal_places=2)
    date = models.DateField("اليوم")
    note = models.CharField("ملاحظة", max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-created_at"]
        verbose_name = "مصروف"
        verbose_name_plural = "مصاريف"

    def __str__(self):
        return f"{self.amount} — {self.category}"


class MonthlyBudget(models.Model):
    """هدف أو سقف إنفاق شهري — إما إجمالي أو لكل تصنيف (يشمل الجمع تحت التصنيف الأب)."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="monthly_budgets",
    )
    year = models.PositiveIntegerField("السنة")
    month = models.PositiveIntegerField("الشهر")
    category = models.ForeignKey(
        Category,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="budgets",
        verbose_name="التصنيف (فارغ = إجمالي الشهر)",
    )
    limit_amount = models.DecimalField("الميزانية / الهدف", max_digits=12, decimal_places=2)

    class Meta:
        verbose_name = "ميزانية شهرية"
        verbose_name_plural = "ميزانيات شهرية"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "year", "month"],
                condition=Q(category__isnull=True),
                name="unique_overall_monthly_budget",
            ),
            models.UniqueConstraint(
                fields=["user", "year", "month", "category"],
                condition=Q(category__isnull=False),
                name="unique_category_monthly_budget",
            ),
        ]

    def __str__(self):
        scope = "إجمالي" if self.category_id is None else str(self.category)
        return f"{self.year}-{self.month:02d} {scope} → {self.limit_amount}"


class MonthlyIncomeLine(models.Model):
    """مدخلات الشهر (مرتب، مكافأة، تحويل، ...) — يمكن أكثر من سطر."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="income_lines",
    )
    year = models.PositiveIntegerField()
    month = models.PositiveIntegerField()
    label = models.CharField("البيان", max_length=120)
    amount = models.DecimalField("المبلغ", max_digits=12, decimal_places=2)

    class Meta:
        ordering = ["id"]
        verbose_name = "مدخل شهري"
        verbose_name_plural = "مدخلات شهرية"

    def __str__(self):
        return f"{self.label} {self.amount}"


class MonthlyPlan(models.Model):
    """نطاقات الصرف والادخار المخططة + ملاحظات وتقييم يدوي اختياري."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="monthly_plans",
    )
    year = models.PositiveIntegerField()
    month = models.PositiveIntegerField()
    spending_min = models.DecimalField(
        "أقل صرف مخطط",
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )
    spending_max = models.DecimalField(
        "أقصى صرف مخطط",
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )
    savings_min = models.DecimalField(
        "أقل ادخار مخطط (صافي)",
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )
    savings_max = models.DecimalField(
        "أقصى ادخار مخطط (صافي)",
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )
    notes = models.TextField("ملاحظاتك على الشهر", blank=True)
    manual_rating = models.PositiveSmallIntegerField(
        "تقييمك الشخصي (نجوم)",
        null=True,
        blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(5)],
    )

    class Meta:
        verbose_name = "خطة شهر"
        verbose_name_plural = "خطط الشهور"
        constraints = [
            models.UniqueConstraint(fields=["user", "year", "month"], name="unique_monthly_plan_per_user"),
        ]

    def __str__(self):
        return f"{self.year}-{self.month:02d} خطة"
