from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError
from django.db.models import Count

from .models import Category, Expense, MonthlyBudget, MonthlyIncomeLine, MonthlyPlan, UserProfile
from .services import category_is_leaf


class StyledLoginForm(AuthenticationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "input-field")


class UserProfileBalanceForm(forms.ModelForm):
    class Meta:
        model = UserProfile
        fields = ("current_balance",)
        labels = {"current_balance": "رصيدك الحالي (ج.م)"}
        widgets = {
            "current_balance": forms.NumberInput(
                attrs={"class": "input-field", "step": "0.01", "placeholder": "0.00"}
            ),
        }


class MonthlyPlanForm(forms.ModelForm):
    class Meta:
        model = MonthlyPlan
        fields = (
            "year",
            "month",
            "spending_min",
            "spending_max",
            "savings_min",
            "savings_max",
            "notes",
            "manual_rating",
        )
        labels = {
            "year": "السنة",
            "month": "الشهر",
            "spending_min": "أقل صرف تخطط له",
            "spending_max": "أقصى صرف مسموح",
            "savings_min": "أقل ادخار تريده (صافي الشهر)",
            "savings_max": "هدف ادخار أعلى (اختياري)",
            "notes": "ملاحظات وتأملات",
            "manual_rating": "تقييمك الذاتي للشهر (1–5)",
        }
        widgets = {
            "year": forms.NumberInput(attrs={"class": "input-field"}),
            "month": forms.NumberInput(attrs={"class": "input-field", "min": 1, "max": 12}),
            "spending_min": forms.NumberInput(attrs={"class": "input-field", "step": "0.01"}),
            "spending_max": forms.NumberInput(attrs={"class": "input-field", "step": "0.01"}),
            "savings_min": forms.NumberInput(attrs={"class": "input-field", "step": "0.01"}),
            "savings_max": forms.NumberInput(attrs={"class": "input-field", "step": "0.01"}),
            "notes": forms.Textarea(
                attrs={"class": "input-field min-h-[100px]", "rows": 4, "placeholder": "ماذا سار بشكل جيد؟ ماذا تريد تحسينه؟"}
            ),
            "manual_rating": forms.NumberInput(attrs={"class": "input-field", "min": 1, "max": 5}),
        }


class IncomeLineForm(forms.ModelForm):
    class Meta:
        model = MonthlyIncomeLine
        fields = ("label", "amount")
        labels = {"label": "الوصف (مثلاً: مرتب، مكافأة، تحويل)", "amount": "المبلغ"}
        widgets = {
            "label": forms.TextInput(attrs={"class": "input-field", "placeholder": "مرتب رئيسي"}),
            "amount": forms.NumberInput(
                attrs={"class": "input-field", "step": "0.01", "min": "0", "placeholder": "0.00"}
            ),
        }


class ExpenseForm(forms.ModelForm):
    user = None

    class Meta:
        model = Expense
        fields = ("category", "amount", "date", "note")
        widgets = {
            "category": forms.Select(attrs={"class": "input-field"}),
            "amount": forms.NumberInput(
                attrs={"class": "input-field", "step": "0.01", "min": "0", "placeholder": "0.00"}
            ),
            "date": forms.DateInput(attrs={"class": "input-field", "type": "date"}),
            "note": forms.TextInput(attrs={"class": "input-field", "placeholder": "اختياري"}),
        }

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        if user:
            self.fields["category"].queryset = Category.objects.filter(user=user).annotate(
                _ch=Count("children")
            ).filter(_ch=0)

    def clean_category(self):
        cat = self.cleaned_data["category"]
        if not category_is_leaf(cat):
            raise ValidationError("اختر تصنيفاً فرعياً نهائياً، أو أنشئ تصنيفاً بدون أبناء للصرف تحته.")
        return cat


class CategoryForm(forms.ModelForm):
    class Meta:
        model = Category
        fields = ("name", "color", "parent")
        labels = {
            "name": "الاسم",
            "color": "اللون",
            "parent": "تحت تصنيف (اختياري — للفروع مثل بنزين تحت سيارة)",
        }
        widgets = {
            "name": forms.TextInput(attrs={"class": "input-field", "placeholder": "مثال: سيارة / بنزين"}),
            "color": forms.TextInput(attrs={"class": "input-field h-12 w-full cursor-pointer", "type": "color"}),
            "parent": forms.Select(attrs={"class": "input-field"}),
        }

    def __init__(self, *args, user=None, editing=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._user = user
        self._editing = editing
        if user:
            qs = Category.objects.filter(user=user)
            self.fields["parent"].queryset = qs
            self.fields["parent"].required = False
            self.fields["parent"].empty_label = "— تصنيف رئيسي (بدون أب)"
        if editing:
            exclude_ids = {editing.id}
            stack = [editing]
            while stack:
                c = stack.pop()
                for ch in Category.objects.filter(parent=c):
                    exclude_ids.add(ch.id)
                    stack.append(ch)
            self.fields["parent"].queryset = self.fields["parent"].queryset.exclude(id__in=exclude_ids)

    def clean_parent(self):
        parent = self.cleaned_data.get("parent")
        if parent and self._user and parent.user_id != self._user.id:
            raise ValidationError("تصنيف غير صالح.")
        return parent


class MonthlyBudgetForm(forms.ModelForm):
    class Meta:
        model = MonthlyBudget
        fields = ("year", "month", "category", "limit_amount")
        widgets = {
            "year": forms.NumberInput(attrs={"class": "input-field"}),
            "month": forms.NumberInput(attrs={"class": "input-field", "min": 1, "max": 12}),
            "category": forms.Select(attrs={"class": "input-field"}),
            "limit_amount": forms.NumberInput(
                attrs={"class": "input-field", "step": "0.01", "min": "0", "placeholder": "0.00"}
            ),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user:
            self.fields["category"].queryset = Category.objects.filter(user=user)
            self.fields["category"].required = False
            self.fields["category"].empty_label = "كل الشهر (إجمالي)"


class UserRegistrationForm(forms.Form):
    username = forms.CharField(label="اسم المستخدم", max_length=150)
    password1 = forms.CharField(label="كلمة المرور")
    password2 = forms.CharField(label="تأكيد كلمة المرور")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].widget.attrs.update({"class": "input-field", "autocomplete": "username"})
        self.fields["password1"].widget = forms.PasswordInput(
            attrs={"class": "input-field", "autocomplete": "new-password"}
        )
        self.fields["password2"].widget = forms.PasswordInput(
            attrs={"class": "input-field", "autocomplete": "new-password"}
        )

    def clean(self):
        data = super().clean()
        if data.get("password1") != data.get("password2"):
            self.add_error("password2", "كلمتا المرور غير متطابقتين.")
        return data
