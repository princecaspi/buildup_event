import datetime
from decimal import Decimal
from functools import wraps
import re

import jdatetime

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm, SetPasswordForm
from django.core.cache import cache
from django.core.management import call_command
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Case, Count, IntegerField, Q, Sum, Value, When
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .forms import (
    BalanceAdjustForm,
    BankAccountForm,
    BudgetForm,
    CategoryForm,
    CodeForm,
    CsvImportForm,
    FinancialProductForm,
    FinancialProfileForm,
    ForecastAuditForm,
    ForecastAuditGenerateForm,
    GoalContributeForm,
    GoalForm,
    LifeEventForm,
    MerchantRuleForm,
    OnboardingAccountFormSet,
    OnboardingGoalForm,
    OnboardingStep1Form,
    PasswordForm,
    PhoneForm,
    ProfileForm,
    PurchaseCheckForm,
    RecurringItemForm,
    RegisterForm,
    ScenarioActionForm,
    ScenarioForm,
    SmsImportForm,
    TransactionFilterForm,
    TransactionForm,
)
from .models import (
    Alert,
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
    RawRecord,
    Recommendation,
    RecurringItem,
    Scenario,
    ScenarioAction,
    SimulationResult,
    Transaction,
    User,
    add_jalali_months,
    aware_start_of_day,
    normalize_persian,
)
from .otp import send_otp, verify_otp
from .services.alerts import refresh_user_alerts
from .services.ingestion import (
    apply_balance_delta,
    categorize_transaction,
    detect_internal_transfer,
    import_statement_csv,
    ingest_raw_record,
    match_recurring_item,
    retry_raw_record,
    simulate_bank_api_sync,
)
from .services.peers import estimate_category_distributions
from .services.planning import (
    JALALI_MONTH_NAMES,
    detect_recurring_candidates,
    get_emergency_fund_benchmark,
    get_jalali_month_budgets,
    get_upcoming_recurring_items,
    shift_jalali_month,
)
from .services.purchase import evaluate_purchase_check
from .services.recommender import generate_recommendations
from .services.simulator import (
    calculate_loan_installment,
    ensure_baseline_scenario,
    run_scenario_simulation,
    simulate_30d_weather,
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

ALERT_ACTION_URL_MAP = {
    Alert.Kind.WEATHER: "accounts:scenario_compare",
    Alert.Kind.COLLISION: "accounts:recurring_list",
    Alert.Kind.BUDGET: "accounts:budget_list",
    Alert.Kind.IDLE_CASH: "accounts:recommendation_list",
    Alert.Kind.LEAK: "accounts:scenario_compare",
    Alert.Kind.COOLING_OFF: "accounts:purchase_check",
    Alert.Kind.REVIEW: "accounts:transaction_review",
}

SCENARIO_PALETTE = [
    "#0d6efd",  # آبی
    "#198754",  # سبز
    "#fd7e14",  # نارنجی
    "#6f42c1",  # بنفش
    "#dc3545",  # قرمز
    "#20c997",  # فیروزه‌ای
]


# ==================== توابع کمکی مشترک ====================


def _safe_next_url(request):
    next_url = request.POST.get("next") or request.GET.get("next")
    if next_url and url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return next_url
    return None


def _after_login_redirect(user):
    """هدایت هوشمند پس از ورود: اگر شروع کار کامل نشده به ویزارد، وگرنه به داشبورد."""
    profile_obj, _ = FinancialProfile.objects.get_or_create(user=user)
    if not profile_obj.onboarding_completed:
        return redirect("accounts:onboarding_step", step=1)
    return redirect("accounts:dashboard")


def _alert_action_url(kind: str) -> str:
    url_name = ALERT_ACTION_URL_MAP.get(kind, "accounts:alert_list")
    return reverse(url_name)


def _rial_to_toman_int(val: int) -> int:
    return int(round((val or 0) / 10))


def _get_latest_horizon(scenario: Scenario) -> int:
    latest = scenario.results.first()
    if latest and latest.horizon_months in (12, 24, 36):
        return latest.horizon_months
    return 12


def _ensure_scenario_result(scenario: Scenario) -> SimulationResult:
    res = scenario.results.first()
    if not res:
        res = run_scenario_simulation(scenario, horizon_months=12, runs=500, save=True)
    return res


def _learn_merchant_rule_from_tx(user, tx: Transaction, category: Category | None):
    """ثبت یا به‌روزرسانی قانون پذیرنده از روی انتخاب کاربر."""
    if not category:
        return
    raw_kw = (tx.merchant or tx.description or "").strip()
    kw = normalize_persian(raw_kw)[:100]
    if len(kw) < 2:
        return
    rule, created = MerchantRule.objects.get_or_create(
        user=user,
        keyword=kw,
        direction=tx.direction,
        defaults={"category": category, "hit_count": 1},
    )
    if not created and rule.category_id != category.pk:
        rule.category = category
        rule.save(update_fields=["category"])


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


# ==================== احراز هویت ====================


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
    return page(
        request,
        form,
        "کد تأیید",
        "تأیید کد",
        subtitle=f"کد ارسال‌شده به {phone}",
        debug_code=request.session.get("debug_code"),
        resend=purpose,
    )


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


# ==================== داشبورد صبحگاهی کامل (گام ۹) ====================


@login_required
def dashboard_view(request):
    """داشبورد صبحگاهی کامل همزاد: هواشناسی ۳۰ روزه، امتیاز آرامش، مهم‌ترین اقدام امروز و بینش‌ها."""
    user = request.user
    profile_obj, _ = FinancialProfile.objects.get_or_create(user=user)
    today = timezone.localdate()
    today_j = jdatetime.date.fromgregorian(date=today)

    # ۱. اطمینان از وجود سناریوی پایه/منتخب، هواشناسی ۳۰ روزه و هشدارهای تازه
    baseline = ensure_baseline_scenario(user)
    active_scenario = Scenario.objects.filter(user=user, is_selected=True).first() or baseline
    sim_result = _ensure_scenario_result(active_scenario)
    weather_info = simulate_30d_weather(user, scenario=active_scenario)
    refresh_user_alerts(user)

    # ۲. ردیف ۱: کل موجودی و خالص ماه جلالی جاری
    active_accounts = BankAccount.objects.filter(user=user, status=BankAccount.Status.ACTIVE)
    total_balance = active_accounts.aggregate(s=Sum("balance"))["s"] or 0
    accounts_count = BankAccount.objects.filter(user=user).count()

    month_agg = (
        Transaction.objects.for_user(user)
        .real_flow()
        .in_jalali_month(today_j.year, today_j.month)
        .aggregate(
            month_in=Sum("amount", filter=Q(direction=Direction.IN)),
            month_out=Sum("amount", filter=Q(direction=Direction.OUT)),
        )
    )
    month_in = month_agg["month_in"] or 0
    month_out = month_agg["month_out"] or 0
    month_net = month_in - month_out

    # ۳. ردیف ۱: امتیاز آرامش و سهم دادهٔ کاربر
    own_pct = round(sim_result.own_data_weight * 100)
    peer_pct = 100 - own_pct
    calm_breakdown = sim_result.calm_breakdown or {}

    # ۴. ردیف ۱: مهم‌ترین اقدام امروز (بالاترین Alert خوانده‌نشده بر اساس شدت و زمان)
    severity_rank = Case(
        When(severity=Alert.Severity.DANGER, then=Value(0)),
        When(severity=Alert.Severity.WARNING, then=Value(1)),
        default=Value(2),
        output_field=IntegerField(),
    )
    top_alert = (
        Alert.objects.filter(user=user, is_read=False)
        .annotate(sev_rank=severity_rank)
        .order_by("sev_rank", "-created_at")
        .first()
    )
    top_alert_url = _alert_action_url(top_alert.kind) if top_alert else reverse("accounts:scenario_compare")

    # ۵. ردیف ۲: صف «برای چه بود؟»، سررسیدهای ۱۴ روز آینده، و خریدهای پارک‌شدهٔ ۴۸ ساعته
    pending_review_qs = (
        Transaction.objects.for_user(user)
        .pending_review()
        .select_related("account", "category")
        .order_by("-occurred_at")
    )
    pending_review_total = pending_review_qs.count()
    pending_review_items = list(pending_review_qs[:4])

    upcoming_14d = get_upcoming_recurring_items(user, days=14)
    parked_purchases = list(
        PurchaseCheck.objects.filter(user=user, status=PurchaseCheck.Status.PARKED)
        .select_related("impacted_goal")
        .order_by("remind_at")[:4]
    )

    # ۶. ردیف ۳: نمودار مینی ۱۲ ماهه، ۳ بودجهٔ بحرانی، ۲ هدف اول و بینش پول خوابیده/نشت عادت
    monthly_slice = (sim_result.monthly or [])[:12]
    mini_chart = {
        "labels": [m["month"] for m in monthly_slice],
        "p10": [_rial_to_toman_int(m["p10"]) for m in monthly_slice],
        "p50": [_rial_to_toman_int(m["p50"]) for m in monthly_slice],
        "p90": [_rial_to_toman_int(m["p90"]) for m in monthly_slice],
        "real_p50": [_rial_to_toman_int(m["real_p50"]) for m in monthly_slice],
    }

    budget_data = get_jalali_month_budgets(user, today_j.year, today_j.month)
    top_budgets = budget_data["rows"][:3]

    top_goals = list(
        Goal.objects.filter(user=user, status=Goal.Status.ACTIVE)
        .order_by("priority", "id")[:2]
    )

    # کارت بینش پول خوابیده و نشت عادت
    emergency = get_emergency_fund_benchmark(user)
    idle_total = (
        active_accounts.filter(include_in_idle_cash=True).aggregate(s=Sum("balance"))["s"]
        or 0
    )
    excess_idle = max(0, idle_total - emergency["recommended_total"])
    idle_loss_3m = int(excess_idle * (0.35 / 4.0)) if excess_idle > 0 else 0

    start_3m = add_jalali_months(today, -3)
    top_leak = (
        Transaction.objects.for_user(user)
        .real_flow()
        .filter(
            direction=Direction.OUT,
            category__is_essential=False,
            occurred_at__gte=aware_start_of_day(start_3m),
        )
        .values("category__name", "category__icon")
        .annotate(total=Sum("amount"))
        .order_by("-total")
        .first()
    )
    leak_annual_est = int((top_leak["total"] / 3) * 12) if top_leak and top_leak["total"] else 0

    quick_tx_form = TransactionForm(user=user, initial={"direction": Direction.OUT})
    first_collision = weather_info["collision_dates"][0] if weather_info["collision_dates"] else None

    return render(
        request,
        "accounts/dashboard/index.html",
        {
            "profile": profile_obj,
            "today_jalali": f"{today_j.day} {JALALI_MONTH_NAMES.get(today_j.month, '')} {today_j.year}",
            "current_month_label": budget_data["month_label"],
            "total_balance": total_balance,
            "accounts_count": accounts_count,
            "month_in": month_in,
            "month_out": month_out,
            "month_net": month_net,
            "active_scenario": active_scenario,
            "sim_result": sim_result,
            "weather_info": weather_info,
            "first_collision": first_collision,
            "own_pct": own_pct,
            "peer_pct": peer_pct,
            "calm_breakdown": calm_breakdown,
            "top_alert": top_alert,
            "top_alert_url": top_alert_url,
            "pending_review_total": pending_review_total,
            "pending_review_items": pending_review_items,
            "upcoming_14d": upcoming_14d,
            "parked_purchases": parked_purchases,
            "mini_chart": mini_chart,
            "top_budgets": top_budgets,
            "budget_overall_pct": budget_data["overall_pct"],
            "top_goals": top_goals,
            "emergency": emergency,
            "excess_idle": excess_idle,
            "idle_loss_3m": idle_loss_3m,
            "top_leak": top_leak,
            "leak_annual_est": leak_annual_est,
            "quick_tx_form": quick_tx_form,
            "can_reset_demo": settings.DEBUG,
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


# ==================== ویوهای گام ۴: تراکنش‌ها، صف «برای چه بود؟» و مرکز ورود داده ====================


@login_required
def transaction_list_view(request):
    filter_form = TransactionFilterForm(request.GET or None, user=request.user)
    qs = (
        Transaction.objects.for_user(request.user)
        .select_related("account", "category", "recurring_item")
        .order_by("-occurred_at", "-id")
    )

    if filter_form.is_valid():
        cd = filter_form.cleaned_data
        q = (cd.get("q") or "").strip()
        if q:
            norm_q = normalize_persian(q)
            qs = qs.filter(
                Q(merchant__icontains=q)
                | Q(merchant__icontains=norm_q)
                | Q(description__icontains=q)
                | Q(note__icontains=q)
            )
        if cd.get("account"):
            qs = qs.filter(account=cd["account"])
        if cd.get("category"):
            qs = qs.filter(category=cd["category"])
        if cd.get("direction"):
            qs = qs.filter(direction=cd["direction"])
        if cd.get("needs_review_only"):
            qs = qs.filter(needs_review=True)
        if cd.get("hide_transfers"):
            qs = qs.real_flow()

        date_from, date_to = cd.get("date_from"), cd.get("date_to")
        if date_from or date_to:
            if date_from:
                qs = qs.filter(occurred_at__gte=aware_start_of_day(date_from))
            if date_to:
                next_day = date_to + datetime.timedelta(days=1)
                qs = qs.filter(occurred_at__lt=aware_start_of_day(next_day))
        elif cd.get("jyear") and cd.get("jmonth"):
            qs = qs.in_jalali_month(int(cd["jyear"]), int(cd["jmonth"]))
        elif cd.get("jyear"):
            qs = qs.in_jalali_year(int(cd["jyear"]))

    real_qs = qs.real_flow()
    agg = real_qs.aggregate(
        total_in=Sum("amount", filter=Q(direction=Direction.IN)),
        total_out=Sum("amount", filter=Q(direction=Direction.OUT)),
    )
    total_in = agg["total_in"] or 0
    total_out = agg["total_out"] or 0
    summary = {
        "total_in": total_in,
        "total_out": total_out,
        "net": total_in - total_out,
        "count": qs.count(),
    }

    paginator = Paginator(qs, 20)
    page_obj = paginator.get_page(request.GET.get("page"))

    query_params = request.GET.copy()
    query_params.pop("page", None)

    return render(
        request,
        "accounts/transactions/list.html",
        {
            "filter_form": filter_form,
            "page_obj": page_obj,
            "summary": summary,
            "query_string": query_params.urlencode(),
        },
    )


@login_required
def transaction_create_view(request):
    if not request.user.bank_accounts.exists():
        messages.warning(request, "ابتدا حداقل یک حساب بانکی یا نقدی بسازید.")
        return redirect("accounts:account_create")

    form = TransactionForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            tx = form.save(commit=False)
            tx.occurred_at = form.cleaned_data["occurred_at"]
            tx.source = DataSource.MANUAL

            if tx.category:
                tx.categorized_by = Transaction.CategorizedBy.USER
                tx.confidence = 100
                tx.needs_review = False
            else:
                cat, cat_by, conf = categorize_transaction(
                    request.user, tx.direction, tx.merchant, tx.description
                )
                tx.category = cat
                tx.categorized_by = cat_by
                tx.confidence = conf
                tx.needs_review = (conf < 75) or (cat is None)

            tx.recurring_item = match_recurring_item(
                request.user, tx.direction, tx.amount, tx.occurred_at
            )
            tx.save()

            if not tx.is_internal_transfer:
                detect_internal_transfer(tx)

            apply_balance_delta(tx.account, tx.direction, tx.amount, sign=1)

            if form.cleaned_data.get("learn_rule") and tx.category:
                _learn_merchant_rule_from_tx(request.user, tx, tx.category)

        messages.success(request, "تراکنش با موفقیت ثبت و موجودی حساب به‌روزرسانی شد.")
        next_url = _safe_next_url(request)
        if next_url:
            return redirect(next_url)
        return redirect("accounts:transaction_list")

    return render(
        request,
        "accounts/transactions/form.html",
        {"form": form, "is_edit": False},
    )


@login_required
def transaction_edit_view(request, pk: int):
    tx = get_object_or_404(Transaction, pk=pk, account__user=request.user)
    old_account = tx.account
    old_direction = tx.direction
    old_amount = tx.amount
    old_category_id = tx.category_id

    form = TransactionForm(request.POST or None, instance=tx, user=request.user)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            apply_balance_delta(old_account, old_direction, old_amount, sign=-1)

            updated = form.save(commit=False)
            updated.occurred_at = form.cleaned_data["occurred_at"]

            if updated.category_id and (updated.category_id != old_category_id or updated.needs_review):
                updated.categorized_by = Transaction.CategorizedBy.USER
                updated.confidence = 100
                updated.needs_review = False

            if not updated.is_internal_transfer and updated.transfer_pair_id:
                pair = updated.transfer_pair
                updated.transfer_pair = None
                pair.transfer_pair = None
                pair.is_internal_transfer = False
                pair.save(update_fields=["transfer_pair", "is_internal_transfer"])

            updated.save()

            target_account = BankAccount.objects.get(pk=updated.account_id)
            apply_balance_delta(target_account, updated.direction, updated.amount, sign=1)

            if form.cleaned_data.get("learn_rule") and updated.category:
                _learn_merchant_rule_from_tx(request.user, updated, updated.category)

        messages.success(request, "تغییرات تراکنش ذخیره شد.")
        return redirect("accounts:transaction_list")

    return render(
        request,
        "accounts/transactions/form.html",
        {"form": form, "tx": tx, "is_edit": True},
    )


@login_required
@require_POST
def transaction_delete_view(request, pk: int):
    tx = get_object_or_404(Transaction, pk=pk, account__user=request.user)
    with transaction.atomic():
        apply_balance_delta(tx.account, tx.direction, tx.amount, sign=-1)
        if tx.transfer_pair_id:
            pair = tx.transfer_pair
            tx.transfer_pair = None
            tx.save(update_fields=["transfer_pair"])
            pair.transfer_pair = None
            pair.is_internal_transfer = False
            pair.save(update_fields=["transfer_pair", "is_internal_transfer"])
        tx.delete()

    messages.warning(request, "تراکنش حذف شد و اثر آن به موجودی حساب برگشت.")
    return redirect("accounts:transaction_list")


@login_required
@require_POST
def transaction_toggle_transfer_view(request, pk: int):
    tx = get_object_or_404(Transaction, pk=pk, account__user=request.user)
    with transaction.atomic():
        if tx.is_internal_transfer:
            if tx.transfer_pair_id:
                pair = tx.transfer_pair
                tx.transfer_pair = None
                pair.transfer_pair = None
                pair.is_internal_transfer = False
                pair.save(update_fields=["transfer_pair", "is_internal_transfer"])
            tx.is_internal_transfer = False
            tx.save(update_fields=["is_internal_transfer", "transfer_pair"])
            messages.info(request, "تراکنش از حالت انتقال داخلی خارج شد.")
        else:
            tx.is_internal_transfer = True
            tx.needs_review = False
            tx.save(update_fields=["is_internal_transfer", "needs_review"])
            messages.success(request, "تراکنش به عنوان انتقال داخلی علامت‌گذاری شد (در جمع خرج/درآمد حساب نمی‌شود).")
    return redirect("accounts:transaction_list")


# -------------------- صف بررسی سریع «برای چه بود؟» --------------------


@login_required
def transaction_review_list_view(request):
    pending_txs = (
        Transaction.objects.for_user(request.user)
        .pending_review()
        .select_related("account", "category")
        .order_by("-occurred_at")
    )
    out_categories = Category.objects.filter(direction=Direction.OUT).order_by("is_essential", "name")
    in_categories = Category.objects.filter(direction=Direction.IN).order_by("-is_essential", "name")

    return render(
        request,
        "accounts/transactions/review.html",
        {
            "pending_txs": pending_txs,
            "out_categories": out_categories,
            "in_categories": in_categories,
        },
    )


@login_required
@require_POST
def transaction_review_resolve_view(request, pk: int):
    tx = get_object_or_404(Transaction, pk=pk, account__user=request.user)
    category_id = request.POST.get("category_id")
    note = (request.POST.get("note") or "").strip()[:255]
    merchant = (request.POST.get("merchant") or tx.merchant or "").strip()[:100]
    learn = request.POST.get("learn_rule") in ("1", "true", "on", "yes")
    mark_transfer = request.POST.get("is_internal_transfer") in ("1", "true", "on", "yes")

    category = None
    if not mark_transfer:
        if not category_id or not str(category_id).isdigit():
            return JsonResponse({"ok": False, "error": "لطفاً یک دسته‌بندی انتخاب کنید."}, status=400)
        category = get_object_or_404(Category, pk=int(category_id))

    with transaction.atomic():
        tx.merchant = merchant
        tx.note = note
        if mark_transfer:
            tx.is_internal_transfer = True
            tx.needs_review = False
            tx.save(update_fields=["merchant", "note", "is_internal_transfer", "needs_review"])
        else:
            tx.category = category
            tx.categorized_by = Transaction.CategorizedBy.USER
            tx.confidence = 100
            tx.needs_review = False
            tx.save(update_fields=["merchant", "note", "category", "categorized_by", "confidence", "needs_review"])
            if learn:
                _learn_merchant_rule_from_tx(request.user, tx, category)

    remaining = Transaction.objects.for_user(request.user).pending_review().count()
    return JsonResponse(
        {
            "ok": True,
            "remaining_count": remaining,
            "message": "تأیید شد و همزاد الگوی آن را یاد گرفت." if learn and category else "تراکنش تأیید شد.",
        }
    )


# -------------------- مرکز ورود داده (پیامک، API بانک، CSV و تاریخچه RawRecord) --------------------


@login_required
def import_center_view(request):
    active_tab = request.GET.get("tab", "sms")
    if active_tab not in ("sms", "api", "csv"):
        active_tab = "sms"

    user_accounts = BankAccount.objects.filter(user=request.user).order_by("-status", "title")
    raw_records = (
        RawRecord.objects.filter(account__user=request.user)
        .select_related("account", "transaction")
        .order_by("-created_at")[:50]
    )

    return render(
        request,
        "accounts/transactions/import_center.html",
        {
            "active_tab": active_tab,
            "sms_form": SmsImportForm(user=request.user),
            "csv_form": CsvImportForm(user=request.user),
            "user_accounts": user_accounts,
            "raw_records": raw_records,
        },
    )


@login_required
@require_POST
def import_sms_view(request):
    form = SmsImportForm(request.POST, user=request.user)
    if not form.is_valid():
        messages.error(request, "لطفاً حساب مقصد و متن حداقل یک پیامک را وارد کنید.")
        return redirect(f"{redirect('accounts:import_center').url}?tab=sms")

    account = form.cleaned_data["account"]
    raw_blob = form.cleaned_data["raw_messages"].strip()
    blocks = [b.strip() for b in re.split(r"\n\s*\n|^-{3,}$", raw_blob, flags=re.MULTILINE) if b.strip()]

    counts = {"processed": 0, "merged": 0, "duplicate": 0, "failed": 0}
    for block in blocks:
        _, outcome = ingest_raw_record(account=account, source=DataSource.SMS, raw_text=block)
        counts[outcome] = counts.get(outcome, 0) + 1

    messages.success(
        request,
        f"پردازش {len(blocks)} پیامک تمام شد: "
        f"{counts['processed']} جدید، {counts['merged']} ادغام‌شده، "
        f"{counts['duplicate']} تکراری، {counts['failed']} ناموفق.",
    )
    return redirect(f"{redirect('accounts:import_center').url}?tab=sms")


@login_required
@require_POST
def import_bank_api_view(request, account_id: int):
    account = get_object_or_404(BankAccount, pk=account_id, user=request.user)
    if account.kind == BankAccount.Kind.CASH:
        messages.error(request, "حساب پول نقد قابلیت اتصال به API بانک ندارد.")
        return redirect(f"{redirect('accounts:import_center').url}?tab=api")

    counts = simulate_bank_api_sync(account)
    messages.success(
        request,
        f"همگام‌سازی شبیه‌ساز API برای «{account.title}» انجام شد: "
        f"{counts['processed']} تراکنش جدید، {counts['merged']} ادغام با منابع قبلی.",
    )
    return redirect(f"{redirect('accounts:import_center').url}?tab=api")


@login_required
@require_POST
def import_csv_view(request):
    form = CsvImportForm(request.POST, request.FILES, user=request.user)
    if not form.is_valid():
        messages.error(request, "لطفاً حساب مقصد و یک فایل CSV معتبر انتخاب کنید.")
        return redirect(f"{redirect('accounts:import_center').url}?tab=csv")

    account = form.cleaned_data["account"]
    try:
        counts = import_statement_csv(account, form.cleaned_data["csv_file"])
        messages.success(
            request,
            f"صورت‌حساب پردازش شد: {counts['processed']} جدید، {counts['merged']} ادغام‌شده، "
            f"{counts['duplicate']} تکراری، {counts['failed']} خطا.",
        )
    except ValueError as exc:
        messages.error(request, str(exc))

    return redirect(f"{redirect('accounts:import_center').url}?tab=csv")


@login_required
def import_sample_csv_view(request):
    """دانلود فایل CSV نمونه با تاریخ جلالی برای تست سریع دمو."""
    content = (
        "\ufeffتاریخ,شرح,پذیرنده,واریز,برداشت,مانده\n"
        "1405/09/05 13:20,سفارش ناهار,اسنپ فود,0,12500000,837500000\n"
        "1405/09/06 18:10,خرید هفتگی خانه,افق کوروش,0,21000000,816500000\n"
        "1405/09/07 10:00,تسویه پروژه جانبی,شرکت نمونه,45000000,0,861500000\n"
    )
    response = HttpResponse(content, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="hamzad_sample_statement.csv"'
    return response


@login_required
@require_POST
def raw_record_retry_view(request, pk: int):
    raw = get_object_or_404(RawRecord, pk=pk, account__user=request.user)
    _, outcome = retry_raw_record(raw)
    if outcome in ("processed", "merged"):
        messages.success(request, "رکورد خام با موفقیت پردازش و به تراکنش متصل شد.")
    else:
        messages.error(request, f"پردازش مجدد ناموفق بود: {raw.error}")
    return redirect("accounts:import_center")


@login_required
@require_POST
def raw_record_ignore_view(request, pk: int):
    raw = get_object_or_404(RawRecord, pk=pk, account__user=request.user)
    raw.status = RawRecord.Status.IGNORED
    raw.save(update_fields=["status"])
    messages.info(request, "رکورد خام نادیده گرفته شد.")
    return redirect("accounts:import_center")


@login_required
@require_POST
def raw_record_delete_view(request, pk: int):
    raw = get_object_or_404(RawRecord, pk=pk, account__user=request.user)
    raw.delete()
    messages.warning(request, "رکورد خام از تاریخچه حذف شد.")
    return redirect("accounts:import_center")


# ==================== ویوهای گام ۵: اقساط و تعهدات، بودجه ماه جلالی و هدف‌ها ====================


@login_required
def recurring_list_view(request):
    all_items = (
        RecurringItem.objects.filter(user=request.user)
        .select_related("account", "category")
        .order_by("-is_active", "next_due", "title")
    )

    unconfirmed_items = [i for i in all_items if not i.confirmed]
    confirmed_items = [i for i in all_items if i.confirmed]

    income_items = [i for i in confirmed_items if i.direction == Direction.IN]
    expense_items = [i for i in confirmed_items if i.direction == Direction.OUT]

    monthly_in_est = sum(int(i.amount / max(1, i.interval_months)) for i in income_items if i.is_active)
    monthly_out_est = sum(int(i.amount / max(1, i.interval_months)) for i in expense_items if i.is_active)

    upcoming_timeline = get_upcoming_recurring_items(request.user, days=30)

    return render(
        request,
        "accounts/planning/recurring_list.html",
        {
            "unconfirmed_items": unconfirmed_items,
            "income_items": income_items,
            "expense_items": expense_items,
            "upcoming_timeline": upcoming_timeline,
            "monthly_in_est": monthly_in_est,
            "monthly_out_est": monthly_out_est,
            "monthly_net_est": monthly_in_est - monthly_out_est,
        },
    )


@login_required
def recurring_create_view(request):
    initial = {}
    if request.GET.get("direction") in (Direction.IN, Direction.OUT):
        initial["direction"] = request.GET["direction"]

    form = RecurringItemForm(request.POST or None, user=request.user, initial=initial)
    if request.method == "POST" and form.is_valid():
        item = form.save(commit=False)
        item.user = request.user
        item.confirmed = True
        item.detected_automatically = False
        item.due_day = jdatetime.date.fromgregorian(date=item.next_due).day
        item.save()
        messages.success(request, f"«{item.title}» در تقویم تعهدات و درآمدها ثبت شد.")
        return redirect("accounts:recurring_list")

    return render(
        request,
        "accounts/planning/recurring_form.html",
        {"form": form, "is_edit": False},
    )


@login_required
def recurring_edit_view(request, pk: int):
    item = get_object_or_404(RecurringItem, pk=pk, user=request.user)
    old_next_due = item.next_due
    form = RecurringItemForm(request.POST or None, instance=item, user=request.user)
    if request.method == "POST" and form.is_valid():
        updated = form.save(commit=False)
        if updated.next_due != old_next_due or updated.due_day is None:
            updated.due_day = jdatetime.date.fromgregorian(date=updated.next_due).day
        updated.save()
        messages.success(request, f"تغییرات «{updated.title}» ذخیره شد.")
        return redirect("accounts:recurring_list")

    return render(
        request,
        "accounts/planning/recurring_form.html",
        {"form": form, "item": item, "is_edit": True},
    )


@login_required
@require_POST
def recurring_confirm_view(request, pk: int):
    item = get_object_or_404(RecurringItem, pk=pk, user=request.user)
    item.confirmed = True
    item.save(update_fields=["confirmed"])
    messages.success(request, f"«{item.title}» تأیید و به تقویم رسمی اضافه شد.")
    return redirect("accounts:recurring_list")


@login_required
@require_POST
def recurring_toggle_view(request, pk: int):
    item = get_object_or_404(RecurringItem, pk=pk, user=request.user)
    item.is_active = not item.is_active
    item.save(update_fields=["is_active"])
    state_txt = "فعال" if item.is_active else "غیرفعال"
    messages.info(request, f"وضعیت «{item.title}» به {state_txt} تغییر کرد.")
    return redirect("accounts:recurring_list")


@login_required
@require_POST
def recurring_mark_paid_view(request, pk: int):
    """ثبت پرداخت/دریافت این دوره به عنوان تراکنش واقعی و انتقال سررسید به ماه جلالی بعدی."""
    item = get_object_or_404(RecurringItem, pk=pk, user=request.user)
    account = (
        item.account
        or BankAccount.objects.filter(user=request.user, status=BankAccount.Status.ACTIVE).first()
        or BankAccount.objects.filter(user=request.user).first()
    )

    if not account:
        messages.warning(request, "برای ثبت پرداخت ابتدا باید حداقل یک حساب بانکی یا نقدی بسازید.")
        return redirect("accounts:account_create")

    with transaction.atomic():
        Transaction.objects.create(
            account=account,
            direction=item.direction,
            amount=item.amount,
            occurred_at=timezone.now(),
            category=item.category,
            merchant=item.title[:100],
            description=f"ثبت دورهٔ تکراری: {item.title}",
            source=DataSource.MANUAL,
            categorized_by=Transaction.CategorizedBy.USER if item.category else Transaction.CategorizedBy.DEFAULT,
            confidence=100 if item.category else 60,
            needs_review=item.category is None,
            recurring_item=item,
        )
        apply_balance_delta(account, item.direction, item.amount, sign=1)
        item.confirmed = True
        item.advance_next_due()
        item.save(update_fields=["next_due", "remaining_count", "is_active", "confirmed"])

    action_word = "دریافت" if item.direction == Direction.IN else "پرداخت"
    messages.success(
        request,
        f"{action_word} «{item.title}» ثبت شد و سررسید بعدی به دورهٔ جلالی بعد منتقل گردید.",
    )
    next_url = _safe_next_url(request)
    if next_url:
        return redirect(next_url)
    return redirect("accounts:recurring_list")


@login_required
@require_POST
def recurring_scan_view(request):
    found = detect_recurring_candidates(request.user)
    if found:
        messages.success(request, f"{found} الگوی تکراری جدید از تراکنش‌های شما کشف شد؛ لطفاً تأیید یا رد کنید.")
    else:
        messages.info(request, "الگوی تکراری جدیدی فراتر از موارد فعلی در تراکنش‌های اخیر پیدا نشد.")
    return redirect("accounts:recurring_list")


@login_required
@require_POST
def recurring_delete_view(request, pk: int):
    item = get_object_or_404(RecurringItem, pk=pk, user=request.user)
    title = item.title
    item.delete()
    messages.warning(request, f"«{title}» از تقویم تعهدات حذف شد.")
    return redirect("accounts:recurring_list")


# -------------------- بودجه‌بندی ماه جلالی --------------------


@login_required
def budget_list_view(request):
    today_j = jdatetime.date.fromgregorian(date=timezone.localdate())
    try:
        jy = int(request.GET.get("jyear", today_j.year))
        jm = int(request.GET.get("jmonth", today_j.month))
        if not (1390 <= jy <= 1500 and 1 <= jm <= 12):
            raise ValueError
    except (ValueError, TypeError):
        jy, jm = today_j.year, today_j.month

    data = get_jalali_month_budgets(request.user, jy, jm)
    prev_y, prev_m = shift_jalali_month(jy, jm, -1)
    next_y, next_m = shift_jalali_month(jy, jm, 1)

    years = list(range(today_j.year + 1, today_j.year - 4, -1))
    months = [(m, name) for m, name in JALALI_MONTH_NAMES.items()]

    return render(
        request,
        "accounts/planning/budget_list.html",
        {
            "data": data,
            "prev_y": prev_y,
            "prev_m": prev_m,
            "next_y": next_y,
            "next_m": next_m,
            "years": years,
            "months": months,
            "is_current_month": (jy == today_j.year and jm == today_j.month),
        },
    )


@login_required
def budget_create_view(request):
    initial = {}
    cat_param = request.GET.get("category")
    if cat_param and cat_param.isdigit():
        initial["category"] = int(cat_param)

    form = BudgetForm(request.POST or None, user=request.user, initial=initial)
    if request.method == "POST" and form.is_valid():
        budget = form.save(commit=False)
        budget.user = request.user
        budget.save()
        messages.success(request, f"بودجهٔ ماهانه برای «{budget.category.name}» ثبت شد.")
        return redirect("accounts:budget_list")

    return render(
        request,
        "accounts/planning/budget_form.html",
        {"form": form, "is_edit": False},
    )


@login_required
def budget_edit_view(request, pk: int):
    budget = get_object_or_404(Budget, pk=pk, user=request.user)
    form = BudgetForm(request.POST or None, instance=budget, user=request.user)
    if request.method == "POST" and form.is_valid():
        updated = form.save()
        messages.success(request, f"سقف بودجهٔ «{updated.category.name}» به‌روزرسانی شد.")
        return redirect("accounts:budget_list")

    return render(
        request,
        "accounts/planning/budget_form.html",
        {"form": form, "budget": budget, "is_edit": True},
    )


@login_required
@require_POST
def budget_delete_view(request, pk: int):
    budget = get_object_or_404(Budget, pk=pk, user=request.user)
    cat_name = budget.category.name
    budget.delete()
    messages.warning(request, f"بودجهٔ دستهٔ «{cat_name}» حذف شد.")
    return redirect("accounts:budget_list")


# -------------------- هدف‌های مالی و صندوق اضطراری --------------------


@login_required
def goal_list_view(request):
    status_filter = request.GET.get("status", "all")
    goals_qs = Goal.objects.filter(user=request.user).order_by("priority", "id")
    if status_filter in (Goal.Status.ACTIVE, Goal.Status.DONE, Goal.Status.CANCELLED):
        goals_qs = goals_qs.filter(status=status_filter)

    today = timezone.localdate()
    goal_cards = []
    for g in goals_qs:
        days_left = (g.target_date - today).days if g.target_date else None
        remaining_amount = max(0, g.target_amount - g.saved_amount)
        goal_cards.append(
            {
                "goal": g,
                "days_left": days_left,
                "remaining_amount": remaining_amount,
            }
        )

    all_active = Goal.objects.filter(user=request.user, status=Goal.Status.ACTIVE)
    totals = {
        "active_count": all_active.count(),
        "total_target": all_active.aggregate(s=Sum("target_amount"))["s"] or 0,
        "total_saved": all_active.aggregate(s=Sum("saved_amount"))["s"] or 0,
    }
    emergency = get_emergency_fund_benchmark(request.user)

    return render(
        request,
        "accounts/planning/goal_list.html",
        {
            "goal_cards": goal_cards,
            "status_filter": status_filter,
            "totals": totals,
            "emergency": emergency,
            "contribute_form": GoalContributeForm(),
        },
    )


@login_required
def goal_create_view(request):
    next_priority = Goal.objects.filter(user=request.user).count() + 1
    initial = {"priority": next_priority}
    if request.GET.get("kind") in {k for k, _ in Goal.Kind.choices}:
        initial["kind"] = request.GET["kind"]

    form = GoalForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        goal = form.save(commit=False)
        goal.user = request.user
        goal.save()
        messages.success(request, f"هدف «{goal.title}» ساخته شد.")
        return redirect("accounts:goal_list")

    return render(
        request,
        "accounts/planning/goal_form.html",
        {"form": form, "is_edit": False},
    )


@login_required
def goal_edit_view(request, pk: int):
    goal = get_object_or_404(Goal, pk=pk, user=request.user)
    form = GoalForm(request.POST or None, instance=goal)
    if request.method == "POST" and form.is_valid():
        updated = form.save()
        messages.success(request, f"تغییرات هدف «{updated.title}» ذخیره شد.")
        return redirect("accounts:goal_list")

    return render(
        request,
        "accounts/planning/goal_form.html",
        {"form": form, "goal": goal, "is_edit": True},
    )


@login_required
@require_POST
def goal_contribute_view(request, pk: int):
    goal = get_object_or_404(Goal, pk=pk, user=request.user)
    form = GoalContributeForm(request.POST)
    if not form.is_valid():
        messages.error(request, "لطفاً مبلغ معتبری به تومان وارد کنید.")
        return redirect("accounts:goal_list")

    op = form.cleaned_data["operation"]
    amount = form.cleaned_data["amount"]
    mark_done = form.cleaned_data.get("mark_done_if_reached", False)

    if op == "add":
        goal.saved_amount += amount
        if mark_done and goal.saved_amount >= goal.target_amount and goal.status == Goal.Status.ACTIVE:
            goal.status = Goal.Status.DONE
            messages.success(request, f"تبریک! هدف «{goal.title}» تکمیل شد و به وضعیت «رسیده» رفت.")
        else:
            messages.success(request, f"پس‌انداز هدف «{goal.title}» افزایش یافت.")
    else:
        goal.saved_amount = max(0, goal.saved_amount - amount)
        messages.info(request, f"مبلغ از پس‌انداز هدف «{goal.title}» کسر شد.")

    goal.save(update_fields=["saved_amount", "status"])
    return redirect("accounts:goal_list")


@login_required
@require_POST
def goal_reorder_view(request, pk: int):
    direction = request.POST.get("move")
    goals = list(Goal.objects.filter(user=request.user).order_by("priority", "id"))
    idx = next((i for i, g in enumerate(goals) if g.pk == pk), None)
    if idx is None:
        return redirect("accounts:goal_list")

    swap_idx = idx - 1 if direction == "up" else idx + 1
    if 0 <= swap_idx < len(goals):
        goals[idx], goals[swap_idx] = goals[swap_idx], goals[idx]
        with transaction.atomic():
            for order_num, g in enumerate(goals, start=1):
                if g.priority != order_num:
                    g.priority = order_num
                    g.save(update_fields=["priority"])
        messages.success(request, "اولویت هدف‌ها به‌روزرسانی شد.")

    return redirect("accounts:goal_list")


@login_required
@require_POST
def goal_status_view(request, pk: int):
    goal = get_object_or_404(Goal, pk=pk, user=request.user)
    new_status = request.POST.get("status")
    valid = {k for k, _ in Goal.Status.choices}
    if new_status in valid:
        goal.status = new_status
        goal.save(update_fields=["status"])
        messages.success(request, f"وضعیت هدف «{goal.title}» به «{goal.get_status_display()}» تغییر یافت.")
    return redirect("accounts:goal_list")


@login_required
@require_POST
def goal_delete_view(request, pk: int):
    goal = get_object_or_404(Goal, pk=pk, user=request.user)
    title = goal.title
    goal.delete()
    messages.warning(request, f"هدف «{title}» حذف شد.")
    return redirect("accounts:goal_list")


# ==================== ویوهای گام ۷: جهان‌های موازی، آینهٔ تورم و آزمون ضربهٔ زندگی ====================


def _build_spending_sliders(user, current_changes: dict | None = None) -> list[dict]:
    """آماده‌سازی اسلایدرهای تغییر خرج (-50% تا +50%) برای دسته‌های غیرضروری."""
    changes = current_changes or {}
    cat_stats, _, _ = estimate_category_distributions(user)
    categories = Category.objects.filter(direction=Direction.OUT, is_essential=False).order_by("name")

    sliders = []
    for cat in categories:
        mean_rial = int((cat_stats.get(cat.slug) or {}).get("mean", 0))
        pct = int(changes.get(cat.slug, 0) or 0)
        pct = max(-50, min(50, pct))
        sliders.append(
            {
                "category": cat,
                "slug": cat.slug,
                "mean_rial": mean_rial,
                "mean_toman": _rial_to_toman_int(mean_rial),
                "pct": pct,
            }
        )
    return sliders


def _extract_spending_changes(request) -> dict:
    """استخراج درصد تغییر هر دسته غیرضروری از POST و ذخیرهٔ مقادیر غیرصفر."""
    slugs = Category.objects.filter(direction=Direction.OUT, is_essential=False).values_list("slug", flat=True)
    changes = {}
    for slug in slugs:
        raw = request.POST.get(f"spend_{slug}")
        if raw is None or raw == "":
            continue
        try:
            pct = int(raw)
        except ValueError:
            continue
        pct = max(-50, min(50, pct))
        if pct != 0:
            changes[slug] = pct
    return changes


def _products_meta_for_js() -> dict:
    """اطلاعات محصولات فعال برای پرکردن خودکار و محاسبهٔ زندهٔ قسط در فرم اقدام‌ها."""
    kind_to_action = {
        FinancialProduct.Kind.LOAN: ScenarioAction.ActionType.LOAN,
        FinancialProduct.Kind.DEPOSIT: ScenarioAction.ActionType.DEPOSIT,
        FinancialProduct.Kind.INSURANCE: ScenarioAction.ActionType.INSURANCE,
        FinancialProduct.Kind.FUND: ScenarioAction.ActionType.INVEST,
    }
    meta = {}
    for p in FinancialProduct.objects.filter(is_active=True):
        default_amount_rial = (
            p.monthly_premium if p.kind == FinancialProduct.Kind.INSURANCE else (p.min_amount or 500_000_000)
        )
        meta[str(p.pk)] = {
            "id": p.pk,
            "name": p.name,
            "provider": p.provider,
            "kind": p.kind,
            "action_type": kind_to_action.get(p.kind, ScenarioAction.ActionType.LUMP_SUM),
            "annual_rate": float(p.annual_rate) if p.annual_rate is not None else 0.0,
            "default_amount_toman": _rial_to_toman_int(default_amount_rial),
            "min_amount_toman": _rial_to_toman_int(p.min_amount or 0),
            "max_amount_toman": _rial_to_toman_int(p.max_amount) if p.max_amount else None,
            "default_months": p.max_months or p.min_months or 12,
            "waiting_months": p.waiting_months or 0,
            "monthly_premium_toman": _rial_to_toman_int(p.monthly_premium or 0),
            "covered_events": p.covered_events or [],
        }
    return meta


@login_required
def scenario_compare_view(request):
    """صفحهٔ مقایسهٔ هم‌زمان جهان‌های موازی با نمودار شاخه‌دار، آینهٔ تورم و جدول کنارهم."""
    ensure_baseline_scenario(request.user)
    scenarios = list(
        Scenario.objects.filter(user=request.user)
        .select_related("goal")
        .prefetch_related("actions__product", "events")
        .order_by("-is_baseline", "-is_selected", "-created_at")
    )

    rows = []
    chart_series = []
    chart_labels = []

    for idx, sc in enumerate(scenarios):
        res = _ensure_scenario_result(sc)
        color = SCENARIO_PALETTE[idx % len(SCENARIO_PALETTE)]
        monthly = res.monthly or []

        if len(monthly) > len(chart_labels):
            chart_labels = [m["month"] for m in monthly]

        own_pct = round(res.own_data_weight * 100)
        end_p50 = monthly[-1]["p50"] if monthly else 0
        cb = res.calm_breakdown or {}

        rows.append(
            {
                "scenario": sc,
                "result": res,
                "color": color,
                "checked_default": idx < 4,
                "shortfall_pct": round((res.shortfall_probability or 0) * 100, 1),
                "own_pct": own_pct,
                "peer_pct": 100 - own_pct,
                "end_p50": end_p50,
                "actions_count": sc.actions.count(),
                "events_count": sc.events.count(),
                "calm_no_shortfall": cb.get("no_shortfall", 0),
                "calm_emergency": cb.get("emergency_buffer", 0),
                "calm_debt": cb.get("debt_pressure", 0),
                "debt_ratio_pct": cb.get("debt_ratio_pct", 0),
            }
        )

        chart_series.append(
            {
                "id": sc.pk,
                "title": sc.title,
                "color": color,
                "is_baseline": sc.is_baseline,
                "checked": idx < 4,
                "labels": [m["month"] for m in monthly],
                "p10": [_rial_to_toman_int(m["p10"]) for m in monthly],
                "p50": [_rial_to_toman_int(m["p50"]) for m in monthly],
                "p90": [_rial_to_toman_int(m["p90"]) for m in monthly],
                "real_p50": [_rial_to_toman_int(m["real_p50"]) for m in monthly],
            }
        )

    chart_payload = {
        "labels": chart_labels,
        "series": chart_series,
    }

    return render(
        request,
        "accounts/scenarios/compare.html",
        {
            "rows": rows,
            "chart_payload": chart_payload,
        },
    )


@login_required
def scenario_create_view(request):
    sliders = _build_spending_sliders(request.user)
    form = ScenarioForm(request.POST or None, user=request.user)

    if request.method == "POST" and form.is_valid():
        scenario = form.save(commit=False)
        scenario.user = request.user
        scenario.is_baseline = False
        scenario.spending_changes = _extract_spending_changes(request)
        scenario.save()

        run_scenario_simulation(scenario, horizon_months=12, runs=500, save=True)
        messages.success(request, f"جهان موازی «{scenario.title}» ساخته و شبیه‌سازی شد.")
        return redirect("accounts:scenario_detail", pk=scenario.pk)

    return render(
        request,
        "accounts/scenarios/form.html",
        {
            "form": form,
            "sliders": sliders,
            "is_edit": False,
        },
    )


@login_required
def scenario_edit_view(request, pk: int):
    scenario = get_object_or_404(Scenario, pk=pk, user=request.user)
    sliders = _build_spending_sliders(request.user, current_changes=scenario.spending_changes)
    form = ScenarioForm(request.POST or None, instance=scenario, user=request.user)

    if request.method == "POST" and form.is_valid():
        updated = form.save(commit=False)
        updated.spending_changes = _extract_spending_changes(request)
        updated.save()

        horizon = _get_latest_horizon(updated)
        run_scenario_simulation(updated, horizon_months=horizon, runs=500, save=True)
        messages.success(request, f"تغییرات «{updated.title}» ذخیره و شبیه‌سازی مجدد اجرا شد.")
        return redirect("accounts:scenario_detail", pk=updated.pk)

    return render(
        request,
        "accounts/scenarios/form.html",
        {
            "form": form,
            "scenario": scenario,
            "sliders": sliders,
            "is_edit": True,
        },
    )


@login_required
def scenario_detail_view(request, pk: int):
    """کارگاه کامل یک جهان موازی: نمودار مونت‌کارلو، اقدام‌های ترکیبی، ضربهٔ زندگی و پیشنهاد بیمه."""
    scenario = get_object_or_404(
        Scenario.objects.select_related("goal").prefetch_related("actions__product", "events"),
        pk=pk,
        user=request.user,
    )
    result = _ensure_scenario_result(scenario)

    monthly = result.monthly or []
    detail_chart = {
        "labels": [m["month"] for m in monthly],
        "p10": [_rial_to_toman_int(m["p10"]) for m in monthly],
        "p50": [_rial_to_toman_int(m["p50"]) for m in monthly],
        "p90": [_rial_to_toman_int(m["p90"]) for m in monthly],
        "real_p50": [_rial_to_toman_int(m["real_p50"]) for m in monthly],
    }

    actions_list = []
    covered_kinds = set()
    for act in scenario.actions.select_related("product").all():
        est_installment = 0
        if act.action_type == ScenarioAction.ActionType.LOAN:
            rate = act.product.annual_rate if act.product else Decimal("23.00")
            m = act.months or (act.product.max_months if act.product and act.product.max_months else 24)
            est_installment = calculate_loan_installment(act.amount, rate, m)
        if act.action_type == ScenarioAction.ActionType.INSURANCE and act.product:
            for k in (act.product.covered_events or []):
                covered_kinds.add(k)
        actions_list.append(
            {
                "action": act,
                "est_installment": est_installment,
            }
        )

    events_list = []
    uncovered_kinds = {}
    for ev in scenario.events.order_by("date"):
        is_covered = ev.kind in covered_kinds
        events_list.append({"event": ev, "is_covered": is_covered})
        if not is_covered:
            uncovered_kinds[ev.kind] = ev.get_kind_display()

    insurance_suggestions = []
    if uncovered_kinds:
        existing_ins_prod_ids = set(
            scenario.actions.filter(action_type=ScenarioAction.ActionType.INSURANCE)
            .exclude(product__isnull=True)
            .values_list("product_id", flat=True)
        )
        ins_products = FinancialProduct.objects.filter(
            kind=FinancialProduct.Kind.INSURANCE, is_active=True
        ).exclude(pk__in=existing_ins_prod_ids)

        for prod in ins_products:
            matched_labels = [
                label for k, label in uncovered_kinds.items() if k in (prod.covered_events or [])
            ]
            if matched_labels:
                insurance_suggestions.append(
                    {
                        "product": prod,
                        "matched_events_text": " و ".join(matched_labels),
                    }
                )

    spending_change_rows = []
    if scenario.spending_changes:
        cats_by_slug = {
            c.slug: c for c in Category.objects.filter(slug__in=scenario.spending_changes.keys())
        }
        for slug, pct in scenario.spending_changes.items():
            if pct:
                cat = cats_by_slug.get(slug)
                spending_change_rows.append(
                    {
                        "slug": slug,
                        "name": cat.name if cat else slug,
                        "icon": cat.icon if cat and cat.icon else "bi-tag",
                        "pct": int(pct),
                    }
                )

    cb = result.calm_breakdown or {}
    own_pct = round(result.own_data_weight * 100)
    end_p50 = monthly[-1]["p50"] if monthly else 0

    return render(
        request,
        "accounts/scenarios/detail.html",
        {
            "scenario": scenario,
            "result": result,
            "detail_chart": detail_chart,
            "actions_list": actions_list,
            "events_list": events_list,
            "insurance_suggestions": insurance_suggestions,
            "spending_change_rows": spending_change_rows,
            "shortfall_pct": round((result.shortfall_probability or 0) * 100, 1),
            "own_pct": own_pct,
            "peer_pct": 100 - own_pct,
            "end_p50": end_p50,
            "calm_no_shortfall": cb.get("no_shortfall", 0),
            "calm_emergency": cb.get("emergency_buffer", 0),
            "calm_debt": cb.get("debt_pressure", 0),
            "debt_ratio_pct": cb.get("debt_ratio_pct", 0),
            "insurance_saves": (result.assumptions or {}).get("insurance_saves", []),
        },
    )


@login_required
@require_POST
def scenario_select_view(request, pk: int):
    scenario = get_object_or_404(Scenario, pk=pk, user=request.user)
    with transaction.atomic():
        Scenario.objects.filter(user=request.user, is_selected=True).update(is_selected=False)
        scenario.is_selected = True
        scenario.save(update_fields=["is_selected"])
    messages.success(request, f"مسیر «{scenario.title}» به عنوان مسیر منتخب شما ثبت شد.")
    next_url = _safe_next_url(request)
    if next_url:
        return redirect(next_url)
    return redirect("accounts:scenario_compare")


@login_required
@require_POST
def scenario_clone_view(request, pk: int):
    src = get_object_or_404(Scenario, pk=pk, user=request.user)
    with transaction.atomic():
        cloned = Scenario.objects.create(
            user=request.user,
            goal=src.goal,
            title=f"کپی از {src.title}"[:80],
            is_baseline=False,
            spending_changes=dict(src.spending_changes or {}),
            annual_inflation_rate=src.annual_inflation_rate,
            is_selected=False,
        )
        for act in src.actions.all():
            ScenarioAction.objects.create(
                scenario=cloned,
                action_type=act.action_type,
                product=act.product,
                title=act.title,
                amount=act.amount,
                months=act.months,
                start_after_months=act.start_after_months,
            )
        for ev in src.events.all():
            LifeEvent.objects.create(
                scenario=cloned,
                kind=ev.kind,
                date=ev.date,
                one_time_amount=ev.one_time_amount,
                monthly_amount=ev.monthly_amount,
                duration_months=ev.duration_months,
            )

    run_scenario_simulation(cloned, horizon_months=_get_latest_horizon(src), runs=500, save=True)
    messages.success(request, f"مسیر «{cloned.title}» با تمام اقدام‌ها و ضربه‌ها کپی و شبیه‌سازی شد.")
    return redirect("accounts:scenario_detail", pk=cloned.pk)


@login_required
@require_POST
def scenario_delete_view(request, pk: int):
    scenario = get_object_or_404(Scenario, pk=pk, user=request.user)
    if scenario.is_baseline:
        messages.error(request, "مسیر پایه (ادامهٔ وضع فعلی) قابل حذف نیست.")
        return redirect("accounts:scenario_compare")

    was_selected = scenario.is_selected
    title = scenario.title
    scenario.delete()

    if was_selected:
        baseline = Scenario.objects.filter(user=request.user, is_baseline=True).first()
        if baseline:
            baseline.is_selected = True
            baseline.save(update_fields=["is_selected"])

    messages.warning(request, f"جهان موازی «{title}» حذف شد.")
    return redirect("accounts:scenario_compare")


@login_required
@require_POST
def scenario_rerun_view(request, pk: int):
    scenario = get_object_or_404(Scenario, pk=pk, user=request.user)
    try:
        horizon = int(request.POST.get("horizon_months", 12))
    except (ValueError, TypeError):
        horizon = 12
    if horizon not in (12, 24, 36):
        horizon = 12

    run_scenario_simulation(scenario, horizon_months=horizon, runs=500, save=True)
    messages.success(request, f"شبیه‌سازی مونت‌کارلو روی افق {horizon} ماهه مجدداً اجرا شد.")
    return redirect("accounts:scenario_detail", pk=scenario.pk)


@login_required
@require_POST
def scenario_apply_budgets_view(request, pk: int):
    """تبدیل درصد اصلاح خرج‌های سناریو به سقف بودجهٔ واقعی در مدل Budget."""
    scenario = get_object_or_404(Scenario, pk=pk, user=request.user)
    changes = scenario.spending_changes or {}
    if not changes:
        messages.info(request, "در این مسیر هیچ تغییر خرجی روی دسته‌های غیرضروری ثبت نشده است.")
        return redirect("accounts:scenario_detail", pk=scenario.pk)

    cat_stats, _, _ = estimate_category_distributions(request.user)
    updated_count = 0

    with transaction.atomic():
        for slug, pct in changes.items():
            if not pct:
                continue
            cat = Category.objects.filter(slug=slug, direction=Direction.OUT).first()
            if not cat:
                continue

            existing_budget = Budget.objects.filter(user=request.user, category=cat).first()
            base_amount = int((cat_stats.get(slug) or {}).get("mean", 0))
            if base_amount <= 0 and existing_budget:
                base_amount = existing_budget.monthly_limit
            if base_amount <= 0:
                continue

            new_limit = max(1_000_000, int(round(base_amount * (1 + float(pct) / 100.0))))
            Budget.objects.update_or_create(
                user=request.user,
                category=cat,
                defaults={"monthly_limit": new_limit},
            )
            updated_count += 1

    if updated_count:
        messages.success(
            request,
            f"اصلاح خرج این مسیر روی {updated_count} بودجهٔ ماهانهٔ شما اعمال شد.",
        )
        return redirect("accounts:budget_list")

    messages.warning(request, "داده‌ای برای محاسبهٔ سقف جدید بودجه‌ها یافت نشد.")
    return redirect("accounts:scenario_detail", pk=scenario.pk)


# -------------------- مدیریت اقدام‌های ترکیبی (ScenarioAction) --------------------


@login_required
def scenario_action_create_view(request, scenario_pk: int):
    scenario = get_object_or_404(Scenario, pk=scenario_pk, user=request.user)
    form = ScenarioActionForm(request.POST or None)

    if request.method == "POST" and form.is_valid():
        action = form.save(commit=False)
        action.scenario = scenario
        action.save()

        run_scenario_simulation(scenario, horizon_months=_get_latest_horizon(scenario), runs=500, save=True)
        messages.success(request, f"اقدام «{action}» اضافه شد و مسیر مجدداً شبیه‌سازی گردید.")
        return redirect("accounts:scenario_detail", pk=scenario.pk)

    return render(
        request,
        "accounts/scenarios/action_form.html",
        {
            "scenario": scenario,
            "form": form,
            "is_edit": False,
            "products_meta": _products_meta_for_js(),
        },
    )


@login_required
def scenario_action_edit_view(request, scenario_pk: int, pk: int):
    scenario = get_object_or_404(Scenario, pk=scenario_pk, user=request.user)
    action = get_object_or_404(ScenarioAction, pk=pk, scenario=scenario)
    form = ScenarioActionForm(request.POST or None, instance=action)

    if request.method == "POST" and form.is_valid():
        form.save()
        run_scenario_simulation(scenario, horizon_months=_get_latest_horizon(scenario), runs=500, save=True)
        messages.success(request, "تغییرات اقدام ذخیره و شبیه‌سازی مجدد اجرا شد.")
        return redirect("accounts:scenario_detail", pk=scenario.pk)

    return render(
        request,
        "accounts/scenarios/action_form.html",
        {
            "scenario": scenario,
            "action": action,
            "form": form,
            "is_edit": True,
            "products_meta": _products_meta_for_js(),
        },
    )


@login_required
@require_POST
def scenario_action_delete_view(request, scenario_pk: int, pk: int):
    scenario = get_object_or_404(Scenario, pk=scenario_pk, user=request.user)
    action = get_object_or_404(ScenarioAction, pk=pk, scenario=scenario)
    label = str(action)
    action.delete()

    run_scenario_simulation(scenario, horizon_months=_get_latest_horizon(scenario), runs=500, save=True)
    messages.warning(request, f"اقدام «{label}» حذف شد و شبیه‌سازی به‌روزرسانی گردید.")
    return redirect("accounts:scenario_detail", pk=scenario.pk)


# -------------------- مدیریت آزمون ضربهٔ زندگی (LifeEvent) --------------------


@login_required
def scenario_event_create_view(request, scenario_pk: int):
    scenario = get_object_or_404(Scenario, pk=scenario_pk, user=request.user)
    profile_obj, _ = FinancialProfile.objects.get_or_create(user=request.user)
    monthly_income_toman = _rial_to_toman_int(profile_obj.monthly_income or 300_000_000)

    initial = {"date": add_jalali_months(timezone.localdate(), 1)}
    form = LifeEventForm(request.POST or None, initial=initial)

    if request.method == "POST" and form.is_valid():
        ev = form.save(commit=False)
        ev.scenario = scenario
        ev.save()

        run_scenario_simulation(scenario, horizon_months=_get_latest_horizon(scenario), runs=500, save=True)
        messages.success(request, f"ضربهٔ زندگی «{ev.get_kind_display()}» ثبت و شبیه‌سازی مجدد اجرا شد.")
        return redirect("accounts:scenario_detail", pk=scenario.pk)

    return render(
        request,
        "accounts/scenarios/event_form.html",
        {
            "scenario": scenario,
            "form": form,
            "is_edit": False,
            "monthly_income_toman": monthly_income_toman,
        },
    )


@login_required
@require_POST
def scenario_event_preset_view(request, scenario_pk: int):
    """افزودن یک‌کلیک ۴ ضربهٔ زندگی پیش‌فرض متناسب با درآمد کاربر و اجرای شبیه‌سازی مجدد."""
    scenario = get_object_or_404(Scenario, pk=scenario_pk, user=request.user)
    profile_obj, _ = FinancialProfile.objects.get_or_create(user=request.user)
    income = profile_obj.monthly_income or 300_000_000
    today = timezone.localdate()

    preset = (request.POST.get("preset") or "").strip()
    presets = {
        "job_loss_3m": {
            "kind": LifeEventKind.JOB_LOSS,
            "date": add_jalali_months(today, 1),
            "one_time_amount": 0,
            "monthly_amount": -income,
            "duration_months": 3,
            "label": "۳ ماه بیکاری",
        },
        "accident": {
            "kind": LifeEventKind.ACCIDENT,
            "date": add_jalali_months(today, 2),
            "one_time_amount": -max(income * 2, 500_000_000),
            "monthly_amount": 0,
            "duration_months": None,
            "label": "حادثه / هزینه درمان ناگهانی",
        },
        "marriage": {
            "kind": LifeEventKind.MARRIAGE,
            "date": add_jalali_months(today, 3),
            "one_time_amount": -max(income * 5, 1_500_000_000),
            "monthly_amount": 0,
            "duration_months": None,
            "label": "هزینهٔ ازدواج",
        },
        "child": {
            "kind": LifeEventKind.CHILD,
            "date": add_jalali_months(today, 3),
            "one_time_amount": -max(income * 2, 600_000_000),
            "monthly_amount": -max(int(income * 0.25), 80_000_000),
            "duration_months": 12,
            "label": "تولد فرزند",
        },
    }

    cfg = presets.get(preset)
    if not cfg:
        messages.error(request, "الگوی ضربهٔ زندگی نامعتبر است.")
        return redirect("accounts:scenario_detail", pk=scenario.pk)

    before_res = scenario.results.first()
    before_calm = before_res.calm_score if before_res else None

    LifeEvent.objects.create(
        scenario=scenario,
        kind=cfg["kind"],
        date=cfg["date"],
        one_time_amount=cfg["one_time_amount"],
        monthly_amount=cfg["monthly_amount"],
        duration_months=cfg["duration_months"],
    )
    after_res = run_scenario_simulation(scenario, horizon_months=_get_latest_horizon(scenario), runs=500, save=True)

    if before_calm is not None:
        messages.warning(
            request,
            f"آزمون «{cfg['label']}» اعمال شد؛ امتیاز آرامش از {before_calm} به {after_res.calm_score} تغییر کرد.",
        )
    else:
        messages.warning(request, f"آزمون «{cfg['label']}» اعمال و شبیه‌سازی اجرا شد.")

    return redirect("accounts:scenario_detail", pk=scenario.pk)


@login_required
def scenario_event_edit_view(request, scenario_pk: int, pk: int):
    scenario = get_object_or_404(Scenario, pk=scenario_pk, user=request.user)
    ev = get_object_or_404(LifeEvent, pk=pk, scenario=scenario)
    profile_obj, _ = FinancialProfile.objects.get_or_create(user=request.user)
    monthly_income_toman = _rial_to_toman_int(profile_obj.monthly_income or 300_000_000)

    form = LifeEventForm(request.POST or None, instance=ev)
    if request.method == "POST" and form.is_valid():
        form.save()
        run_scenario_simulation(scenario, horizon_months=_get_latest_horizon(scenario), runs=500, save=True)
        messages.success(request, "تغییرات ضربهٔ زندگی ذخیره و شبیه‌سازی مجدد اجرا شد.")
        return redirect("accounts:scenario_detail", pk=scenario.pk)

    return render(
        request,
        "accounts/scenarios/event_form.html",
        {
            "scenario": scenario,
            "event": ev,
            "form": form,
            "is_edit": True,
            "monthly_income_toman": monthly_income_toman,
        },
    )


@login_required
@require_POST
def scenario_event_delete_view(request, scenario_pk: int, pk: int):
    scenario = get_object_or_404(Scenario, pk=scenario_pk, user=request.user)
    ev = get_object_or_404(LifeEvent, pk=pk, scenario=scenario)
    label = ev.get_kind_display()
    ev.delete()

    run_scenario_simulation(scenario, horizon_months=_get_latest_horizon(scenario), runs=500, save=True)
    messages.info(request, f"ضربهٔ «{label}» حذف شد و شبیه‌سازی مجدد اجرا گردید.")
    return redirect("accounts:scenario_detail", pk=scenario.pk)


@login_required
@require_POST
def scenario_add_insurance_view(request, scenario_pk: int, product_pk: int):
    """افزودن یک‌کلیک محصول بیمهٔ پوششی به سناریو و تست مجدد اثر آن روی امتیاز آرامش."""
    scenario = get_object_or_404(Scenario, pk=scenario_pk, user=request.user)
    prod = get_object_or_404(
        FinancialProduct, pk=product_pk, kind=FinancialProduct.Kind.INSURANCE, is_active=True
    )

    if scenario.actions.filter(action_type=ScenarioAction.ActionType.INSURANCE, product=prod).exists():
        messages.info(request, f"بیمهٔ «{prod.name}» از قبل در این مسیر فعال است.")
        return redirect("accounts:scenario_detail", pk=scenario.pk)

    before_res = scenario.results.first()
    before_calm = before_res.calm_score if before_res else None
    horizon = _get_latest_horizon(scenario)

    ScenarioAction.objects.create(
        scenario=scenario,
        action_type=ScenarioAction.ActionType.INSURANCE,
        product=prod,
        title=prod.name[:80],
        amount=prod.monthly_premium or 5_000_000,
        months=horizon,
        start_after_months=0,
    )
    after_res = run_scenario_simulation(scenario, horizon_months=horizon, runs=500, save=True)

    if before_calm is not None:
        messages.success(
            request,
            f"«{prod.name}» اضافه و تست مجدد اجرا شد؛ امتیاز آرامش از {before_calm} به {after_res.calm_score} رسید.",
        )
    else:
        messages.success(request, f"«{prod.name}» به مسیر اضافه و شبیه‌سازی مجدد اجرا شد.")

    return redirect("accounts:scenario_detail", pk=scenario.pk)


# ==================== ویوهای گام ۸: پیشنهادهای هوشمند، کاتالوگ محصولات و خرید پیش از خرید ====================


@login_required
def recommendation_list_view(request):
    """پیشنهادهای شخصی‌سازی‌شدهٔ همزاد با قابلیت «نه» گفتن مستدل و تبدیل به جهان موازی."""
    if not Recommendation.objects.filter(user=request.user).exists():
        generate_recommendations(request.user)

    kind_filter = request.GET.get("kind", "")
    verdict_filter = request.GET.get("verdict", "")
    status_filter = request.GET.get("status", "active")

    base_qs = (
        Recommendation.objects.filter(user=request.user)
        .select_related("product", "goal", "scenario")
        .order_by("-score", "-created_at")
    )

    if status_filter == "active":
        qs = base_qs.exclude(status=Recommendation.Status.DISMISSED)
    elif status_filter in {k for k, _ in Recommendation.Status.choices}:
        qs = base_qs.filter(status=status_filter)
    else:
        qs = base_qs

    if kind_filter in {k for k, _ in FinancialProduct.Kind.choices}:
        qs = qs.filter(product__kind=kind_filter)
    if verdict_filter in {k for k, _ in Recommendation.Verdict.choices}:
        qs = qs.filter(verdict=verdict_filter)

    active_all = base_qs.exclude(status=Recommendation.Status.DISMISSED)
    counts = {
        "recommended": active_all.filter(verdict=Recommendation.Verdict.RECOMMENDED).count(),
        "caution": active_all.filter(verdict=Recommendation.Verdict.CAUTION).count(),
        "not_recommended": active_all.filter(verdict=Recommendation.Verdict.NOT_RECOMMENDED).count(),
        "total": active_all.count(),
    }
    goals = Goal.objects.filter(user=request.user, status=Goal.Status.ACTIVE).order_by("priority")

    return render(
        request,
        "accounts/recommendations/list.html",
        {
            "recommendations": qs,
            "counts": counts,
            "goals": goals,
            "kind_choices": FinancialProduct.Kind.choices,
            "verdict_choices": Recommendation.Verdict.choices,
            "kind_filter": kind_filter,
            "verdict_filter": verdict_filter,
            "status_filter": status_filter,
        },
    )


@login_required
@require_POST
def recommendation_refresh_view(request):
    goal_id = request.POST.get("goal_id")
    goal = None
    if goal_id and str(goal_id).isdigit():
        goal = Goal.objects.filter(pk=int(goal_id), user=request.user).first()

    recs = generate_recommendations(request.user, goal=goal)
    messages.success(
        request,
        f"تحلیل هوشمند همزاد کامل شد و {len(recs)} محصول مالی بر اساس جریان نقدی فعلی شما ارزیابی گردید.",
    )
    return redirect("accounts:recommendation_list")


@login_required
@require_POST
def recommendation_to_scenario_view(request, pk: int):
    """ساخت یک جهان موازی جدید با این محصول، اجرای شبیه‌سازی مونت‌کارلو و انتقال به مقایسه."""
    rec = get_object_or_404(
        Recommendation.objects.select_related("product", "goal"),
        pk=pk,
        user=request.user,
    )
    prod = rec.product

    kind_to_action = {
        FinancialProduct.Kind.LOAN: ScenarioAction.ActionType.LOAN,
        FinancialProduct.Kind.DEPOSIT: ScenarioAction.ActionType.DEPOSIT,
        FinancialProduct.Kind.INSURANCE: ScenarioAction.ActionType.INSURANCE,
        FinancialProduct.Kind.FUND: ScenarioAction.ActionType.INVEST,
        FinancialProduct.Kind.CARD: ScenarioAction.ActionType.LUMP_SUM,
    }
    action_type = kind_to_action.get(prod.kind, ScenarioAction.ActionType.LUMP_SUM)

    if prod.kind == FinancialProduct.Kind.INSURANCE:
        amount = prod.monthly_premium or 5_000_000
    elif prod.kind == FinancialProduct.Kind.LOAN:
        needed = (
            max(0, rec.goal.target_amount - rec.goal.saved_amount)
            if rec.goal
            else 1_500_000_000
        )
        amount = max(prod.min_amount or 500_000_000, needed or 1_000_000_000)
        if prod.max_amount:
            amount = min(amount, prod.max_amount)
    else:
        idle_cash = (
            BankAccount.objects.filter(
                user=request.user, status=BankAccount.Status.ACTIVE, include_in_idle_cash=True
            ).aggregate(s=Sum("balance"))["s"]
            or 0
        )
        amount = max(prod.min_amount or 200_000_000, int(idle_cash * 0.4))
        if prod.max_amount:
            amount = min(amount, prod.max_amount)

    months = prod.max_months or prod.min_months or 12
    waiting = prod.waiting_months or 0

    with transaction.atomic():
        scenario = Scenario.objects.create(
            user=request.user,
            goal=rec.goal,
            title=f"مسیر {prod.name}"[:80],
            is_baseline=False,
            annual_inflation_rate=Decimal("35.00"),
        )

        if (
            prod.kind == FinancialProduct.Kind.LOAN
            and waiting > 0
            and prod.deposit_multiplier
            and float(prod.deposit_multiplier) > 0
        ):
            deposit_amt = max(10_000_000, int(round(amount / float(prod.deposit_multiplier))))
            ScenarioAction.objects.create(
                scenario=scenario,
                action_type=ScenarioAction.ActionType.DEPOSIT,
                product=prod,
                title=f"سپرده‌گذاری اولیه برای {prod.name}"[:80],
                amount=deposit_amt,
                months=waiting,
                start_after_months=0,
            )

        ScenarioAction.objects.create(
            scenario=scenario,
            action_type=action_type,
            product=prod,
            title=prod.name[:80],
            amount=amount,
            months=months,
            start_after_months=waiting,
        )

        rec.scenario = scenario
        rec.status = Recommendation.Status.ACCEPTED
        rec.save(update_fields=["scenario", "status"])

    run_scenario_simulation(scenario, horizon_months=12, runs=500, save=True)
    messages.success(
        request,
        f"جهان موازی «{scenario.title}» ساخته و شبیه‌سازی شد؛ اکنون می‌توانید آن را کنار سایر مسیرها مقایسه کنید.",
    )
    return redirect("accounts:scenario_compare")


@login_required
@require_POST
def recommendation_status_view(request, pk: int):
    rec = get_object_or_404(Recommendation, pk=pk, user=request.user)
    new_status = request.POST.get("status")
    if new_status in (Recommendation.Status.ACCEPTED, Recommendation.Status.DISMISSED, Recommendation.Status.NEW):
        rec.status = new_status
        rec.save(update_fields=["status"])
        if new_status == Recommendation.Status.ACCEPTED:
            messages.success(request, f"پیشنهاد «{rec.product.name}» به عنوان پذیرفته‌شده ثبت شد.")
        elif new_status == Recommendation.Status.DISMISSED:
            messages.info(request, f"پیشنهاد «{rec.product.name}» از فهرست فعال کنار گذاشته شد.")
        else:
            messages.info(request, f"پیشنهاد «{rec.product.name}» دوباره به فهرست فعال برگشت.")
    return redirect("accounts:recommendation_list")


# -------------------- کاتالوگ محصولات مالی --------------------


@login_required
def product_list_view(request):
    kind_filter = request.GET.get("kind", "")
    q = (request.GET.get("q") or "").strip()

    products = FinancialProduct.objects.all().order_by("-is_active", "kind", "name")
    if kind_filter in {k for k, _ in FinancialProduct.Kind.choices}:
        products = products.filter(kind=kind_filter)
    if q:
        products = products.filter(Q(name__icontains=q) | Q(provider__icontains=q))

    event_labels = dict(LifeEventKind.choices)
    product_rows = []
    for p in products:
        covered_labels = [event_labels.get(code, code) for code in (p.covered_events or [])]
        product_rows.append({"product": p, "covered_labels": covered_labels})

    return render(
        request,
        "accounts/products/list.html",
        {
            "product_rows": product_rows,
            "kind_choices": FinancialProduct.Kind.choices,
            "kind_filter": kind_filter,
            "q": q,
        },
    )


@login_required
def product_create_view(request):
    form = FinancialProductForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        prod = form.save(commit=False)
        prod.is_sample = False
        prod.save()
        messages.success(request, f"محصول مالی «{prod.name}» به کاتالوگ اضافه شد.")
        return redirect("accounts:product_list")

    return render(
        request,
        "accounts/products/form.html",
        {"form": form, "is_edit": False},
    )


@login_required
def product_edit_view(request, pk: int):
    prod = get_object_or_404(FinancialProduct, pk=pk)
    form = FinancialProductForm(request.POST or None, instance=prod)
    if request.method == "POST" and form.is_valid():
        updated = form.save()
        messages.success(request, f"تغییرات محصول «{updated.name}» ذخیره شد.")
        return redirect("accounts:product_list")

    return render(
        request,
        "accounts/products/form.html",
        {"form": form, "product": prod, "is_edit": True},
    )


@login_required
@require_POST
def product_toggle_active_view(request, pk: int):
    prod = get_object_or_404(FinancialProduct, pk=pk)
    prod.is_active = not prod.is_active
    prod.save(update_fields=["is_active"])
    state_txt = "فعال" if prod.is_active else "غیرفعال"
    messages.info(request, f"محصول «{prod.name}» {state_txt} شد.")
    return redirect("accounts:product_list")


@login_required
@require_POST
def product_delete_view(request, pk: int):
    prod = get_object_or_404(FinancialProduct, pk=pk)
    name = prod.name
    prod.delete()
    messages.warning(request, f"محصول «{name}» از کاتالوگ حذف شد.")
    return redirect("accounts:product_list")


# -------------------- خرید پیش از خرید و پارک ۴۸ ساعته --------------------


@login_required
def purchase_check_view(request):
    form = PurchaseCheckForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        cd = form.cleaned_data
        pc = evaluate_purchase_check(
            user=request.user,
            title=cd["title"],
            amount=cd["amount"],
            installment_months=cd.get("installment_months", 0),
            category=cd.get("category"),
            impacted_goal=cd.get("impacted_goal"),
        )
        messages.success(request, f"اثر خرید «{pc.title}» روی جریان نقدی و امتیاز آرامش شما محاسبه شد.")
        return redirect(f"{redirect('accounts:purchase_check').url}?highlight={pc.pk}")

    checks = (
        PurchaseCheck.objects.filter(user=request.user)
        .select_related("category", "impacted_goal")
        .order_by("-created_at")
    )

    highlight_obj = None
    hl_id = request.GET.get("highlight")
    if hl_id and hl_id.isdigit():
        highlight_obj = checks.filter(pk=int(hl_id)).first()

    skipped_qs = checks.filter(status=PurchaseCheck.Status.SKIPPED)
    parked_qs = checks.filter(status=PurchaseCheck.Status.PARKED)
    stats = {
        "saved_total": skipped_qs.aggregate(s=Sum("amount"))["s"] or 0,
        "skipped_count": skipped_qs.count(),
        "parked_count": parked_qs.count(),
        "total_count": checks.count(),
    }

    user_accounts = BankAccount.objects.filter(user=request.user).order_by("-status", "title")
    active_goals = Goal.objects.filter(user=request.user, status=Goal.Status.ACTIVE).order_by("priority")

    return render(
        request,
        "accounts/purchase/index.html",
        {
            "form": form,
            "checks": checks,
            "highlight_obj": highlight_obj,
            "stats": stats,
            "user_accounts": user_accounts,
            "active_goals": active_goals,
            "now": timezone.now(),
        },
    )


@login_required
@require_POST
def purchase_park_view(request, pk: int):
    pc = get_object_or_404(PurchaseCheck, pk=pk, user=request.user)
    pc.status = PurchaseCheck.Status.PARKED
    pc.remind_at = timezone.now() + datetime.timedelta(hours=48)
    pc.save(update_fields=["status", "remind_at"])
    messages.info(
        request,
        f"خرید «{pc.title}» به مدت ۴۸ ساعت پارک شد؛ پس از پایان تایمر دوباره با آرامش تصمیم بگیرید.",
    )
    return redirect("accounts:purchase_check")


@login_required
@require_POST
def purchase_bought_view(request, pk: int):
    pc = get_object_or_404(PurchaseCheck, pk=pk, user=request.user)
    record_tx = request.POST.get("record_transaction") in ("1", "true", "on", "yes")
    account_id = request.POST.get("account_id")

    with transaction.atomic():
        pc.status = PurchaseCheck.Status.BOUGHT
        pc.remind_at = None
        pc.save(update_fields=["status", "remind_at"])

        if record_tx:
            account = None
            if account_id and str(account_id).isdigit():
                account = BankAccount.objects.filter(pk=int(account_id), user=request.user).first()
            if not account:
                account = BankAccount.objects.filter(
                    user=request.user, status=BankAccount.Status.ACTIVE
                ).first()

            if account:
                tx_amount = (
                    int(round(pc.amount / pc.installment_months))
                    if pc.installment_months and pc.installment_months > 0
                    else pc.amount
                )
                desc = (
                    f"قسط اول خرید: {pc.title}"
                    if pc.installment_months and pc.installment_months > 0
                    else f"ثبت از خرید پیش از خرید: {pc.title}"
                )
                Transaction.objects.create(
                    account=account,
                    direction=Direction.OUT,
                    amount=max(1, tx_amount),
                    occurred_at=timezone.now(),
                    category=pc.category,
                    merchant=pc.title[:100],
                    description=desc[:255],
                    source=DataSource.MANUAL,
                    categorized_by=Transaction.CategorizedBy.USER if pc.category else Transaction.CategorizedBy.DEFAULT,
                    confidence=100 if pc.category else 60,
                    needs_review=pc.category is None,
                )
                apply_balance_delta(account, Direction.OUT, max(1, tx_amount), sign=1)
                messages.success(
                    request,
                    f"خرید «{pc.title}» ثبت شد و تراکنش برداشت آن در حساب «{account.title}» منظور گردید.",
                )
                return redirect("accounts:purchase_check")

    messages.info(request, f"وضعیت «{pc.title}» به «خریداری شد» تغییر یافت.")
    return redirect("accounts:purchase_check")


@login_required
@require_POST
def purchase_skip_view(request, pk: int):
    pc = get_object_or_404(PurchaseCheck, pk=pk, user=request.user)
    transfer_to_goal = request.POST.get("transfer_to_goal") in ("1", "true", "on", "yes")
    goal_id = request.POST.get("goal_id")

    with transaction.atomic():
        pc.status = PurchaseCheck.Status.SKIPPED
        pc.remind_at = None
        pc.save(update_fields=["status", "remind_at"])

        if transfer_to_goal:
            goal = None
            if goal_id and str(goal_id).isdigit():
                goal = Goal.objects.filter(pk=int(goal_id), user=request.user).first()
            elif pc.impacted_goal_id:
                goal = pc.impacted_goal

            if goal:
                goal.saved_amount += pc.amount
                if goal.saved_amount >= goal.target_amount and goal.status == Goal.Status.ACTIVE:
                    goal.status = Goal.Status.DONE
                goal.save(update_fields=["saved_amount", "status"])
                messages.success(
                    request,
                    f"آفرین! پیروزی آرامش ثبت شد و مبلغ صرفه‌جویی‌شده به پس‌انداز هدف «{goal.title}» اضافه گردید.",
                )
                return redirect("accounts:purchase_check")

    messages.success(request, f"آفرین! انصراف از «{pc.title}» به عنوان «پیروزی آرامش» ثبت شد.")
    return redirect("accounts:purchase_check")


@login_required
def purchase_edit_view(request, pk: int):
    pc = get_object_or_404(PurchaseCheck, pk=pk, user=request.user)
    form = PurchaseCheckForm(request.POST or None, instance=pc, user=request.user)

    if request.method == "POST" and form.is_valid():
        cd = form.cleaned_data
        evaluate_purchase_check(
            user=request.user,
            title=cd["title"],
            amount=cd["amount"],
            installment_months=cd.get("installment_months", 0),
            category=cd.get("category"),
            impacted_goal=cd.get("impacted_goal"),
            instance=pc,
        )
        messages.success(request, f"خرید «{pc.title}» ویرایش و مجدداً ارزیابی شد.")
        return redirect(f"{redirect('accounts:purchase_check').url}?highlight={pc.pk}")

    return render(
        request,
        "accounts/purchase/edit.html",
        {"form": form, "purchase": pc},
    )


@login_required
@require_POST
def purchase_delete_view(request, pk: int):
    pc = get_object_or_404(PurchaseCheck, pk=pk, user=request.user)
    title = pc.title
    pc.delete()
    messages.warning(request, f"سابقهٔ بررسی خرید «{title}» حذف شد.")
    return redirect("accounts:purchase_check")


# ==================== ویوهای گام ۹: بازنشانی دمو، مرکز هشدارها و کارنامهٔ دقت همزاد ====================


@login_required
@require_POST
def demo_sara_reset_view(request):
    """بازنشانی کامل داده‌های دموی سارا (فقط در حالت DEBUG=True)."""
    if not settings.DEBUG:
        messages.error(request, "بازنشانی دادهٔ دمو فقط در محیط توسعه (DEBUG=True) مجاز است.")
        return redirect("accounts:dashboard")

    call_command("seed_hamzad", reset=True)
    sara = User.objects.filter(phone=DEMO_SARA_PHONE).first()
    if sara:
        login(request, sara, backend="django.contrib.auth.backends.ModelBackend")
        messages.success(request, "داده‌های دموی سارا با موفقیت به حالت اولیه بازنشانی شد.")
        return redirect("accounts:dashboard")

    messages.warning(request, "بازنشانی انجام شد اما اکانت سارا پیدا نشد.")
    return redirect("accounts:landing")


# -------------------- مرکز هشدارها --------------------


@login_required
def alert_list_view(request):
    severity_filter = request.GET.get("severity", "")
    kind_filter = request.GET.get("kind", "")
    read_filter = request.GET.get("read", "all")

    qs = Alert.objects.filter(user=request.user).order_by("is_read", "-created_at")

    if severity_filter in {k for k, _ in Alert.Severity.choices}:
        qs = qs.filter(severity=severity_filter)
    if kind_filter in {k for k, _ in Alert.Kind.choices}:
        qs = qs.filter(kind=kind_filter)
    if read_filter == "unread":
        qs = qs.filter(is_read=False)
    elif read_filter == "read":
        qs = qs.filter(is_read=True)

    alert_rows = [
        {
            "alert": a,
            "action_url": _alert_action_url(a.kind),
        }
        for a in qs
    ]

    all_user_alerts = Alert.objects.filter(user=request.user)
    counts = {
        "unread": all_user_alerts.filter(is_read=False).count(),
        "danger": all_user_alerts.filter(is_read=False, severity=Alert.Severity.DANGER).count(),
        "warning": all_user_alerts.filter(is_read=False, severity=Alert.Severity.WARNING).count(),
        "total": all_user_alerts.count(),
    }

    return render(
        request,
        "accounts/alerts/list.html",
        {
            "alert_rows": alert_rows,
            "counts": counts,
            "severity_choices": Alert.Severity.choices,
            "kind_choices": Alert.Kind.choices,
            "severity_filter": severity_filter,
            "kind_filter": kind_filter,
            "read_filter": read_filter,
        },
    )


@login_required
@require_POST
def alert_refresh_view(request):
    created = refresh_user_alerts(request.user)
    if created:
        messages.success(request, f"{created} هشدار هوشمند جدید بر اساس وضعیت امروز شما تولید شد.")
    else:
        messages.info(request, "وضعیت بررسی شد؛ هشدار جدیدی فراتر از موارد فعلی وجود ندارد.")
    return redirect("accounts:alert_list")


@login_required
@require_POST
def alert_mark_read_view(request, pk: int):
    alert = get_object_or_404(Alert, pk=pk, user=request.user)
    if request.POST.get("toggle") == "1":
        alert.is_read = not alert.is_read
    else:
        alert.is_read = True
    alert.save(update_fields=["is_read"])

    unread_count = Alert.objects.filter(user=request.user, is_read=False).count()
    is_ajax = (
        request.headers.get("x-requested-with") == "XMLHttpRequest"
        or "application/json" in request.headers.get("accept", "")
    )
    if is_ajax:
        return JsonResponse(
            {
                "ok": True,
                "is_read": alert.is_read,
                "unread_count": unread_count,
            }
        )

    messages.info(request, "وضعیت هشدار به‌روزرسانی شد.")
    next_url = _safe_next_url(request)
    if next_url:
        return redirect(next_url)
    return redirect("accounts:alert_list")


@login_required
@require_POST
def alert_mark_all_read_view(request):
    updated = Alert.objects.filter(user=request.user, is_read=False).update(is_read=True)
    if updated:
        messages.success(request, f"{updated} هشدار به عنوان خوانده‌شده علامت‌گذاری شد.")
    else:
        messages.info(request, "همهٔ هشدارها از قبل خوانده شده‌اند.")
    return redirect("accounts:alert_list")


@login_required
@require_POST
def alert_delete_view(request, pk: int):
    alert = get_object_or_404(Alert, pk=pk, user=request.user)
    alert.delete()
    messages.warning(request, "هشدار حذف شد.")
    return redirect("accounts:alert_list")


# -------------------- کارنامهٔ دقت همزاد (ForecastAudit) --------------------


@login_required
def audit_list_view(request):
    """کارنامهٔ شفاف دقت پیش‌بینی‌های همزاد در برابر واقعیت ماه‌به‌ماه جلالی."""
    audits = list(
        ForecastAudit.objects.filter(user=request.user)
        .select_related("scenario")
        .order_by("-jalali_year", "-jalali_month")
    )

    total_count = len(audits)
    in_band_count = sum(1 for a in audits if a.in_confidence_band)
    accuracy_pct = round((in_band_count / total_count) * 100, 1) if total_count else 0.0

    audit_rows = []
    abs_diffs = []
    for a in audits:
        diff_from_p50 = a.actual_balance - a.predicted_p50
        abs_diffs.append(abs(diff_from_p50))
        audit_rows.append(
            {
                "audit": a,
                "month_label": f"{JALALI_MONTH_NAMES.get(a.jalali_month, a.jalali_month)} {a.jalali_year}",
                "diff_from_p50": diff_from_p50,
            }
        )
    avg_abs_drift = int(round(sum(abs_diffs) / len(abs_diffs))) if abs_diffs else 0

    chronological = list(reversed(audits))
    audit_chart = {
        "labels": [f"{a.jalali_year}/{a.jalali_month:02d}" for a in chronological],
        "p10": [_rial_to_toman_int(a.predicted_p10) for a in chronological],
        "p50": [_rial_to_toman_int(a.predicted_p50) for a in chronological],
        "p90": [_rial_to_toman_int(a.predicted_p90) for a in chronological],
        "actual": [_rial_to_toman_int(a.actual_balance) for a in chronological],
        "in_band": [a.in_confidence_band for a in chronological],
    }

    return render(
        request,
        "accounts/accuracy/list.html",
        {
            "audit_rows": audit_rows,
            "total_count": total_count,
            "in_band_count": in_band_count,
            "out_band_count": total_count - in_band_count,
            "accuracy_pct": accuracy_pct,
            "avg_abs_drift": avg_abs_drift,
            "audit_chart": audit_chart,
            "generate_form": ForecastAuditGenerateForm(),
        },
    )


@login_required
@require_POST
def audit_generate_view(request):
    """استخراج خودکار بازهٔ p10/p50/p90 از آخرین شبیه‌سازی مسیر فعال و ثبت ارزیابی دقت."""
    form = ForecastAuditGenerateForm(request.POST)
    if not form.is_valid():
        messages.error(request, "لطفاً سال و ماه جلالی معتبری انتخاب کنید.")
        return redirect("accounts:audit_list")

    jy = form.cleaned_data["jalali_year"]
    jm = form.cleaned_data["jalali_month"]
    actual_balance = form.cleaned_data.get("actual_balance")
    drift_reason = (form.cleaned_data.get("drift_reason") or "").strip()

    if actual_balance is None:
        actual_balance = (
            BankAccount.objects.filter(user=request.user, status=BankAccount.Status.ACTIVE)
            .aggregate(s=Sum("balance"))["s"]
            or 0
        )

    scenario = (
        Scenario.objects.filter(user=request.user, is_selected=True).first()
        or ensure_baseline_scenario(request.user)
    )
    sim_result = _ensure_scenario_result(scenario)

    target_key = f"{jy}/{jm:02d}"
    matched_month = next(
        (m for m in (sim_result.monthly or []) if m.get("month") == target_key),
        None,
    )

    fallback_note = ""
    if matched_month:
        p10 = int(matched_month["p10"])
        p50 = int(matched_month["p50"])
        p90 = int(matched_month["p90"])
    elif sim_result.monthly:
        first_m = sim_result.monthly[0]
        p10 = int(first_m["p10"])
        p50 = int(first_m["p50"])
        p90 = int(first_m["p90"])
        fallback_note = " (از نزدیک‌ترین افق شبیه‌سازی استفاده شد)"
    else:
        p50 = actual_balance
        p10 = int(round(actual_balance * 0.85))
        p90 = int(round(actual_balance * 1.15))
        fallback_note = " (برآورد پایه)"

    audit, created = ForecastAudit.objects.update_or_create(
        user=request.user,
        jalali_year=jy,
        jalali_month=jm,
        defaults={
            "scenario": scenario,
            "predicted_p10": p10,
            "predicted_p50": p50,
            "predicted_p90": p90,
            "actual_balance": actual_balance,
            "drift_reason": drift_reason,
        },
    )

    band_msg = "درون بازهٔ اطمینان p10..p90 قرار گرفت" if audit.in_confidence_band else "خارج از بازهٔ پیش‌بینی بود"
    verb = "ثبت" if created else "به‌روزرسانی"
    messages.success(
        request,
        f"ارزیابی دقت ماه {target_key} {verb} شد{fallback_note}؛ واقعیت {band_msg}.",
    )
    return redirect("accounts:audit_list")


@login_required
def audit_create_view(request):
    form = ForecastAuditForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        audit = form.save(commit=False)
        audit.user = request.user
        audit.save()
        messages.success(
            request,
            f"ارزیابی ماه {audit.jalali_year}/{audit.jalali_month:02d} با موفقیت ثبت شد.",
        )
        return redirect("accounts:audit_list")

    return render(
        request,
        "accounts/accuracy/form.html",
        {"form": form, "is_edit": False},
    )


@login_required
def audit_edit_view(request, pk: int):
    audit = get_object_or_404(ForecastAudit, pk=pk, user=request.user)
    form = ForecastAuditForm(request.POST or None, instance=audit, user=request.user)
    if request.method == "POST" and form.is_valid():
        updated = form.save()
        messages.success(
            request,
            f"ارزیابی ماه {updated.jalali_year}/{updated.jalali_month:02d} به‌روزرسانی شد.",
        )
        return redirect("accounts:audit_list")

    return render(
        request,
        "accounts/accuracy/form.html",
        {"form": form, "audit": audit, "is_edit": True},
    )


@login_required
@require_POST
def audit_delete_view(request, pk: int):
    audit = get_object_or_404(ForecastAudit, pk=pk, user=request.user)
    label = f"{audit.jalali_year}/{audit.jalali_month:02d}"
    audit.delete()
    messages.warning(request, f"ارزیابی دقت ماه {label} حذف شد.")
    return redirect("accounts:audit_list")