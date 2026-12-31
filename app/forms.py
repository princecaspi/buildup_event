

import datetime
from decimal import Decimal
import re
import secrets

import jdatetime
from jalali_date.fields import JalaliDateField

from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.forms import formset_factory
from django.utils import timezone
from django.utils.text import slugify

from .models import (
    BankAccount,
    Budget,
    Category,
    Consent,
    DataSource,
    Direction,
    FinancialProduct,
    FinancialProfile,
    ForecastAudit,
    Goal,
    LifeEvent,
    LifeEventKind,
    MerchantRule,
    PurchaseCheck,
    RecurringItem,
    RiskLevel,
    Scenario,
    ScenarioAction,
    Transaction,
    User,
    normalize_persian,
)
FA = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
MONEY_CLEAN_RE = re.compile(r"[,٬،\s_]")


class PhoneForm(forms.Form):
    phone = forms.CharField(label="شماره موبایل", max_length=15, widget=forms.TextInput(
        attrs={"inputmode": "tel", "autocomplete": "username", "placeholder": "09123456789", "dir": "ltr"}))

    def clean_phone(self):
        phone = self.cleaned_data["phone"].translate(FA).replace(" ", "")
        phone = re.sub(r"^(\+98|0098)", "0", phone)
        if not re.fullmatch(r"09\d{9}", phone):
            raise forms.ValidationError("شماره موبایل معتبر نیست.")
        return phone


class PasswordForm(forms.Form):
    password = forms.CharField(label="رمز عبور", strip=False, widget=forms.PasswordInput(
        attrs={"autocomplete": "current-password", "dir": "ltr"}))


class CodeForm(forms.Form):
    code = forms.CharField(label="کد ۶ رقمی", max_length=6, widget=forms.TextInput(
        attrs={"inputmode": "numeric", "autocomplete": "one-time-code", "dir": "ltr"}))

    def clean_code(self):
        return self.cleaned_data["code"].translate(FA)


class JalaliTextInput(forms.TextInput):
    """مقدار date یا datetime میلادی (با لحاظ وقت محلی) را به YYYY/MM/DD جلالی تبدیل می‌کند."""

    def format_value(self, value):
        if value is None or value == "":
            return ""
        if isinstance(value, datetime.datetime):
            if timezone.is_aware(value):
                value = timezone.localtime(value)
            value = value.date()
        if isinstance(value, datetime.date):
            return jdatetime.date.fromgregorian(date=value).strftime("%Y/%m/%d")
        return super().format_value(value)


def jalali_text_widget(extra_class: str = "form-control", placeholder: str = "انتخاب تاریخ (مثلاً 1405/08/15)"):
    return JalaliTextInput(
        attrs={
            "class": f"{extra_class} jalali-date-picker",
            "data-jdp": "",
            "autocomplete": "off",
            "dir": "ltr",
            "placeholder": placeholder,
        }
    )


class PersianJalaliDateField(JalaliDateField):
    """فیلد مشترک تاریخ جلالی؛ فرمت‌های 1405/08/15، 1405-08-15 و ارقام فارسی/عربی را می‌پذیرد."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", jalali_text_widget())
        super().__init__(*args, **kwargs)

    def to_python(self, value):
        if isinstance(value, str):
            value = value.translate(FA).strip().replace("/", "-")
        return super().to_python(value)


class BirthDateField(PersianJalaliDateField):
    """حفظ سازگاری کامل با ProfileForm فعلی."""


class TomanInput(forms.TextInput):
    """
    ویجت ورودی مبلغ به تومان.
    مقدار عددی ریال (از مدل/initial) را به تومان با کاما نمایش می‌دهد،
    اما رشتهٔ ورودی فرم (در زمان خطای اعتبارسنجی) را دست‌نخورده نگه می‌دارد تا دو بار تقسیم بر ۱۰ نشود.
    """

    def __init__(self, attrs=None, allow_negative: bool = False):
        default_attrs = {
            "class": "form-control js-money-input",
            "inputmode": "numeric",
            "autocomplete": "off",
            "dir": "ltr",
            "placeholder": "مبلغ به تومان",
        }
        if allow_negative:
            default_attrs["data-allow-negative"] = "true"
        if attrs:
            merged_class = f"{default_attrs['class']} {attrs.get('class', '')}".strip()
            default_attrs.update(attrs)
            default_attrs["class"] = merged_class
        super().__init__(attrs=default_attrs)

    def format_value(self, value):
        if value is None or value == "":
            return ""
        if isinstance(value, (int, float, Decimal)):
            toman_val = int(round(value / 10))
            return f"{toman_val:,}"
        return super().format_value(value)


class TomanField(forms.IntegerField):
    """
    ورودی کاربر را به تومان (با کاما و ارقام فارسی/عربی) دریافت می‌کند
    و در cleaned_data به ریال (×۱۰) برای ذخیره در مدل برمی‌گرداند.
    """

    default_error_messages = {
        "invalid": "لطفاً یک مبلغ معتبر به تومان وارد کنید.",
        "negative": "مبلغ نمی‌تواند منفی باشد.",
    }

    def __init__(self, *args, allow_negative: bool = False, **kwargs):
        self.allow_negative = allow_negative
        kwargs.setdefault("widget", TomanInput(allow_negative=allow_negative))
        super().__init__(*args, **kwargs)

    def to_python(self, value):
        if value in self.empty_values:
            return None
        if isinstance(value, str):
            cleaned = value.translate(FA).replace("−", "-").replace("–", "-")
            cleaned = MONEY_CLEAN_RE.sub("", cleaned)
            if cleaned in ("", "-", "+"):
                raise ValidationError(self.error_messages["invalid"], code="invalid")
            try:
                toman_val = int(cleaned)
            except (ValueError, TypeError) as exc:
                raise ValidationError(self.error_messages["invalid"], code="invalid") from exc
            if not self.allow_negative and toman_val < 0:
                raise ValidationError(self.error_messages["negative"], code="negative")
            return toman_val * 10
        if isinstance(value, (int, float, Decimal)):
            num = int(value)
            if not self.allow_negative and num < 0:
                raise ValidationError(self.error_messages["negative"], code="negative")
            return num
        raise ValidationError(self.error_messages["invalid"], code="invalid")


class ProfileForm(forms.ModelForm):
    main = ("first_name", "last_name")  # بیرون از آکاردئون

    birth_date = BirthDateField(label="تاریخ تولد", required=False, widget=JalaliTextInput(attrs={
        "data-jdp": "", "data-jdp-min-date": "1300/01/01", "data-jdp-max-date": "today",
        "autocomplete": "off", "placeholder": "مثلاً 1375/08/15", "dir": "ltr"}))

    class Meta:
        model = User
        fields = ["first_name", "last_name", "email", "national_code", "birth_date", "gender",
                  "education", "field_of_study", "job", "province", "city", "postal_code", "address"]
        widgets = {"address": forms.Textarea(attrs={"rows": 3})}

    def clean_birth_date(self):
        value = self.cleaned_data.get("birth_date")
        if value and value > datetime.date.today():
            raise forms.ValidationError("تاریخ تولد نمی‌تواند در آینده باشد.")
        return value

    def extra_has_errors(self):
        return any(name not in self.main and name != "__all__" for name in self.errors)


class RegisterForm(ProfileForm):
    main = ("first_name", "last_name", "password1", "password2")

    password1 = forms.CharField(label="رمز عبور", strip=False, widget=forms.PasswordInput(
        attrs={"autocomplete": "new-password", "dir": "ltr"}))
    password2 = forms.CharField(label="تکرار رمز عبور", strip=False, widget=forms.PasswordInput(
        attrs={"autocomplete": "new-password", "dir": "ltr"}))
    field_order = ["first_name", "last_name", "password1", "password2"]

    def _post_clean(self):
        super()._post_clean()
        p1, p2 = self.cleaned_data.get("password1"), self.cleaned_data.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "تکرار رمز یکسان نیست.")
        elif p2:
            try:
                validate_password(p2, self.instance)
            except forms.ValidationError as error:
                self.add_error("password2", error)


# ==================== فرم‌های گام ۲: ویزارد شروع کار و پروفایل مالی ====================


class OnboardingStep1Form(forms.Form):
    first_name = forms.CharField(
        label="نام",
        max_length=50,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "مثلاً سارا"}),
    )
    last_name = forms.CharField(
        label="نام خانوادگی",
        max_length=50,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "مثلاً رضایی"}),
    )
    consents = forms.MultipleChoiceField(
        label="رضایت‌های دسترسی",
        choices=Consent.Kind.choices,
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )


class FinancialProfileForm(forms.ModelForm):
    monthly_income = TomanField(
        label="درآمد ماهانه تقریبی (تومان)",
        required=False,
        min_value=0,
    )

    class Meta:
        model = FinancialProfile
        fields = [
            "marital_status",
            "dependents",
            "housing",
            "city_tier",
            "employment",
            "monthly_income",
            "risk_level",
            "emergency_months_target",
        ]
        widgets = {
            "marital_status": forms.Select(attrs={"class": "form-select"}),
            "dependents": forms.NumberInput(attrs={"class": "form-control", "min": 0, "max": 20}),
            "housing": forms.Select(attrs={"class": "form-select"}),
            "city_tier": forms.Select(attrs={"class": "form-select"}),
            "employment": forms.Select(attrs={"class": "form-select"}),
            "risk_level": forms.RadioSelect(choices=RiskLevel.choices),
            "emergency_months_target": forms.NumberInput(attrs={"class": "form-control", "min": 1, "max": 24}),
        }

    def clean_monthly_income(self):
        return self.cleaned_data.get("monthly_income") or 0


class OnboardingAccountForm(forms.Form):
    title = forms.CharField(
        label="عنوان حساب",
        max_length=60,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "مثلاً حساب حقوقی بلوبانک"}),
    )
    bank_name = forms.CharField(
        label="نام بانک",
        max_length=50,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "بلوبانک، ملی، ملت..."}),
    )
    last4 = forms.CharField(
        label="۴ رقم آخر کارت/حساب",
        max_length=4,
        required=False,
        widget=forms.TextInput(
            attrs={"class": "form-control text-center", "dir": "ltr", "maxlength": "4", "placeholder": "4821"}
        ),
    )
    kind = forms.ChoiceField(
        label="نوع حساب",
        choices=BankAccount.Kind.choices,
        initial=BankAccount.Kind.BANK,
        widget=forms.Select(attrs={"class": "form-select js-account-kind"}),
    )
    source = forms.ChoiceField(
        label="منبع ورود داده",
        choices=DataSource.choices,
        initial=DataSource.SMS,
        widget=forms.Select(attrs={"class": "form-select js-account-source"}),
    )
    balance = TomanField(
        label="موجودی فعلی (تومان)",
        required=False,
        allow_negative=True,
    )

    def clean_last4(self):
        val = normalize_persian(self.cleaned_data.get("last4", "")).strip()
        if val and (not val.isdigit() or len(val) != 4):
            raise forms.ValidationError("۴ رقم آخر باید دقیقاً ۴ رقم عددی باشد.")
        return val

    def clean(self):
        cd = super().clean()
        if cd.get("kind") == BankAccount.Kind.CASH and cd.get("source") != DataSource.MANUAL:
            self.add_error("source", "پول نقد فقط به صورت دستی ثبت می‌شود.")
        cd["balance"] = cd.get("balance") or 0
        return cd


OnboardingAccountFormSet = formset_factory(OnboardingAccountForm, extra=1, can_delete=True)


class OnboardingGoalForm(forms.ModelForm):
    target_amount = TomanField(label="مبلغ هدف (تومان)", min_value=10)
    saved_amount = TomanField(label="پس‌انداز فعلی برای این هدف (تومان)", required=False, min_value=0)
    target_date = PersianJalaliDateField(
        label="تاریخ دلخواه رسیدن به هدف",
        required=False,
        widget=jalali_text_widget(placeholder="مثلاً 1406/06/01"),
    )

    class Meta:
        model = Goal
        fields = ["title", "kind", "target_amount", "saved_amount", "target_date"]
        widgets = {
            "title": forms.TextInput(
                attrs={"class": "form-control", "placeholder": "مثلاً خرید خودرو یا صندوق اضطراری"}
            ),
            "kind": forms.Select(attrs={"class": "form-select"}),
        }

    def clean_saved_amount(self):
        return self.cleaned_data.get("saved_amount") or 0


# ==================== فرم‌های گام ۳: حساب‌ها، دسته‌بندی‌ها و قوانین پذیرنده ====================


CATEGORY_ICON_CHOICES = [
    ("bi-tag", "برچسب عمومی"),
    ("bi-cash-stack", "حقوق و درآمد"),
    ("bi-laptop", "پروژه و کار آزاد"),
    ("bi-house-door", "اجاره و مسکن"),
    ("bi-bank", "قسط و بانک"),
    ("bi-cart3", "خوراک و سوپرمارکت"),
    ("bi-cup-hot", "رستوران و کافه"),
    ("bi-car-front", "حمل‌ونقل و خودرو"),
    ("bi-heart-pulse", "درمان و دارو"),
    ("bi-lightning-charge", "قبوض و اینترنت"),
    ("bi-shield-check", "بیمه و پوشش مالی"),
    ("bi-bag", "پوشاک و خرید شخصی"),
    ("bi-repeat", "اشتراک و سرویس"),
    ("bi-controller", "تفریح و سرگرمی"),
    ("bi-piggy-bank", "پس‌انداز و سرمایه‌گذاری"),
    ("bi-book", "آموزش و کتاب"),
    ("bi-gift", "هدیه و مناسبت"),
    ("bi-airplane", "سفر و گردش"),
    ("bi-tools", "تعمیرات و خدمات"),
    ("bi-phone", "موبایل و دیجیتال"),
    ("bi-three-dots", "سایر"),
]


class BankAccountForm(forms.ModelForm):
    balance = TomanField(
        label="موجودی فعلی (تومان)",
        required=False,
        allow_negative=True,
    )

    class Meta:
        model = BankAccount
        fields = [
            "title",
            "bank_name",
            "last4",
            "kind",
            "source",
            "status",
            "balance",
            "include_in_idle_cash",
        ]
        widgets = {
            "title": forms.TextInput(attrs={"class": "form-control", "placeholder": "مثلاً حساب حقوقی بلوبانک"}),
            "bank_name": forms.TextInput(attrs={"class": "form-control", "placeholder": "بلوبانک، ملی، ملت..."}),
            "last4": forms.TextInput(
                attrs={"class": "form-control text-center", "dir": "ltr", "maxlength": "4", "placeholder": "4821"}
            ),
            "kind": forms.Select(attrs={"class": "form-select js-account-kind"}),
            "source": forms.Select(attrs={"class": "form-select js-account-source"}),
            "status": forms.Select(attrs={"class": "form-select"}),
            "include_in_idle_cash": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }

    def clean_last4(self):
        val = normalize_persian(self.cleaned_data.get("last4", "")).strip()
        if val and (not val.isdigit() or len(val) != 4):
            raise forms.ValidationError("۴ رقم آخر باید دقیقاً ۴ رقم عددی باشد.")
        return val

    def clean_balance(self):
        return self.cleaned_data.get("balance") or 0

    def clean(self):
        cd = super().clean()
        if cd.get("kind") == BankAccount.Kind.CASH and cd.get("source") != DataSource.MANUAL:
            self.add_error("source", "پول نقد فقط به صورت دستی ثبت می‌شود.")
        return cd


class BalanceAdjustForm(forms.Form):
    balance = TomanField(
        label="موجودی واقعی جدید (تومان)",
        required=True,
        allow_negative=True,
    )


class CategoryForm(forms.ModelForm):
    icon = forms.ChoiceField(
        label="آیکون دسته",
        choices=CATEGORY_ICON_CHOICES,
        required=False,
        initial="bi-tag",
        widget=forms.Select(attrs={"class": "form-select js-icon-select"}),
    )

    class Meta:
        model = Category
        fields = ["name", "direction", "parent", "is_essential", "icon"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control", "placeholder": "مثلاً کافه و رستوران"}),
            "direction": forms.Select(attrs={"class": "form-select"}),
            "parent": forms.Select(attrs={"class": "form-select"}),
            "is_essential": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["parent"].required = False
        self.fields["parent"].empty_label = "— دستهٔ اصلی (بدون والد) —"

        # جلوگیری از انتخاب خود دسته یا زیرمجموعه‌هایش به عنوان والد
        if self.instance and self.instance.pk:
            excluded_ids = self._get_descendant_ids(self.instance)
            excluded_ids.add(self.instance.pk)
            self.fields["parent"].queryset = Category.objects.exclude(pk__in=excluded_ids).order_by(
                "direction", "name"
            )
            # حفظ آیکون فعلی اگر خارج از لیست پیش‌فرض باشد
            current_icon = self.instance.icon
            existing_keys = {k for k, _ in self.fields["icon"].choices}
            if current_icon and current_icon not in existing_keys:
                self.fields["icon"].choices = [(current_icon, current_icon)] + list(self.fields["icon"].choices)
        else:
            self.fields["parent"].queryset = Category.objects.all().order_by("direction", "name")

    @staticmethod
    def _get_descendant_ids(category: Category) -> set[int]:
        ids = set()
        queue = list(category.children.values_list("pk", flat=True))
        while queue:
            cid = queue.pop()
            if cid not in ids:
                ids.add(cid)
                queue.extend(Category.objects.filter(parent_id=cid).values_list("pk", flat=True))
        return ids

    def clean(self):
        cd = super().clean()
        parent = cd.get("parent")
        direction = cd.get("direction")
        if parent and direction and parent.direction != direction:
            self.add_error("parent", "نوع دستهٔ والد (واریز/برداشت) باید با نوع این دسته یکسان باشد.")
        return cd

    def save(self, commit=True):
        obj = super().save(commit=False)
        if not obj.slug:
            base = slugify(obj.name) or f"cat-{secrets.token_hex(3)}"
            candidate = base
            counter = 2
            while Category.objects.filter(slug=candidate).exists():
                candidate = f"{base}-{counter}"
                counter += 1
            obj.slug = candidate
        if not obj.icon:
            obj.icon = "bi-tag"
        if commit:
            obj.save()
        return obj


class MerchantRuleForm(forms.ModelForm):
    direction = forms.ChoiceField(
        label="جهت تراکنش",
        choices=[("", "هر دو (واریز و برداشت)")] + list(Direction.choices),
        required=False,
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    class Meta:
        model = MerchantRule
        fields = ["keyword", "direction", "category"]
        widgets = {
            "keyword": forms.TextInput(
                attrs={"class": "form-control", "placeholder": "مثلاً اسنپ فود، افق کوروش، کافه..."}
            ),
            "category": forms.Select(attrs={"class": "form-select"}),
        }

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = Category.objects.all().order_by("direction", "name")

    def clean_keyword(self):
        kw = normalize_persian(self.cleaned_data.get("keyword", ""))
        if len(kw) < 2:
            raise forms.ValidationError("نشانه (کلیدواژه) باید حداقل ۲ کاراکتر باشد.")
        return kw

    def clean(self):
        cd = super().clean()
        keyword = cd.get("keyword")
        direction = cd.get("direction") or ""
        if self.user and keyword:
            qs = MerchantRule.objects.filter(
                user=self.user,
                keyword=keyword,
                direction=direction,
            )
            if self.instance and self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise forms.ValidationError(
                    f"قانونی با نشانهٔ «{keyword}» و همین جهت تراکنش قبلاً ثبت شده است."
                )
        return cd

# ==================== فرم‌های گام ۳: حساب‌ها، دسته‌بندی‌ها و قوانین پذیرنده ====================


CATEGORY_ICON_CHOICES = [
    ("bi-tag", "برچسب عمومی"),
    ("bi-cash-stack", "حقوق و درآمد"),
    ("bi-laptop", "پروژه و کار آزاد"),
    ("bi-house-door", "اجاره و مسکن"),
    ("bi-bank", "قسط و بانک"),
    ("bi-cart3", "خوراک و سوپرمارکت"),
    ("bi-cup-hot", "رستوران و کافه"),
    ("bi-car-front", "حمل‌ونقل و خودرو"),
    ("bi-heart-pulse", "درمان و دارو"),
    ("bi-lightning-charge", "قبوض و اینترنت"),
    ("bi-shield-check", "بیمه و پوشش مالی"),
    ("bi-bag", "پوشاک و خرید شخصی"),
    ("bi-repeat", "اشتراک و سرویس"),
    ("bi-controller", "تفریح و سرگرمی"),
    ("bi-piggy-bank", "پس‌انداز و سرمایه‌گذاری"),
    ("bi-book", "آموزش و کتاب"),
    ("bi-gift", "هدیه و مناسبت"),
    ("bi-airplane", "سفر و گردش"),
    ("bi-tools", "تعمیرات و خدمات"),
    ("bi-phone", "موبایل و دیجیتال"),
    ("bi-three-dots", "سایر"),
]


class BankAccountForm(forms.ModelForm):
    balance = TomanField(
        label="موجودی فعلی (تومان)",
        required=False,
        allow_negative=True,
    )

    class Meta:
        model = BankAccount
        fields = [
            "title",
            "bank_name",
            "last4",
            "kind",
            "source",
            "status",
            "balance",
            "include_in_idle_cash",
        ]
        widgets = {
            "title": forms.TextInput(attrs={"class": "form-control", "placeholder": "مثلاً حساب حقوقی بلوبانک"}),
            "bank_name": forms.TextInput(attrs={"class": "form-control", "placeholder": "بلوبانک، ملی، ملت..."}),
            "last4": forms.TextInput(
                attrs={"class": "form-control text-center", "dir": "ltr", "maxlength": "4", "placeholder": "4821"}
            ),
            "kind": forms.Select(attrs={"class": "form-select js-account-kind"}),
            "source": forms.Select(attrs={"class": "form-select js-account-source"}),
            "status": forms.Select(attrs={"class": "form-select"}),
            "include_in_idle_cash": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }

    def clean_last4(self):
        val = normalize_persian(self.cleaned_data.get("last4", "")).strip()
        if val and (not val.isdigit() or len(val) != 4):
            raise forms.ValidationError("۴ رقم آخر باید دقیقاً ۴ رقم عددی باشد.")
        return val

    def clean_balance(self):
        return self.cleaned_data.get("balance") or 0

    def clean(self):
        cd = super().clean()
        if cd.get("kind") == BankAccount.Kind.CASH and cd.get("source") != DataSource.MANUAL:
            self.add_error("source", "پول نقد فقط به صورت دستی ثبت می‌شود.")
        return cd


class BalanceAdjustForm(forms.Form):
    balance = TomanField(
        label="موجودی واقعی جدید (تومان)",
        required=True,
        allow_negative=True,
    )


class CategoryForm(forms.ModelForm):
    icon = forms.ChoiceField(
        label="آیکون دسته",
        choices=CATEGORY_ICON_CHOICES,
        required=False,
        initial="bi-tag",
        widget=forms.Select(attrs={"class": "form-select js-icon-select"}),
    )

    class Meta:
        model = Category
        fields = ["name", "direction", "parent", "is_essential", "icon"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control", "placeholder": "مثلاً کافه و رستوران"}),
            "direction": forms.Select(attrs={"class": "form-select"}),
            "parent": forms.Select(attrs={"class": "form-select"}),
            "is_essential": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["parent"].required = False
        self.fields["parent"].empty_label = "— دستهٔ اصلی (بدون والد) —"

        # جلوگیری از انتخاب خود دسته یا زیرمجموعه‌هایش به عنوان والد
        if self.instance and self.instance.pk:
            excluded_ids = self._get_descendant_ids(self.instance)
            excluded_ids.add(self.instance.pk)
            self.fields["parent"].queryset = Category.objects.exclude(pk__in=excluded_ids).order_by(
                "direction", "name"
            )
            # حفظ آیکون فعلی اگر خارج از لیست پیش‌فرض باشد
            current_icon = self.instance.icon
            existing_keys = {k for k, _ in self.fields["icon"].choices}
            if current_icon and current_icon not in existing_keys:
                self.fields["icon"].choices = [(current_icon, current_icon)] + list(self.fields["icon"].choices)
        else:
            self.fields["parent"].queryset = Category.objects.all().order_by("direction", "name")

    @staticmethod
    def _get_descendant_ids(category: Category) -> set[int]:
        ids = set()
        queue = list(category.children.values_list("pk", flat=True))
        while queue:
            cid = queue.pop()
            if cid not in ids:
                ids.add(cid)
                queue.extend(Category.objects.filter(parent_id=cid).values_list("pk", flat=True))
        return ids

    def clean(self):
        cd = super().clean()
        parent = cd.get("parent")
        direction = cd.get("direction")
        if parent and direction and parent.direction != direction:
            self.add_error("parent", "نوع دستهٔ والد (واریز/برداشت) باید با نوع این دسته یکسان باشد.")
        return cd

    def save(self, commit=True):
        obj = super().save(commit=False)
        if not obj.slug:
            base = slugify(obj.name) or f"cat-{secrets.token_hex(3)}"
            candidate = base
            counter = 2
            while Category.objects.filter(slug=candidate).exists():
                candidate = f"{base}-{counter}"
                counter += 1
            obj.slug = candidate
        if not obj.icon:
            obj.icon = "bi-tag"
        if commit:
            obj.save()
        return obj


class MerchantRuleForm(forms.ModelForm):
    direction = forms.ChoiceField(
        label="جهت تراکنش",
        choices=[("", "هر دو (واریز و برداشت)")] + list(Direction.choices),
        required=False,
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    class Meta:
        model = MerchantRule
        fields = ["keyword", "direction", "category"]
        widgets = {
            "keyword": forms.TextInput(
                attrs={"class": "form-control", "placeholder": "مثلاً اسنپ فود، افق کوروش، کافه..."}
            ),
            "category": forms.Select(attrs={"class": "form-select"}),
        }

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = Category.objects.all().order_by("direction", "name")

    def clean_keyword(self):
        kw = normalize_persian(self.cleaned_data.get("keyword", ""))
        if len(kw) < 2:
            raise forms.ValidationError("نشانه (کلیدواژه) باید حداقل ۲ کاراکتر باشد.")
        return kw

    def clean(self):
        cd = super().clean()
        keyword = cd.get("keyword")
        direction = cd.get("direction") or ""
        if self.user and keyword:
            qs = MerchantRule.objects.filter(
                user=self.user,
                keyword=keyword,
                direction=direction,
            )
            if self.instance and self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise forms.ValidationError(
                    f"قانونی با نشانهٔ «{keyword}» و همین جهت تراکنش قبلاً ثبت شده است."
                )
        return cd
# ==================== فرم‌های گام ۴: تراکنش‌ها، فیلتر جلالی و ورود داده ====================


JALALI_MONTH_CHOICES = [
    ("", "همهٔ ماه‌ها"),
    ("1", "فروردین"),
    ("2", "اردیبهشت"),
    ("3", "خرداد"),
    ("4", "تیر"),
    ("5", "مرداد"),
    ("6", "شهریور"),
    ("7", "مهر"),
    ("8", "آبان"),
    ("9", "آذر"),
    ("10", "دی"),
    ("11", "بهمن"),
    ("12", "اسفند"),
]


class TransactionForm(forms.ModelForm):
    amount = TomanField(label="مبلغ (تومان)", min_value=10)
    occurred_date = PersianJalaliDateField(
        label="تاریخ تراکنش",
        widget=jalali_text_widget(placeholder="مثلاً 1405/09/15"),
    )
    occurred_time = forms.TimeField(
        label="ساعت",
        required=False,
        widget=forms.TimeInput(attrs={"class": "form-control", "type": "time", "dir": "ltr"}),
    )
    learn_rule = forms.BooleanField(
        label="این الگو را برای دفعهٔ بعد یاد بگیر (ثبت قانون پذیرنده)",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )

    class Meta:
        model = Transaction
        fields = [
            "account",
            "direction",
            "amount",
            "category",
            "merchant",
            "description",
            "note",
            "is_internal_transfer",
        ]
        widgets = {
            "account": forms.Select(attrs={"class": "form-select"}),
            "direction": forms.Select(attrs={"class": "form-select"}),
            "category": forms.Select(attrs={"class": "form-select"}),
            "merchant": forms.TextInput(attrs={"class": "form-control", "placeholder": "مثلاً اسنپ فود، افق کوروش..."}),
            "description": forms.TextInput(attrs={"class": "form-control", "placeholder": "شرح کوتاه تراکنش"}),
            "note": forms.TextInput(attrs={"class": "form-control", "placeholder": "یادداشت شخصی (اختیاری)"}),
            "is_internal_transfer": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None:
            self.fields["account"].queryset = BankAccount.objects.filter(user=user).order_by("-status", "title")
        self.fields["category"].queryset = Category.objects.all().order_by("direction", "name")
        self.fields["category"].required = False
        self.fields["category"].empty_label = "— تشخیص خودکار همزاد —"

        if self.instance and self.instance.pk and self.instance.occurred_at:
            local_dt = timezone.localtime(self.instance.occurred_at)
            self.fields["occurred_date"].initial = local_dt.date()
            self.fields["occurred_time"].initial = local_dt.strftime("%H:%M")
        else:
            now_local = timezone.localtime()
            self.fields["occurred_date"].initial = now_local.date()
            self.fields["occurred_time"].initial = now_local.strftime("%H:%M")

    def clean(self):
        cd = super().clean()
        d = cd.get("occurred_date")
        t = cd.get("occurred_time")
        if d:
            t = t or timezone.localtime().time().replace(second=0, microsecond=0)
            dt = datetime.datetime.combine(d, t)
            if timezone.is_naive(dt):
                dt = timezone.make_aware(dt)
            cd["occurred_at"] = dt
        return cd


class TransactionFilterForm(forms.Form):
    q = forms.CharField(
        label="جست‌وجو",
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control form-control-sm", "placeholder": "پذیرنده، شرح یا یادداشت..."}),
    )
    jyear = forms.ChoiceField(
        label="سال جلالی",
        required=False,
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )
    jmonth = forms.ChoiceField(
        label="ماه جلالی",
        choices=JALALI_MONTH_CHOICES,
        required=False,
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )
    date_from = PersianJalaliDateField(
        label="از تاریخ",
        required=False,
        widget=jalali_text_widget(extra_class="form-control form-control-sm", placeholder="از تاریخ"),
    )
    date_to = PersianJalaliDateField(
        label="تا تاریخ",
        required=False,
        widget=jalali_text_widget(extra_class="form-control form-control-sm", placeholder="تا تاریخ"),
    )
    account = forms.ModelChoiceField(
        label="حساب",
        queryset=BankAccount.objects.none(),
        required=False,
        empty_label="همهٔ حساب‌ها",
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )
    category = forms.ModelChoiceField(
        label="دسته‌بندی",
        queryset=Category.objects.all().order_by("direction", "name"),
        required=False,
        empty_label="همهٔ دسته‌ها",
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )
    direction = forms.ChoiceField(
        label="جهت",
        choices=[("", "همه")] + list(Direction.choices),
        required=False,
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )
    needs_review_only = forms.BooleanField(
        label="فقط نیازمند تأیید",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    hide_transfers = forms.BooleanField(
        label="مخفی کردن انتقال داخلی",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        cur_y = jdatetime.date.fromgregorian(date=timezone.localdate()).year
        self.fields["jyear"].choices = [("", "همهٔ سال‌ها")] + [(str(y), str(y)) for y in range(cur_y + 1, cur_y - 5, -1)]
        if user is not None:
            self.fields["account"].queryset = BankAccount.objects.filter(user=user).order_by("title")

    def clean(self):
        cd = super().clean()
        a, b = cd.get("date_from"), cd.get("date_to")
        if a and b and a > b:
            self.add_error("date_to", "تاریخ پایان نمی‌تواند قبل از تاریخ شروع باشد.")
        return cd


class SmsImportForm(forms.Form):
    account = forms.ModelChoiceField(
        label="حساب مقصد",
        queryset=BankAccount.objects.none(),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    raw_messages = forms.CharField(
        label="متن پیامک‌های بانکی",
        widget=forms.Textarea(
            attrs={
                "class": "form-control",
                "rows": 7,
                "placeholder": "یک یا چند پیامک بانکی را اینجا بچسبانید (بین هر دو پیامک یک خط خالی بگذارید)...",
            }
        ),
    )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None:
            self.fields["account"].queryset = BankAccount.objects.filter(user=user).order_by("-status", "title")


class CsvImportForm(forms.Form):
    account = forms.ModelChoiceField(
        label="حساب مقصد",
        queryset=BankAccount.objects.none(),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    csv_file = forms.FileField(
        label="فایل صورت‌حساب (CSV)",
        widget=forms.ClearableFileInput(attrs={"class": "form-control", "accept": ".csv,text/csv"}),
    )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None:
            self.fields["account"].queryset = BankAccount.objects.filter(user=user).order_by("-status", "title")

    # ==================== فرم‌های گام ۵: اقساط و تعهدات تکراری، بودجه و هدف‌ها ====================

    class RecurringItemForm(forms.ModelForm):
        amount = TomanField(label="مبلغ هر دوره (تومان)", min_value=10)
        next_due = PersianJalaliDateField(
            label="تاریخ سررسید بعدی",
            widget=jalali_text_widget(placeholder="مثلاً 1405/10/05"),
        )
        end_date = PersianJalaliDateField(
            label="تاریخ پایان (اختیاری)",
            required=False,
            widget=jalali_text_widget(placeholder="در صورت دائمی بودن خالی بگذارید"),
        )

        class Meta:
            model = RecurringItem
            fields = [
                "title",
                "kind",
                "direction",
                "amount",
                "account",
                "category",
                "interval_months",
                "next_due",
                "end_date",
                "remaining_count",
                "is_active",
            ]
            widgets = {
                "title": forms.TextInput(
                    attrs={"class": "form-control", "placeholder": "مثلاً اجاره آپارتمان، قسط وام..."}),
                "kind": forms.Select(attrs={"class": "form-select"}),
                "direction": forms.Select(attrs={"class": "form-select"}),
                "account": forms.Select(attrs={"class": "form-select"}),
                "category": forms.Select(attrs={"class": "form-select"}),
                "interval_months": forms.NumberInput(attrs={"class": "form-control", "min": 1, "max": 24}),
                "remaining_count": forms.NumberInput(
                    attrs={"class": "form-control", "min": 1, "placeholder": "مثلاً ۱۲ قسط (اختیاری)"}
                ),
                "is_active": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            }

        def __init__(self, *args, user=None, **kwargs):
            super().__init__(*args, **kwargs)
            if user is not None:
                self.fields["account"].queryset = BankAccount.objects.filter(user=user).order_by("-status", "title")
            self.fields["account"].required = False
            self.fields["account"].empty_label = "— انتخاب نشده —"
            self.fields["category"].queryset = Category.objects.all().order_by("direction", "name")
            self.fields["category"].required = False
            self.fields["category"].empty_label = "— انتخاب نشده —"

        def clean(self):
            cd = super().clean()
            nd, ed = cd.get("next_due"), cd.get("end_date")
            if nd and ed and ed < nd:
                self.add_error("end_date", "تاریخ پایان نمی‌تواند قبل از تاریخ سررسید بعدی باشد.")
            return cd

    class BudgetForm(forms.ModelForm):
        monthly_limit = TomanField(label="سقف بودجه ماهانه (تومان)", min_value=10)

        class Meta:
            model = Budget
            fields = ["category", "monthly_limit", "alert_threshold_pct"]
            widgets = {
                "category": forms.Select(attrs={"class": "form-select"}),
                "alert_threshold_pct": forms.NumberInput(attrs={"class": "form-control", "min": 10, "max": 100}),
            }

        def __init__(self, *args, user=None, **kwargs):
            self.user = user
            super().__init__(*args, **kwargs)
            self.fields["category"].queryset = Category.objects.filter(direction=Direction.OUT).order_by(
                "-is_essential", "name"
            )

        def clean_category(self):
            category = self.cleaned_data.get("category")
            if self.user and category:
                qs = Budget.objects.filter(user=self.user, category=category)
                if self.instance and self.instance.pk:
                    qs = qs.exclude(pk=self.instance.pk)
                if qs.exists():
                    raise forms.ValidationError(
                        f"برای دستهٔ «{category.name}» قبلاً بودجه ثبت شده است؛ می‌توانید همان بودجه را ویرایش کنید."
                    )
            return category

    class GoalForm(forms.ModelForm):
        target_amount = TomanField(label="مبلغ هدف (تومان)", min_value=10)
        saved_amount = TomanField(label="پس‌انداز فعلی (تومان)", required=False, min_value=0)
        target_date = PersianJalaliDateField(
            label="تاریخ دلخواه رسیدن به هدف",
            required=False,
            widget=jalali_text_widget(placeholder="مثلاً 1406/06/01"),
        )

        class Meta:
            model = Goal
            fields = ["title", "kind", "target_amount", "saved_amount", "target_date", "priority", "status"]
            widgets = {
                "title": forms.TextInput(
                    attrs={"class": "form-control", "placeholder": "مثلاً خرید خودرو یا صندوق اضطراری"}),
                "kind": forms.Select(attrs={"class": "form-select"}),
                "priority": forms.NumberInput(attrs={"class": "form-control", "min": 1, "max": 50}),
                "status": forms.Select(attrs={"class": "form-select"}),
            }

        def clean_saved_amount(self):
            return self.cleaned_data.get("saved_amount") or 0

    class GoalContributeForm(forms.Form):
        OPERATION_CHOICES = [
            ("add", "افزودن به پس‌انداز هدف"),
            ("withdraw", "برداشت از پس‌انداز هدف"),
        ]
        operation = forms.ChoiceField(
            label="نوع عملیات",
            choices=OPERATION_CHOICES,
            initial="add",
            widget=forms.Select(attrs={"class": "form-select"}),
        )
        amount = TomanField(label="مبلغ (تومان)", min_value=10)
        mark_done_if_reached = forms.BooleanField(
            label="در صورت رسیدن به مبلغ هدف، وضعیت به «رسیده» تغییر یابد",
            required=False,
            initial=True,
            widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
        )


# ==================== فرم‌های گام ۸: کاتالوگ محصولات مالی و خرید پیش از خرید ====================


class FinancialProductForm(forms.ModelForm):
    min_amount = TomanField(
        label="حداقل مبلغ (تومان)",
        required=False,
        min_value=0,
    )
    max_amount = TomanField(
        label="حداکثر مبلغ (تومان)",
        required=False,
        min_value=0,
    )
    min_monthly_income = TomanField(
        label="حداقل درآمد ماهانه موردنیاز (تومان)",
        required=False,
        min_value=0,
    )
    monthly_premium = TomanField(
        label="حق بیمه ماهانه (تومان)",
        required=False,
        min_value=0,
    )
    covered_events = forms.MultipleChoiceField(
        label="رویدادهای تحت پوشش (ویژهٔ بیمه در آزمون ضربهٔ زندگی)",
        choices=LifeEventKind.choices,
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )

    class Meta:
        model = FinancialProduct
        fields = [
            "kind",
            "name",
            "provider",
            "annual_rate",
            "min_amount",
            "max_amount",
            "min_months",
            "max_months",
            "waiting_months",
            "deposit_multiplier",
            "min_monthly_income",
            "monthly_premium",
            "risk_level",
            "covered_events",
            "is_sponsored",
            "disclosure_note",
            "is_active",
        ]
        widgets = {
            "kind": forms.Select(attrs={"class": "form-select"}),
            "name": forms.TextInput(attrs={"class": "form-control", "placeholder": "مثلاً وام سپرده‌گذاری ۴ ماهه"}),
            "provider": forms.TextInput(attrs={"class": "form-control", "placeholder": "مثلاً بانک ملت، بیمه سامان..."}),
            "annual_rate": forms.NumberInput(attrs={"class": "form-control", "dir": "ltr", "step": "0.1", "min": "0"}),
            "min_months": forms.NumberInput(attrs={"class": "form-control", "dir": "ltr", "min": "1", "max": "240"}),
            "max_months": forms.NumberInput(attrs={"class": "form-control", "dir": "ltr", "min": "1", "max": "240"}),
            "waiting_months": forms.NumberInput(attrs={"class": "form-control", "dir": "ltr", "min": "0", "max": "60"}),
            "deposit_multiplier": forms.NumberInput(
                attrs={"class": "form-control", "dir": "ltr", "step": "0.1", "min": "0"}
            ),
            "risk_level": forms.Select(attrs={"class": "form-select"}),
            "is_sponsored": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "disclosure_note": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "مثلاً همزاد بابت معرفی این صندوق کارمزد همکاری دریافت می‌کند.",
                }
            ),
            "is_active": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields["covered_events"].initial = self.instance.covered_events or []

    def clean_min_amount(self):
        return self.cleaned_data.get("min_amount") or 0

    def clean_min_monthly_income(self):
        return self.cleaned_data.get("min_monthly_income") or 0

    def clean_monthly_premium(self):
        return self.cleaned_data.get("monthly_premium") or 0

    def clean_covered_events(self):
        return list(self.cleaned_data.get("covered_events") or [])

    def clean(self):
        cd = super().clean()
        min_amt, max_amt = cd.get("min_amount") or 0, cd.get("max_amount")
        if max_amt is not None and max_amt < min_amt:
            self.add_error("max_amount", "حداکثر مبلغ نمی‌تواند کمتر از حداقل مبلغ باشد.")

        min_m, max_m = cd.get("min_months"), cd.get("max_months")
        if min_m and max_m and max_m < min_m:
            self.add_error("max_months", "حداکثر مدت نمی‌تواند کمتر از حداقل مدت باشد.")

        if cd.get("is_sponsored") and not (cd.get("disclosure_note") or "").strip():
            self.add_error("disclosure_note", "برای محصولات دارای همکاری تبلیغاتی، ذکر توضیح شفافیت الزامی است.")

        return cd


class PurchaseCheckForm(forms.ModelForm):
    amount = TomanField(
        label="مبلغ کل خرید (تومان)",
        min_value=10,
    )
    installment_months = forms.IntegerField(
        label="تعداد اقساط (۰ یعنی نقدی)",
        min_value=0,
        max_value=60,
        initial=0,
        required=False,
        widget=forms.NumberInput(attrs={"class": "form-control", "dir": "ltr", "min": "0", "max": "60"}),
    )

    class Meta:
        model = PurchaseCheck
        fields = ["title", "amount", "installment_months", "category", "impacted_goal"]
        widgets = {
            "title": forms.TextInput(
                attrs={"class": "form-control", "placeholder": "مثلاً گوشی موبایل جدید، ساعت هوشمند، سفر آخر هفته..."}
            ),
            "category": forms.Select(attrs={"class": "form-select"}),
            "impacted_goal": forms.Select(attrs={"class": "form-select"}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = Category.objects.filter(direction=Direction.OUT).order_by(
            "is_essential", "name"
        )
        self.fields["category"].required = False
        self.fields["category"].empty_label = "— انتخاب دسته‌بندی (اختیاری) —"

        if user is not None:
            self.fields["impacted_goal"].queryset = Goal.objects.filter(
                user=user, status=Goal.Status.ACTIVE
            ).order_by("priority", "id")
        else:
            self.fields["impacted_goal"].queryset = Goal.objects.none()
        self.fields["impacted_goal"].required = False
        self.fields["impacted_goal"].empty_label = "— بدون اتصال به هدف خاص —"

    def clean_installment_months(self):
        return self.cleaned_data.get("installment_months") or 0


# ==================== فرم‌های گام ۹: کارنامهٔ دقت همزاد (ForecastAudit) ====================


AUDIT_JALALI_MONTH_CHOICES = [
    (1, "فروردین"),
    (2, "اردیبهشت"),
    (3, "خرداد"),
    (4, "تیر"),
    (5, "مرداد"),
    (6, "شهریور"),
    (7, "مهر"),
    (8, "آبان"),
    (9, "آذر"),
    (10, "دی"),
    (11, "بهمن"),
    (12, "اسفند"),
]


class ForecastAuditForm(forms.ModelForm):
    jalali_month = forms.TypedChoiceField(
        label="ماه جلالی",
        choices=AUDIT_JALALI_MONTH_CHOICES,
        coerce=int,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    predicted_p10 = TomanField(
        label="پیش‌بینی بدبینانه p10 (تومان)",
        allow_negative=True,
    )
    predicted_p50 = TomanField(
        label="پیش‌بینی میانه p50 (تومان)",
        allow_negative=True,
    )
    predicted_p90 = TomanField(
        label="پیش‌بینی خوش‌بینانه p90 (تومان)",
        allow_negative=True,
    )
    actual_balance = TomanField(
        label="موجودی واقعی پایان ماه (تومان)",
        allow_negative=True,
    )

    class Meta:
        model = ForecastAudit
        fields = [
            "jalali_year",
            "jalali_month",
            "scenario",
            "predicted_p10",
            "predicted_p50",
            "predicted_p90",
            "actual_balance",
            "drift_reason",
        ]
        widgets = {
            "jalali_year": forms.NumberInput(
                attrs={"class": "form-control", "dir": "ltr", "min": "1390", "max": "1500"}
            ),
            "scenario": forms.Select(attrs={"class": "form-select"}),
            "drift_reason": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "مثلاً هزینهٔ غیرمنتظرهٔ تعمیر خودرو یا واریز پاداش...",
                }
            ),
        }

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        today_j = jdatetime.date.fromgregorian(date=timezone.localdate())
        if not (self.instance and self.instance.pk):
            self.fields["jalali_year"].initial = today_j.year
            self.fields["jalali_month"].initial = today_j.month

        if user is not None:
            self.fields["scenario"].queryset = Scenario.objects.filter(user=user).order_by(
                "-is_selected", "-is_baseline", "-created_at"
            )
        else:
            self.fields["scenario"].queryset = Scenario.objects.none()
        self.fields["scenario"].required = False
        self.fields["scenario"].empty_label = "— بدون اتصال به مسیر خاص —"

    def clean(self):
        cd = super().clean()
        jy = cd.get("jalali_year")
        jm = cd.get("jalali_month")

        if self.user and jy and jm:
            qs = ForecastAudit.objects.filter(user=self.user, jalali_year=jy, jalali_month=jm)
            if self.instance and self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise forms.ValidationError(
                    f"برای ماه {jy}/{jm:02d} قبلاً ارزیابی دقت ثبت شده است؛ می‌توانید همان رکورد را ویرایش کنید."
                )

        p10 = cd.get("predicted_p10")
        p50 = cd.get("predicted_p50")
        p90 = cd.get("predicted_p90")
        if p10 is not None and p90 is not None and p10 > p90:
            self.add_error("predicted_p90", "پیش‌بینی خوش‌بینانه (p90) نمی‌تواند کمتر از بدبینانه (p10) باشد.")
        if p10 is not None and p50 is not None and p50 < p10:
            self.add_error("predicted_p50", "پیش‌بینی میانه (p50) نباید کمتر از بدبینانه (p10) باشد.")
        if p50 is not None and p90 is not None and p50 > p90:
            self.add_error("predicted_p50", "پیش‌بینی میانه (p50) نباید بیشتر از خوش‌بینانه (p90) باشد.")

        return cd


class ForecastAuditGenerateForm(forms.Form):
    jalali_year = forms.IntegerField(
        label="سال جلالی",
        min_value=1390,
        max_value=1500,
        widget=forms.NumberInput(attrs={"class": "form-control form-control-sm", "dir": "ltr"}),
    )
    jalali_month = forms.TypedChoiceField(
        label="ماه جلالی",
        choices=AUDIT_JALALI_MONTH_CHOICES,
        coerce=int,
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )
    actual_balance = TomanField(
        label="موجودی واقعی پایان ماه (اختیاری — خالی = مجموع فعلی حساب‌ها)",
        required=False,
        allow_negative=True,
        widget=TomanInput(
            attrs={"class": "form-control-sm", "placeholder": "خالی = مجموع فعلی حساب‌ها"},
            allow_negative=True,
        ),
    )
    drift_reason = forms.CharField(
        label="علت احتمالی اختلاف (اختیاری)",
        max_length=200,
        required=False,
        widget=forms.TextInput(
            attrs={"class": "form-control form-control-sm", "placeholder": "مثلاً سفر، پاداش یا خرید پیش‌بینی‌نشده"}
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        today_j = jdatetime.date.fromgregorian(date=timezone.localdate())
        self.fields["jalali_year"].initial = today_j.year
        self.fields["jalali_month"].initial = today_j.month