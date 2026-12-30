import datetime
import re

import jdatetime
from jalali_date.fields import JalaliDateField

from django import forms
from django.contrib.auth.password_validation import validate_password

from .models import User

FA = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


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
    def format_value(self, value):
        if isinstance(value, datetime.date):
            return jdatetime.date.fromgregorian(date=value).strftime("%Y/%m/%d")
        return super().format_value(value)


class BirthDateField(JalaliDateField):
    def to_python(self, value):
        if isinstance(value, str):
            value = value.translate(FA).strip().replace("/", "-")
        return super().to_python(value)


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
