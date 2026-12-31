import datetime
from decimal import Decimal
import re

import jdatetime
from jalali_date.fields import JalaliDateField

from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import User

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
