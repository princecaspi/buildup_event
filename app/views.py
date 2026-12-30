from functools import wraps

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm, SetPasswordForm
from django.core.cache import cache
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from .forms import CodeForm, PasswordForm, PhoneForm, ProfileForm, RegisterForm
from .models import User
from .otp import send_otp, verify_otp


def page(request, form, title, button, **extra):
    return render(request, "accounts/page.html", {"form": form, "title": title, "button": button, **extra})


def need_phone(view):
    @wraps(view)
    def wrapper(request):
        if request.user.is_authenticated:
            return redirect("accounts:profile")
        if "phone" not in request.session:
            return redirect("accounts:start")
        return view(request)
    return wrapper


def start_otp(request, purpose):
    request.session["purpose"] = purpose
    request.session.pop("verified", None)
    request.session.pop("debug_code", None)
    if not send_otp(request, request.session["phone"], purpose):
        messages.info(request, "کد قبلاً ارسال شده؛ برای کد جدید یک دقیقه صبر کنید.")
    return redirect("accounts:verify")


def start(request):
    if request.user.is_authenticated:
        return redirect("accounts:profile")
    form = PhoneForm(request.POST or None)
    if form.is_valid():
        phone = form.cleaned_data["phone"]
        request.session["phone"] = phone
        if User.objects.filter(phone=phone).exists():
            return redirect("accounts:password")
        return start_otp(request, "register")
    return page(request, form, "ورود یا ثبت‌نام", "ادامه")


@need_phone
def password(request):
    phone = request.session["phone"]
    if not User.objects.filter(phone=phone).exists():
        return redirect("accounts:start")
    form = PasswordForm(request.POST or None)
    if form.is_valid():
        key = f"login-fail:{phone}"
        fails = cache.get(key, 0)
        user = None if fails >= 5 else authenticate(request, username=phone, password=form.cleaned_data["password"])
        if user:
            cache.delete(key)
            login(request, user)
            return redirect("accounts:profile")
        cache.set(key, fails + 1, 900)
        form.add_error(None, "تلاش زیاد؛ با رمز یک‌بارمصرف وارد شوید." if fails >= 5 else "رمز عبور نادرست است.")
    return page(request, form, "رمز عبور را وارد کنید", "ورود", username=phone, options=True)


@require_POST
@need_phone
def request_otp(request):
    purpose = request.POST.get("purpose")
    exists = User.objects.filter(phone=request.session["phone"]).exists()
    if purpose not in ("login", "reset", "register") or exists == (purpose == "register"):
        return redirect("accounts:start")
    return start_otp(request, purpose)


@need_phone
def verify(request):
    phone, purpose = request.session["phone"], request.session.get("purpose")
    if not purpose:
        return redirect("accounts:start")
    form = CodeForm(request.POST or None)
    if form.is_valid():
        if verify_otp(phone, purpose, form.cleaned_data["code"]):
            request.session.pop("debug_code", None)
            if purpose == "login":
                user = User.objects.filter(phone=phone, is_active=True).first()
                if not user:
                    return redirect("accounts:start")
                login(request, user)
                return redirect("accounts:profile")
            request.session["verified"] = purpose
            return redirect("accounts:register" if purpose == "register" else "accounts:reset")
        form.add_error("code", "کد نادرست یا منقضی شده است.")
    return page(request, form, "کد تأیید", "تأیید کد", subtitle=f"کد ارسال‌شده به {phone}",
                debug_code=request.session.get("debug_code"), resend=purpose)


@need_phone
def register(request):
    phone = request.session["phone"]
    if request.session.get("verified") != "register" or User.objects.filter(phone=phone).exists():
        return redirect("accounts:start")
    form = RegisterForm(request.POST or None, instance=User(phone=phone))
    if form.is_valid():
        user = form.save(commit=False)
        user.set_password(form.cleaned_data["password1"])
        user.save()
        login(request, user)
        messages.success(request, "حساب شما ساخته شد.")
        return redirect("accounts:profile")
    return page(request, form, "تکمیل ثبت‌نام", "ساخت حساب", username=phone)


@need_phone
def reset(request):
    user = User.objects.filter(phone=request.session["phone"], is_active=True).first()
    if request.session.get("verified") != "reset" or not user:
        return redirect("accounts:start")
    form = SetPasswordForm(user, request.POST or None)
    if form.is_valid():
        form.save()
        cache.delete(f"login-fail:{user.phone}")
        login(request, user)
        messages.success(request, "رمز عبور تغییر کرد.")
        return redirect("accounts:profile")
    return page(request, form, "رمز جدید", "ذخیره رمز", username=user.phone)


@login_required
def profile(request):
    user = User.objects.get(pk=request.user.pk)
    form = ProfileForm(request.POST or None, instance=user)
    if form.is_valid():
        form.save()
        messages.success(request, "تغییرات ذخیره شد.")
        return redirect("accounts:profile")
    return page(request, form, "پروفایل من", "ذخیره تغییرات", subtitle=user.phone, account=True)


@login_required
def change_password(request):
    form = PasswordChangeForm(request.user, request.POST or None)
    if form.is_valid():
        update_session_auth_hash(request, form.save())
        messages.success(request, "رمز عبور تغییر کرد.")
        return redirect("accounts:profile")
    return page(request, form, "تغییر رمز عبور", "تغییر رمز", username=request.user.phone)


@require_POST
def sign_out(request):
    logout(request)
    return redirect("accounts:start")