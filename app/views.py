from functools import wraps

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm, SetPasswordForm
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import (
    BalanceAdjustForm,
    BankAccountForm,
    CategoryForm,
    CodeForm,
    FinancialProfileForm,
    MerchantRuleForm,
    OnboardingAccountFormSet,
    OnboardingGoalForm,
    OnboardingStep1Form,
    PasswordForm,
    PhoneForm,
    ProfileForm,
    RegisterForm,
)
from .models import (
    BankAccount,
    Category,
    Consent,
    Direction,
    FinancialProfile,
    Goal,
    MerchantRule,
    User,
    normalize_persian,
)

from .otp import send_otp, verify_otp


from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import (
    BalanceAdjustForm,
    BankAccountForm,
    CategoryForm,
    CodeForm,
    FinancialProfileForm,
    MerchantRuleForm,
    OnboardingAccountFormSet,
    OnboardingGoalForm,
    OnboardingStep1Form,
    PasswordForm,
    PhoneForm,
    ProfileForm,
    RegisterForm,
)
from .models import (
    BankAccount,
    Category,
    Consent,
    Direction,
    FinancialProfile,
    Goal,
    MerchantRule,
    User,
    normalize_persian,
)
DEMO_SARA_PHONE = "09120000000"

CONSENT_DESCRIPTIONS = {
    Consent.Kind.BANK_API: {
        "title": "اتصال به API بانک (شبیه‌ساز در دمو)",
        "desc": "دریافت خودکار مانده و گردش حساب بدون ذخیرهٔ رمز دوم یا اطلاعات ورود.",
        "icon": "bi-bank",
    },
    Consent.Kind.SMS: {
        "title": "تحلیل پیامک‌های بانکی",
        "desc": "خواندن و دسته‌بندی پیامک‌های واریز و برداشت که شما وارد می‌کنید.",
        "icon": "bi-chat-left-text",
    },
    Consent.Kind.STATEMENT: {
        "title": "بارگذاری فایل صورت‌حساب",
        "desc": "استخراج تراکنش‌ها از فایل‌های صورت‌حساب و ادغام هوشمند تکراری‌ها.",
        "icon": "bi-file-earmark-spreadsheet",
    },
    Consent.Kind.PEER_DATA: {
        "title": "مقایسهٔ ناشناس با افراد مشابه",
        "desc": "استفاده از آمار گروهی و کاملاً ناشناس برای بهبود دقت پیش‌بینی کاربران تازه‌وارد.",
        "icon": "bi-people",
    },
}


def _after_login_redirect(user):
    """هدایت هوشمند پس از ورود: اگر شروع کار کامل نشده به ویزارد، وگرنه به داشبورد."""
    profile_obj, _ = FinancialProfile.objects.get_or_create(user=user)
    if not profile_obj.onboarding_completed:
        return redirect("accounts:onboarding_step", step=1)
    return redirect("accounts:dashboard")


def page(request, form, title, button, **extra):
    return render(request, "accounts/page.html", {"form": form, "title": title, "button": button, **extra})


def need_phone(view):
    @wraps(view)
    def wrapper(request):
        if request.user.is_authenticated:
            return _after_login_redirect(request.user)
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
        return _after_login_redirect(request.user)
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
            return _after_login_redirect(user)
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
                return _after_login_redirect(user)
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
        messages.success(request, "حساب شما ساخته شد. بیایید در ۴ قدم کوتاه همزاد را آماده کنیم.")
        return _after_login_redirect(user)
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
        return _after_login_redirect(user)
    return page(request, form, "رمز جدید", "ذخیره رمز", username=user.phone)


@login_required
def profile(request):
    user = User.objects.get(pk=request.user.pk)
    form = ProfileForm(request.POST or None, instance=user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "مشخصات هویتی ذخیره شد.")
        return redirect("accounts:profile")
    return render(
        request,
        "accounts/profile/identity.html",
        {"form": form, "active_profile_tab": "identity"},
    )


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
    messages.info(request, "با موفقیت از حساب کاربری خارج شدید.")
    return redirect("accounts:landing")

# ==================== ویوهای گام ۲: فرود، دمو، ویزارد شروع کار، پروفایل مالی و رضایت‌ها ====================


def landing_view(request):
    sara_available = User.objects.filter(phone=DEMO_SARA_PHONE).exists()
    return render(
        request,
        "accounts/landing.html",
        {
            "sara_available": sara_available,
            "sara_phone": DEMO_SARA_PHONE,
        },
    )


@require_POST
def demo_sara_login_view(request):
    sara = User.objects.filter(phone=DEMO_SARA_PHONE).first()
    if not sara:
        messages.warning(
            request,
            "اکانت دموی سارا هنوز ساخته نشده است. دستور python manage.py seed_hamzad را اجرا کنید.",
        )
        return redirect("accounts:landing")

    login(request, sara, backend="django.contrib.auth.backends.ModelBackend")
    messages.success(request, "با اکانت دموی سارا وارد شدید. همهٔ داده‌های نمونه آمادهٔ بررسی است.")
    return redirect("accounts:dashboard")


@login_required
def onboarding_step_view(request, step: int):
    if step not in (1, 2, 3, 4):
        return redirect("accounts:onboarding_step", step=1)

    user = request.user
    profile_obj, _ = FinancialProfile.objects.get_or_create(user=user)
    context = {
        "step": step,
        "total_steps": 4,
        "progress_pct": step * 25,
        "consent_meta": CONSENT_DESCRIPTIONS,
    }

    # --- مرحله ۱: نام و رضایت‌های دسترسی ---
    if step == 1:
        active_kinds = list(
            Consent.objects.filter(user=user, revoked_at__isnull=True).values_list("kind", flat=True)
        )
        initial = {
            "first_name": user.first_name,
            "last_name": user.last_name,
            "consents": active_kinds or [Consent.Kind.SMS, Consent.Kind.PEER_DATA],
        }
        form = OnboardingStep1Form(request.POST or None, initial=initial)
        if request.method == "POST" and form.is_valid():
            with transaction.atomic():
                user.first_name = form.cleaned_data["first_name"].strip()
                user.last_name = form.cleaned_data["last_name"].strip()
                user.save(update_fields=["first_name", "last_name"])

                selected = set(form.cleaned_data["consents"])
                now = timezone.now()
                Consent.objects.filter(user=user, revoked_at__isnull=True).exclude(kind__in=selected).update(
                    revoked_at=now
                )
                for kind in selected:
                    if not Consent.objects.filter(user=user, kind=kind, revoked_at__isnull=True).exists():
                        Consent.objects.create(user=user, kind=kind)

            return redirect("accounts:onboarding_step", step=2)

        context["form"] = form
        context["selected_consents"] = form["consents"].value() or []

    # --- مرحله ۲: پروفایل مالی ---
    elif step == 2:
        form = FinancialProfileForm(request.POST or None, instance=profile_obj)
        if request.method == "POST" and form.is_valid():
            form.save()
            return redirect("accounts:onboarding_step", step=3)
        context["form"] = form

    # --- مرحله ۳: افزودن حساب‌ها ---
    elif step == 3:
        existing_accounts = user.bank_accounts.all()
        if request.method == "POST":
            if "skip_step" in request.POST:
                return redirect("accounts:onboarding_step", step=4)

            formset = OnboardingAccountFormSet(request.POST, prefix="acc")
            if formset.is_valid():
                now = timezone.now()
                created_count = 0
                with transaction.atomic():
                    for f in formset:
                        if not f.cleaned_data or f.cleaned_data.get("DELETE"):
                            continue
                        BankAccount.objects.create(
                            user=user,
                            title=f.cleaned_data["title"],
                            bank_name=f.cleaned_data.get("bank_name", ""),
                            last4=f.cleaned_data.get("last4", ""),
                            kind=f.cleaned_data["kind"],
                            source=f.cleaned_data["source"],
                            balance=f.cleaned_data.get("balance", 0),
                            balance_updated_at=now,
                        )
                        created_count += 1
                if created_count:
                    messages.success(request, f"{created_count} حساب با موفقیت ثبت شد.")
                return redirect("accounts:onboarding_step", step=4)
        else:
            formset = OnboardingAccountFormSet(prefix="acc")

        context["formset"] = formset
        context["existing_accounts"] = existing_accounts

    # --- مرحله ۴: ساخت اولین هدف ---
    elif step == 4:
        existing_goals = user.goals.all()
        if request.method == "POST":
            if "skip_step" in request.POST:
                profile_obj.onboarding_completed = True
                profile_obj.save(update_fields=["onboarding_completed"])
                messages.success(request, "راه‌اندازی همزاد کامل شد! خوش آمدید.")
                return redirect("accounts:dashboard")

            form = OnboardingGoalForm(request.POST)
            if form.is_valid():
                goal = form.save(commit=False)
                goal.user = user
                goal.priority = existing_goals.count() + 1
                goal.save()

                profile_obj.onboarding_completed = True
                profile_obj.save(update_fields=["onboarding_completed"])
                messages.success(request, f"هدف «{goal.title}» ثبت شد و همزاد آمادهٔ همراهی با شماست.")
                return redirect("accounts:dashboard")
        else:
            form = OnboardingGoalForm()

        context["form"] = form
        context["existing_goals"] = existing_goals

    return render(request, "accounts/onboarding/wizard.html", context)


@login_required
def financial_profile_view(request):
    profile_obj, _ = FinancialProfile.objects.get_or_create(user=request.user)
    form = FinancialProfileForm(request.POST or None, instance=profile_obj)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "پروفایل مالی شما با موفقیت به‌روزرسانی شد.")
        return redirect("accounts:financial_profile")

    return render(
        request,
        "accounts/profile/financial.html",
        {"form": form, "active_profile_tab": "financial"},
    )


@login_required
def consents_view(request):
    active_map = {
        c.kind: c for c in Consent.objects.filter(user=request.user, revoked_at__isnull=True)
    }
    consent_cards = []
    for kind, label in Consent.Kind.choices:
        meta = CONSENT_DESCRIPTIONS.get(kind, {"title": label, "desc": "", "icon": "bi-shield"})
        consent_cards.append(
            {
                "kind": kind,
                "label": label,
                "title": meta["title"],
                "desc": meta["desc"],
                "icon": meta["icon"],
                "active_obj": active_map.get(kind),
            }
        )

    consent_history = Consent.objects.filter(user=request.user).order_by("-granted_at")
    return render(
        request,
        "accounts/profile/consents.html",
        {
            "consent_cards": consent_cards,
            "consent_history": consent_history,
            "active_profile_tab": "consents",
        },
    )


@login_required
@require_POST
def consent_grant_view(request, kind: str):
    valid_kinds = {k for k, _ in Consent.Kind.choices}
    if kind not in valid_kinds:
        messages.error(request, "نوع رضایت نامعتبر است.")
        return redirect("accounts:consents")

    with transaction.atomic():
        if not Consent.objects.filter(user=request.user, kind=kind, revoked_at__isnull=True).exists():
            Consent.objects.create(user=request.user, kind=kind)
            messages.success(request, "رضایت دسترسی با موفقیت فعال شد.")
        else:
            messages.info(request, "این رضایت از قبل فعال است.")

    return redirect("accounts:consents")


@login_required
@require_POST
def consent_revoke_view(request, pk: int):
    consent = get_object_or_404(Consent, pk=pk, user=request.user, revoked_at__isnull=True)
    consent.revoke()
    messages.warning(request, f"رضایت «{consent.get_kind_display()}» لغو شد.")
    return redirect("accounts:consents")


@login_required
def dashboard_view(request):
    """داشبورد موقت برای تست کامل گام ۲؛ در گام ۹ با داشبورد صبحگاهی کامل جایگزین می‌شود."""
    profile_obj, _ = FinancialProfile.objects.get_or_create(user=request.user)
    total_balance = sum(request.user.bank_accounts.values_list("balance", flat=True))
    return render(
        request,
        "accounts/dashboard/placeholder.html",
        {
            "profile": profile_obj,
            "total_balance": total_balance,
            "accounts_count": request.user.bank_accounts.count(),
            "goals_count": request.user.goals.count(),
            "active_consents_count": Consent.objects.filter(
                user=request.user, revoked_at__isnull=True
            ).count(),
        },
    )

# ==================== ویوهای گام ۳: حساب‌ها، دسته‌بندی‌ها و قوانین پذیرنده ====================


@login_required
def account_list_view(request):
    accounts = (
        BankAccount.objects.filter(user=request.user)
        .annotate(tx_count=Count("transactions"))
        .order_by("-status", "kind", "title")
    )

    totals = {
        "all": 0,
        "bank": 0,
        "savings": 0,
        "cash": 0,
        "idle_pool": 0,
    }
    for acc in accounts:
        totals["all"] += acc.balance
        if acc.kind == BankAccount.Kind.BANK:
            totals["bank"] += acc.balance
        elif acc.kind == BankAccount.Kind.SAVINGS:
            totals["savings"] += acc.balance
        elif acc.kind == BankAccount.Kind.CASH:
            totals["cash"] += acc.balance
        if acc.include_in_idle_cash and acc.status == BankAccount.Status.ACTIVE:
            totals["idle_pool"] += acc.balance

    return render(
        request,
        "accounts/bank_accounts/list.html",
        {
            "accounts": accounts,
            "totals": totals,
            "adjust_form": BalanceAdjustForm(),
        },
    )


@login_required
def account_create_view(request):
    form = BankAccountForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        acc = form.save(commit=False)
        acc.user = request.user
        acc.balance_updated_at = timezone.now()
        acc.save()
        messages.success(request, f"حساب «{acc.title}» با موفقیت ایجاد شد.")
        return redirect("accounts:account_list")

    return render(
        request,
        "accounts/bank_accounts/form.html",
        {"form": form, "is_edit": False},
    )


@login_required
def account_edit_view(request, pk: int):
    acc = get_object_or_404(BankAccount, pk=pk, user=request.user)
    old_balance = acc.balance
    form = BankAccountForm(request.POST or None, instance=acc)
    if request.method == "POST" and form.is_valid():
        updated = form.save(commit=False)
        if updated.balance != old_balance:
            updated.balance_updated_at = timezone.now()
        updated.save()
        messages.success(request, f"تغییرات حساب «{updated.title}» ذخیره شد.")
        return redirect("accounts:account_list")

    return render(
        request,
        "accounts/bank_accounts/form.html",
        {"form": form, "account": acc, "is_edit": True},
    )


@login_required
@require_POST
def account_toggle_status_view(request, pk: int):
    acc = get_object_or_404(BankAccount, pk=pk, user=request.user)
    if acc.status == BankAccount.Status.ACTIVE:
        acc.status = BankAccount.Status.DISCONNECTED
        messages.warning(request, f"وضعیت حساب «{acc.title}» به قطع تغییر یافت.")
    else:
        acc.status = BankAccount.Status.ACTIVE
        messages.success(request, f"حساب «{acc.title}» دوباره فعال شد.")
    acc.save(update_fields=["status"])
    return redirect("accounts:account_list")


@login_required
@require_POST
def account_adjust_balance_view(request, pk: int):
    acc = get_object_or_404(BankAccount, pk=pk, user=request.user)
    form = BalanceAdjustForm(request.POST)
    if form.is_valid():
        acc.balance = form.cleaned_data["balance"]
        acc.balance_updated_at = timezone.now()
        acc.save(update_fields=["balance", "balance_updated_at"])
        messages.success(request, f"موجودی حساب «{acc.title}» به‌روزرسانی شد.")
    else:
        messages.error(request, "مبلغ واردشده معتبر نیست.")
    return redirect("accounts:account_list")


@login_required
@require_POST
def account_delete_view(request, pk: int):
    acc = get_object_or_404(BankAccount, pk=pk, user=request.user)
    title = acc.title
    acc.delete()
    messages.warning(request, f"حساب «{title}» و تراکنش‌های متصل به آن حذف شدند.")
    return redirect("accounts:account_list")


# -------------------- دسته‌بندی‌ها --------------------


@login_required
def category_list_view(request):
    active_tab = request.GET.get("tab", Direction.OUT)
    if active_tab not in (Direction.OUT, Direction.IN):
        active_tab = Direction.OUT

    base_qs = (
        Category.objects.select_related("parent")
        .annotate(
            user_tx_count=Count("transactions", filter=Q(transactions__account__user=request.user), distinct=True),
            children_count=Count("children", distinct=True),
            user_rule_count=Count("merchantrule", filter=Q(merchantrule__user=request.user), distinct=True),
            user_budget_count=Count("budget", filter=Q(budget__user=request.user), distinct=True),
        )
        .order_by("parent_id", "-is_essential", "name")
    )

    out_categories = [c for c in base_qs if c.direction == Direction.OUT]
    in_categories = [c for c in base_qs if c.direction == Direction.IN]

    return render(
        request,
        "accounts/categories/list.html",
        {
            "active_tab": active_tab,
            "out_categories": out_categories,
            "in_categories": in_categories,
        },
    )


@login_required
def category_create_view(request):
    initial = {}
    if request.GET.get("direction") in (Direction.IN, Direction.OUT):
        initial["direction"] = request.GET["direction"]

    form = CategoryForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        cat = form.save()
        messages.success(request, f"دسته‌بندی «{cat.name}» ساخته شد.")
        return redirect(f"{redirect('accounts:category_list').url}?tab={cat.direction}")

    return render(
        request,
        "accounts/categories/form.html",
        {"form": form, "is_edit": False},
    )


@login_required
def category_edit_view(request, pk: int):
    cat = get_object_or_404(Category, pk=pk)
    form = CategoryForm(request.POST or None, instance=cat)
    if request.method == "POST" and form.is_valid():
        updated = form.save()
        messages.success(request, f"تغییرات دسته‌بندی «{updated.name}» ذخیره شد.")
        return redirect(f"{redirect('accounts:category_list').url}?tab={updated.direction}")

    return render(
        request,
        "accounts/categories/form.html",
        {"form": form, "category": cat, "is_edit": True},
    )


@login_required
@require_POST
def category_delete_view(request, pk: int):
    cat = get_object_or_404(Category, pk=pk)
    direction = cat.direction
    name = cat.name
    cat.delete()
    messages.warning(request, f"دسته‌بندی «{name}» حذف شد (تراکنش‌های مرتبط بدون دسته شدند).")
    return redirect(f"{redirect('accounts:category_list').url}?tab={direction}")


# -------------------- قوانین پذیرنده (حافظه یادگیری همزاد) --------------------


@login_required
def rule_list_view(request):
    q = (request.GET.get("q") or "").strip()
    category_id = request.GET.get("category") or ""

    rules = MerchantRule.objects.filter(user=request.user).select_related("category").order_by("-hit_count", "keyword")
    if q:
        norm_q = normalize_persian(q)
        rules = rules.filter(Q(keyword__icontains=norm_q) | Q(category__name__icontains=q))
    if category_id.isdigit():
        rules = rules.filter(category_id=int(category_id))

    categories = Category.objects.all().order_by("direction", "name")

    return render(
        request,
        "accounts/rules/list.html",
        {
            "rules": rules,
            "categories": categories,
            "q": q,
            "selected_category": category_id,
            "total_hits": sum(r.hit_count for r in rules),
        },
    )


@login_required
def rule_create_view(request):
    form = MerchantRuleForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        rule = form.save(commit=False)
        rule.user = request.user
        rule.save()
        messages.success(request, f"قانون «{rule.keyword} ← {rule.category.name}» ثبت شد.")
        return redirect("accounts:rule_list")

    return render(
        request,
        "accounts/rules/form.html",
        {"form": form, "is_edit": False},
    )


@login_required
def rule_edit_view(request, pk: int):
    rule = get_object_or_404(MerchantRule, pk=pk, user=request.user)
    form = MerchantRuleForm(request.POST or None, instance=rule, user=request.user)
    if request.method == "POST" and form.is_valid():
        updated = form.save()
        messages.success(request, f"قانون «{updated.keyword}» به‌روزرسانی شد.")
        return redirect("accounts:rule_list")

    return render(
        request,
        "accounts/rules/form.html",
        {"form": form, "rule": rule, "is_edit": True},
    )


@login_required
@require_POST
def rule_delete_view(request, pk: int):
    rule = get_object_or_404(MerchantRule, pk=pk, user=request.user)
    kw = rule.keyword
    rule.delete()
    messages.warning(request, f"قانون پذیرنده «{kw}» حذف شد.")
    return redirect("accounts:rule_list")


@login_required
@require_POST
def rule_test_api_view(request):
    """تست زندهٔ تطبیق قوانین یادگرفته‌شده روی یک متن پیامک یا شرح تراکنش."""
    raw_text = (request.POST.get("text") or "").strip()
    direction = (request.POST.get("direction") or "").strip()

    if not raw_text:
        return JsonResponse({"ok": False, "error": "لطفاً یک متن پیامک یا شرح تراکنش وارد کنید."}, status=400)

    norm_text = normalize_persian(raw_text)
    qs = MerchantRule.objects.filter(user=request.user).select_related("category")
    if direction in (Direction.IN, Direction.OUT):
        qs = qs.filter(Q(direction=direction) | Q(direction=""))

    matches = []
    for r in qs:
        if r.keyword and r.keyword in norm_text:
            # اولویت: تطابق دقیق جهت > طول نشانه (مثلاً «اسنپ فود» دقیق‌تر از «اسنپ») > تعداد استفاده
            priority = (1 if (direction and r.direction == direction) else 0, len(r.keyword), r.hit_count)
            matches.append((priority, r))

    matches.sort(key=lambda item: item[0], reverse=True)

    serialized = [
        {
            "id": r.pk,
            "keyword": r.keyword,
            "category_name": r.category.name,
            "category_icon": r.category.icon or "bi-tag",
            "direction_label": r.get_direction_display() if r.direction else "هر دو",
            "hit_count": r.hit_count,
        }
        for _, r in matches
    ]

    return JsonResponse(
        {
            "ok": True,
            "normalized_text": norm_text,
            "matched": bool(serialized),
            "best_match": serialized[0] if serialized else None,
            "all_matches": serialized,
        }
    )