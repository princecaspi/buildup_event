import datetime
from decimal import Decimal
import os
import random
import sys

import django
import jdatetime

# تنظیم محیط جنگو (مطابق settings.py پروژه شما)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "djangoProject.settings")
django.setup()

from django.db import transaction
from django.utils import timezone

from app.models import (
    Alert,
    BankAccount,
    Budget,
    Category,
    CityTier,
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
    PeerProfile,
    PurchaseCheck,
    RawRecord,
    Recommendation,
    RecurringItem,
    RiskLevel,
    Scenario,
    ScenarioAction,
    SimulationResult,
    Transaction,
    User,
    add_jalali_months,
    jalali_month_days,
)
from app.services.alerts import refresh_user_alerts
from app.services.purchase import evaluate_purchase_check
from app.services.recommender import generate_recommendations
from app.services.simulator import run_scenario_simulation


def make_jalali_dt(jy: int, jm: int, jd: int, hour: int = 12, minute: int = 0) -> datetime.datetime:
    safe_day = min(jd, jalali_month_days(jy, jm))
    g_dt = jdatetime.datetime(jy, jm, safe_day, hour, minute).togregorian()
    return timezone.make_aware(g_dt) if timezone.is_naive(g_dt) else g_dt


def shift_ym(jy: int, jm: int, delta: int) -> tuple[int, int]:
    total = (jy * 12 + (jm - 1)) + delta
    ny, zm = divmod(total, 12)
    return ny, zm + 1


def seed_categories() -> dict[str, Category]:
    specs = [
        # درآمدها
        ("حقوق و دستمزد", "salary", Direction.IN, True, "bi-cash-stack"),
        ("پروژه و کار آزاد", "freelance", Direction.IN, False, "bi-laptop"),
        # هزینه‌های ضروری
        ("اجاره و مسکن", "rent", Direction.OUT, True, "bi-house-door"),
        ("اقساط و تسهیلات", "installment", Direction.OUT, True, "bi-bank"),
        ("خوراک و سوپرمارکت", "groceries", Direction.OUT, True, "bi-cart3"),
        ("حمل‌ونقل و سوخت", "transport", Direction.OUT, True, "bi-car-front"),
        ("درمان و دارو", "health", Direction.OUT, True, "bi-heart-pulse"),
        ("قبوض و اینترنت", "utilities", Direction.OUT, True, "bi-lightning-charge"),
        ("بیمه و پوشش مالی", "insurance", Direction.OUT, True, "bi-shield-check"),
        # هزینه‌های غیرضروری (مناسب اسلایدرهای اصلاح خرج و نشت‌سنج)
        ("رستوران و کافه", "restaurant", Direction.OUT, False, "bi-cup-hot"),
        ("پوشاک و خرید شخصی", "clothing", Direction.OUT, False, "bi-bag"),
        ("اشتراک و سرویس‌ها", "subscription", Direction.OUT, False, "bi-repeat"),
        ("تفریح و سفر", "entertainment", Direction.OUT, False, "bi-controller"),
        ("پس‌انداز و سرمایه‌گذاری", "savings", Direction.OUT, False, "bi-piggy-bank"),
        ("سایر هزینه‌ها", "other_out", Direction.OUT, False, "bi-three-dots"),
    ]
    cats = {}
    for name, slug, direction, is_essential, icon in specs:
        obj, _ = Category.objects.update_or_create(
            slug=slug,
            defaults={
                "name": name,
                "direction": direction,
                "is_essential": is_essential,
                "icon": icon,
            },
        )
        cats[slug] = obj
    return cats


def seed_peer_profiles():
    """ساخت ۳۰ پروفایل ساختگی متنوع برای مدل یادگیری تطبیقی افراد مشابه (Cold-Start & Shrinkage)."""
    PeerProfile.objects.filter(is_synthetic=True).delete()
    rng = random.Random(1405)

    archetypes = [
        ("حقوق‌بگیر مجرد کلان‌شهر", 28, 1, FinancialProfile.Marital.SINGLE, FinancialProfile.Housing.RENT, CityTier.METRO, FinancialProfile.Employment.SALARIED, 420_000_000),
        ("کارمند متأهل مستأجر", 34, 3, FinancialProfile.Marital.MARRIED, FinancialProfile.Housing.RENT, CityTier.METRO, FinancialProfile.Employment.SALARIED, 580_000_000),
        ("فریلنسر جوان", 26, 1, FinancialProfile.Marital.SINGLE, FinancialProfile.Housing.FAMILY, CityTier.METRO, FinancialProfile.Employment.FREELANCE, 360_000_000),
        ("صاحب کسب‌وکار مرکز استان", 39, 4, FinancialProfile.Marital.MARRIED, FinancialProfile.Housing.OWNER, CityTier.PROVINCE_CAPITAL, FinancialProfile.Employment.BUSINESS, 750_000_000),
        ("کارمند مالک مرکز استان", 32, 2, FinancialProfile.Marital.MARRIED, FinancialProfile.Housing.OWNER, CityTier.PROVINCE_CAPITAL, FinancialProfile.Employment.SALARIED, 480_000_000),
        ("کارمند شهرستان", 30, 2, FinancialProfile.Marital.MARRIED, FinancialProfile.Housing.RENT, CityTier.TOWN, FinancialProfile.Employment.SALARIED, 310_000_000),
    ]

    peers = []
    for idx in range(30):
        base = archetypes[idx % len(archetypes)]
        persona, age, fam, marital, housing, city_tier, emp, base_inc = base
        inc = int(base_inc * rng.uniform(0.85, 1.25))
        stats = {
            "groceries": {"mean": int(inc * rng.uniform(0.14, 0.20)), "std": int(inc * 0.03)},
            "restaurant": {"mean": int(inc * rng.uniform(0.08, 0.15)), "std": int(inc * 0.04)},
            "transport": {"mean": int(inc * rng.uniform(0.05, 0.10)), "std": int(inc * 0.02)},
            "utilities": {"mean": int(inc * rng.uniform(0.03, 0.05)), "std": int(inc * 0.01)},
            "health": {"mean": int(inc * rng.uniform(0.03, 0.06)), "std": int(inc * 0.025)},
            "clothing": {"mean": int(inc * rng.uniform(0.05, 0.11)), "std": int(inc * 0.04)},
            "entertainment": {"mean": int(inc * rng.uniform(0.04, 0.09)), "std": int(inc * 0.03)},
            "subscription": {"mean": int(inc * rng.uniform(0.01, 0.03)), "std": int(inc * 0.005)},
        }
        peers.append(
            PeerProfile(
                persona=f"{persona} #{idx + 1}",
                age=max(20, age + rng.randint(-4, 5)),
                family_size=fam,
                marital_status=marital,
                housing=housing,
                city_tier=city_tier,
                employment=emp,
                risk_level=rng.choice([RiskLevel.LOW, RiskLevel.MEDIUM, RiskLevel.HIGH]),
                monthly_income=inc,
                savings_rate_mean=round(rng.uniform(0.08, 0.24), 2),
                category_stats=stats,
                is_synthetic=True,
            )
        )
    PeerProfile.objects.bulk_create(peers)


def seed_products() -> dict[str, FinancialProduct]:
    specs = [
        (
            "loan_instant",
            {
                "kind": FinancialProduct.Kind.LOAN,
                "name": "وام فوری ۲۳٪ بدون سپرده",
                "provider": "بانک نمونه (فوری)",
                "annual_rate": Decimal("23.00"),
                "min_amount": 500_000_000,
                "max_amount": 4_000_000_000,
                "min_months": 12,
                "max_months": 24,
                "waiting_months": 0,
                "min_monthly_income": 250_000_000,
                "risk_level": RiskLevel.MEDIUM,
                "is_sponsored": False,
                "is_active": True,
            },
        ),
        (
            "loan_deposit",
            {
                "kind": FinancialProduct.Kind.LOAN,
                "name": "وام سپرده‌گذاری ۴ ماهه ۱۴٪",
                "provider": "بانک ملت (طرح امتیازی)",
                "annual_rate": Decimal("14.00"),
                "min_amount": 500_000_000,
                "max_amount": 5_000_000_000,
                "min_months": 12,
                "max_months": 36,
                "waiting_months": 4,
                "deposit_multiplier": Decimal("2.00"),
                "min_monthly_income": 250_000_000,
                "risk_level": RiskLevel.LOW,
                "is_sponsored": False,
                "is_active": True,
            },
        ),
        (
            "loan_qarz",
            {
                "kind": FinancialProduct.Kind.LOAN,
                "name": "وام قرض‌الحسنه ۴٪ مهربانی",
                "provider": "بانک مهر ایران",
                "annual_rate": Decimal("4.00"),
                "min_amount": 200_000_000,
                "max_amount": 2_000_000_000,
                "min_months": 12,
                "max_months": 24,
                "waiting_months": 3,
                "deposit_multiplier": Decimal("1.50"),
                "min_monthly_income": 200_000_000,
                "risk_level": RiskLevel.VERY_LOW,
                "is_sponsored": False,
                "is_active": True,
            },
        ),
        (
            "deposit_short",
            {
                "kind": FinancialProduct.Kind.DEPOSIT,
                "name": "سپرده کوتاه‌مدت روزشمار ۱۸٪",
                "provider": "بلوبانک",
                "annual_rate": Decimal("18.00"),
                "min_amount": 50_000_000,
                "max_amount": 20_000_000_000,
                "min_months": 1,
                "max_months": 12,
                "risk_level": RiskLevel.VERY_LOW,
                "is_active": True,
            },
        ),
        (
            "deposit_long",
            {
                "kind": FinancialProduct.Kind.DEPOSIT,
                "name": "سپرده یک‌ساله ۲۲.۵٪",
                "provider": "بانک سامان",
                "annual_rate": Decimal("22.50"),
                "min_amount": 100_000_000,
                "max_amount": 20_000_000_000,
                "min_months": 12,
                "max_months": 24,
                "risk_level": RiskLevel.VERY_LOW,
                "is_active": True,
            },
        ),
        (
            "fund_fixed",
            {
                "kind": FinancialProduct.Kind.FUND,
                "name": "صندوق درآمد ثابت یاقوت (۲۹٪)",
                "provider": "تأمین سرمایه نمونه",
                "annual_rate": Decimal("29.00"),
                "min_amount": 50_000_000,
                "max_amount": 50_000_000_000,
                "risk_level": RiskLevel.LOW,
                "is_sponsored": True,
                "disclosure_note": "همزاد بابت معرفی این صندوق کارمزد همکاری دریافت می‌کند، اما امتیازدهی صرفاً بر پایهٔ سود و آرامش شماست.",
                "is_active": True,
            },
        ),
        (
            "fund_gold",
            {
                "kind": FinancialProduct.Kind.FUND,
                "name": "صندوق سرمایه‌گذاری طلای عیار",
                "provider": "کارگزاری مفید",
                "annual_rate": Decimal("38.00"),
                "min_amount": 50_000_000,
                "max_amount": 50_000_000_000,
                "risk_level": RiskLevel.MEDIUM,
                "is_active": True,
            },
        ),
        (
            "fund_equity",
            {
                "kind": FinancialProduct.Kind.FUND,
                "name": "صندوق سهامی اهرمی پرریسک",
                "provider": "سبدگردان آگاه",
                "annual_rate": Decimal("48.00"),
                "min_amount": 100_000_000,
                "max_amount": 50_000_000_000,
                "risk_level": RiskLevel.VERY_HIGH,
                "is_active": True,
            },
        ),
        (
            "ins_health",
            {
                "kind": FinancialProduct.Kind.INSURANCE,
                "name": "بیمه درمان تکمیلی و حوادث",
                "provider": "بیمه سامان",
                "monthly_premium": 12_000_000,  # ۱.۲ میلیون تومان ماهانه
                "risk_level": RiskLevel.VERY_LOW,
                "covered_events": [LifeEventKind.ACCIDENT],
                "is_active": True,
            },
        ),
        (
            "ins_life_income",
            {
                "kind": FinancialProduct.Kind.INSURANCE,
                "name": "بیمه عمر و وقفهٔ درآمد",
                "provider": "بیمه پاسارگاد",
                "monthly_premium": 18_000_000,  # ۱.۸ میلیون تومان ماهانه
                "risk_level": RiskLevel.VERY_LOW,
                "covered_events": [LifeEventKind.ACCIDENT, LifeEventKind.JOB_LOSS],
                "is_active": True,
            },
        ),
    ]
    products = {}
    for key, data in specs:
        obj, _ = FinancialProduct.objects.update_or_create(name=data["name"], defaults=data)
        products[key] = obj
    return products


def get_or_create_target_user(user_id: int) -> User:
    user = User.objects.filter(pk=user_id).first()
    if user:
        changed = False
        if not user.first_name:
            user.first_name = "سارا"
            changed = True
        if not user.last_name:
            user.last_name = "رضایی"
            changed = True
        if not user.birth_date:
            user.birth_date = datetime.date(1996, 5, 14)
            changed = True
        if not user.job:
            user.job = "طراح محصول"
            changed = True
        if not user.city:
            user.city = "تهران"
            changed = True
        if changed:
            user.save()
        return user

    # اگر کاربری با این آیدی وجود نداشت، می‌سازیم
    phone = "09120000000" if not User.objects.filter(phone="09120000000").exists() else f"091200000{user_id:02d}"
    user = User(
        id=user_id,
        phone=phone,
        first_name="سارا",
        last_name="رضایی",
        email="sara@hamzad.demo",
        birth_date=datetime.date(1996, 5, 14),
        gender="f",
        education="کارشناسی ارشد",
        job="طراح محصول",
        province="تهران",
        city="تهران",
        is_active=True,
    )
    user.set_password("12345678")
    user.save()
    return user


@transaction.atomic
def seed_for_user(user_id: int = 1):
    print(f"--- شروع پر کردن دیتای کامل نمایشی همزاد برای User #{user_id} ---")

    cats = seed_categories()
    seed_peer_profiles()
    products = seed_products()
    user = get_or_create_target_user(user_id)

    # پاک‌سازی داده‌های مالی قبلی همین کاربر برای جلوگیری از تکرار
    Alert.objects.filter(user=user).delete()
    ForecastAudit.objects.filter(user=user).delete()
    PurchaseCheck.objects.filter(user=user).delete()
    Recommendation.objects.filter(user=user).delete()
    Scenario.objects.filter(user=user).delete()
    RecurringItem.objects.filter(user=user).delete()
    Budget.objects.filter(user=user).delete()
    Goal.objects.filter(user=user).delete()
    MerchantRule.objects.filter(user=user).delete()
    BankAccount.objects.filter(user=user).delete()
    Consent.objects.filter(user=user).delete()

    now = timezone.now()
    today = timezone.localdate()
    today_j = jdatetime.date.fromgregorian(date=today)

    # ۱. پروفایل مالی (درآمد ۴۵ میلیون تومان ماهانه، مستأجر کلان‌شهر، هدف صندوق اضطراری ۳ ماه)
    FinancialProfile.objects.update_or_create(
        user=user,
        defaults={
            "marital_status": FinancialProfile.Marital.SINGLE,
            "dependents": 0,
            "housing": FinancialProfile.Housing.RENT,
            "city_tier": CityTier.METRO,
            "employment": FinancialProfile.Employment.SALARIED,
            "monthly_income": 450_000_000,  # ۴۵ میلیون تومان (ریال)
            "risk_level": RiskLevel.MEDIUM,
            "emergency_months_target": 3,
            "onboarding_completed": True,
        },
    )

    # ۲. رضایت‌های فعال (و یک رضایت لغوشده برای نمایش تاریخچه در صفحه رضایت‌ها)
    for kind in (Consent.Kind.BANK_API, Consent.Kind.SMS, Consent.Kind.STATEMENT, Consent.Kind.PEER_DATA):
        Consent.objects.create(user=user, kind=kind)

    # ۳. حساب‌های بانکی (طوری تنظیم شده که پول خوابیده مازاد بر صندوق اضطراری تشخیص داده شود)
    acc_main = BankAccount.objects.create(
        user=user,
        title="حساب حقوقی بلوبانک",
        bank_name="بلوبانک",
        last4="4821",
        kind=BankAccount.Kind.BANK,
        source=DataSource.API,
        status=BankAccount.Status.ACTIVE,
        balance=1_180_000_000,  # ۱۱۸ میلیون تومان
        balance_updated_at=now,
        last_synced_at=now - datetime.timedelta(hours=3),
        include_in_idle_cash=True,
    )
    acc_savings = BankAccount.objects.create(
        user=user,
        title="حساب پس‌انداز بانک ملت",
        bank_name="بانک ملت",
        last4="9034",
        kind=BankAccount.Kind.SAVINGS,
        source=DataSource.SMS,
        status=BankAccount.Status.ACTIVE,
        balance=520_000_000,  # ۵۲ میلیون تومان
        balance_updated_at=now,
        last_synced_at=now - datetime.timedelta(days=1),
        include_in_idle_cash=True,
    )
    acc_cash = BankAccount.objects.create(
        user=user,
        title="کیف پول نقد",
        bank_name="",
        last4="",
        kind=BankAccount.Kind.CASH,
        source=DataSource.MANUAL,
        status=BankAccount.Status.ACTIVE,
        balance=35_000_000,  # ۳.۵ میلیون تومان
        balance_updated_at=now,
        include_in_idle_cash=False,
    )

    # ۴. قوانین پذیرنده یادگرفته‌شده (حافظهٔ یادگیری همزاد)
    rules_data = [
        ("اسنپ فود", Direction.OUT, cats["restaurant"], 19),
        ("کافه لمیز", Direction.OUT, cats["restaurant"], 11),
        ("افق کوروش", Direction.OUT, cats["groceries"], 16),
        ("دیجی کالا", Direction.OUT, cats["clothing"], 7),
        ("اسنپ", Direction.OUT, cats["transport"], 24),
        ("شرکت فناوری آینده", Direction.IN, cats["salary"], 5),
    ]
    for kw, direction, cat, hits in rules_data:
        MerchantRule.objects.create(
            user=user, keyword=kw, direction=direction, category=cat, hit_count=hits
        )

    # ۵. تعهدات و درآمدهای تکراری (شامل برخورد سررسید اجاره + قسط در ۴ روز آینده!)
    rec_salary = RecurringItem.objects.create(
        user=user,
        account=acc_main,
        category=cats["salary"],
        title="واریز حقوق ماهانه",
        kind=RecurringItem.Kind.SALARY,
        direction=Direction.IN,
        amount=450_000_000,  # ۴۵ میلیون تومان
        interval_months=1,
        next_due=today + datetime.timedelta(days=9),
        confirmed=True,
        is_active=True,
    )
    rec_rent = RecurringItem.objects.create(
        user=user,
        account=acc_main,
        category=cats["rent"],
        title="اجاره آپارتمان",
        kind=RecurringItem.Kind.RENT,
        direction=Direction.OUT,
        amount=160_000_000,  # ۱۶ میلیون تومان
        interval_months=1,
        next_due=today + datetime.timedelta(days=4),  # هم‌زمان با قسط -> ایجاد برخورد نقدینگی!
        confirmed=True,
        is_active=True,
    )
    rec_loan = RecurringItem.objects.create(
        user=user,
        account=acc_main,
        category=cats["installment"],
        title="قسط وام لوازم خانگی",
        kind=RecurringItem.Kind.INSTALLMENT,
        direction=Direction.OUT,
        amount=65_000_000,  # ۶.۵ میلیون تومان
        interval_months=1,
        next_due=today + datetime.timedelta(days=4),  # برخورد در همین روز!
        remaining_count=9,
        confirmed=True,
        is_active=True,
    )
    # یک مورد کشف‌شدهٔ خودکار منتظر تأیید کاربر
    RecurringItem.objects.create(
        user=user,
        account=acc_main,
        category=cats["utilities"],
        title="اینترنت فیبر نوری مخابرات",
        kind=RecurringItem.Kind.SUBSCRIPTION,
        direction=Direction.OUT,
        amount=6_500_000,
        interval_months=1,
        next_due=today + datetime.timedelta(days=11),
        detected_automatically=True,
        confirmed=False,
        is_active=True,
    )

    # ۶. هدف‌های مالی (صندوق اضطراری عمداً نیمه‌کاره است تا موتور پیشنهاد به صندوق پرریسک «نه» بگوید)
    goal_car = Goal.objects.create(
        user=user,
        title="خرید خودروی ۲۰۷",
        kind=Goal.Kind.PURCHASE,
        target_amount=5_500_000_000,  # ۵۵۰ میلیون تومان
        saved_amount=1_700_000_000,   # ۱۷۰ میلیون تومان
        target_date=add_jalali_months(today, 14),
        priority=1,
        status=Goal.Status.ACTIVE,
    )
    Goal.objects.create(
        user=user,
        title="صندوق اضطراری ۳ ماهه",
        kind=Goal.Kind.EMERGENCY,
        target_amount=950_000_000,  # ۹۵ میلیون تومان
        saved_amount=520_000_000,   # ۵۲ میلیون تومان (هنوز تکمیل نشده)
        target_date=add_jalali_months(today, 5),
        priority=2,
        status=Goal.Status.ACTIVE,
    )

    # ۷. بودجه‌های ماه جلالی جاری
    Budget.objects.create(user=user, category=cats["restaurant"], monthly_limit=45_000_000, alert_threshold_pct=80)
    Budget.objects.create(user=user, category=cats["groceries"], monthly_limit=70_000_000, alert_threshold_pct=80)
    Budget.objects.create(user=user, category=cats["clothing"], monthly_limit=30_000_000, alert_threshold_pct=80)
    Budget.objects.create(user=user, category=cats["transport"], monthly_limit=28_000_000, alert_threshold_pct=80)

    # ۸. تراکنش‌های ۵ ماه جلالی (۴ ماه گذشته + ماه جاری) برای آموزش واقعی مدل رفتاری (w = 5/(5+3) = 62.5%)
    rng = random.Random(2026)
    created_txs = []

    for m_offset in (-4, -3, -2, -1, 0):
        jy, jm = shift_ym(today_j.year, today_j.month, m_offset)
        max_day = today_j.day if m_offset == 0 else jalali_month_days(jy, jm)

        # حقوق ماهانه
        if max_day >= 1:
            created_txs.append(
                Transaction.objects.create(
                    account=acc_main,
                    direction=Direction.IN,
                    amount=450_000_000,
                    occurred_at=make_jalali_dt(jy, jm, 1, 9, 15),
                    category=cats["salary"],
                    merchant="شرکت فناوری آینده",
                    description="واریز حقوق ماهانه",
                    source=DataSource.API,
                    categorized_by=Transaction.CategorizedBy.RULE,
                    confidence=95,
                    recurring_item=rec_salary,
                )
            )

        # درآمد پروژه فریلنس در برخی ماه‌ها
        if m_offset in (-3, -1, 0) and max_day >= 5:
            created_txs.append(
                Transaction.objects.create(
                    account=acc_main,
                    direction=Direction.IN,
                    amount=rng.choice([55_000_000, 70_000_000, 85_000_000]),
                    occurred_at=make_jalali_dt(jy, jm, min(14, max_day), 15, 30),
                    category=cats["freelance"],
                    merchant="تسویه پروژه طراحی رابط",
                    description="حواله پایا - پروژه جانبی",
                    source=DataSource.SMS,
                    categorized_by=Transaction.CategorizedBy.AI,
                    confidence=85,
                )
            )

        # اجاره و قسط ثابت
        if max_day >= 3:
            created_txs.append(
                Transaction.objects.create(
                    account=acc_main,
                    direction=Direction.OUT,
                    amount=160_000_000,
                    occurred_at=make_jalali_dt(jy, jm, min(3, max_day), 11, 0),
                    category=cats["rent"],
                    merchant="اجاره آپارتمان",
                    description="انتقال پایا اجاره ماهانه",
                    source=DataSource.API,
                    categorized_by=Transaction.CategorizedBy.USER,
                    confidence=100,
                    recurring_item=rec_rent,
                )
            )
            created_txs.append(
                Transaction.objects.create(
                    account=acc_main,
                    direction=Direction.OUT,
                    amount=65_000_000,
                    occurred_at=make_jalali_dt(jy, jm, min(4, max_day), 10, 20),
                    category=cats["installment"],
                    merchant="قسط وام لوازم خانگی",
                    description="برداشت خودکار قسط تسهیلات",
                    source=DataSource.API,
                    categorized_by=Transaction.CategorizedBy.RULE,
                    confidence=95,
                    recurring_item=rec_loan,
                )
            )

        # الگوی تکراری «باشگاه بدنسازی» (بدون RecurringItem؛ تا دکمهٔ اسکن در ارائه زنده آن را کشف کند!)
        if m_offset in (-3, -2, -1):
            created_txs.append(
                Transaction.objects.create(
                    account=acc_main,
                    direction=Direction.OUT,
                    amount=14_000_000,
                    occurred_at=make_jalali_dt(jy, jm, 8, 17, 45),
                    category=cats["entertainment"],
                    merchant="باشگاه ورزشی تندیس",
                    description="شهریه ماهانه باشگاه بدنسازی",
                    source=DataSource.SMS,
                    categorized_by=Transaction.CategorizedBy.AI,
                    confidence=80,
                )
            )

        # خرج‌های متغیر ماهانه با نوسان طبیعی برای یادگیری mean و std هر دسته
        monthly_var_specs = [
            # (category, merchant, count, min_rial, max_rial)
            (cats["groceries"], "افق کوروش", 4, 14_000_000, 19_000_000),
            (cats["restaurant"], "اسنپ فود", 5, 8_500_000, 12_500_000),
            (cats["restaurant"], "کافه لمیز", 3, 3_500_000, 5_500_000),
            (cats["transport"], "اسنپ", 4, 4_500_000, 7_000_000),
            (cats["utilities"], "قبض برق و اینترنت", 2, 4_500_000, 7_500_000),
            (cats["clothing"], "دیجی کالا", 2, 12_000_000, 19_000_000),
            (cats["health"], "داروخانه رازی", 1, 7_000_000, 14_000_000),
            (cats["subscription"], "اشتراک فیلیمو و سرویس‌ها", 1, 3_200_000, 4_500_000),
        ]
        for cat, merch, cnt, lo, hi in monthly_var_specs:
            for k in range(cnt):
                d_day = max(1, min(max_day, int((k + 1) * (max_day / (cnt + 1)))))
                amt = rng.randint(lo // 100_000, hi // 100_000) * 100_000
                created_txs.append(
                    Transaction.objects.create(
                        account=acc_main if merch != "کافه لمیز" else acc_cash,
                        direction=Direction.OUT,
                        amount=amt,
                        occurred_at=make_jalali_dt(jy, jm, d_day, rng.randint(10, 21), rng.randint(0, 55)),
                        category=cat,
                        merchant=merch,
                        description=f"خرید از {merch}",
                        source=DataSource.SMS if merch != "کافه لمیز" else DataSource.MANUAL,
                        categorized_by=Transaction.CategorizedBy.RULE,
                        confidence=95,
                    )
                )

    # ۹. یک جفت انتقال داخلی بین حساب جاری و پس‌انداز (برای نمایش فیلتر real_flow)
    tx_tr_out = Transaction.objects.create(
        account=acc_main,
        direction=Direction.OUT,
        amount=50_000_000,
        occurred_at=now - datetime.timedelta(days=3, hours=2),
        merchant="انتقال به پس‌انداز ملت",
        description="انتقال وجه داخلی بین حساب‌های خود",
        source=DataSource.API,
        is_internal_transfer=True,
        needs_review=False,
    )
    tx_tr_in = Transaction.objects.create(
        account=acc_savings,
        direction=Direction.IN,
        amount=50_000_000,
        occurred_at=now - datetime.timedelta(days=3, hours=2) + datetime.timedelta(minutes=3),
        merchant="واریز از بلوبانک",
        description="دریافت انتقال داخلی از حساب حقوقی",
        source=DataSource.SMS,
        is_internal_transfer=True,
        transfer_pair=tx_tr_out,
        needs_review=False,
    )
    tx_tr_out.transfer_pair = tx_tr_in
    tx_tr_out.save(update_fields=["transfer_pair"])

    # ۱۰. سه تراکنش مبهم برای صف زندهٔ «برای چه بود؟» (یادگیری آنلاین در حین ارائه)
    ambig_items = [
        ("کارت به کارت به علی کریمی", "انتقال وجه شتابی بدون شرح", 14_500_000, 1),
        ("پایانه فروش کد ۴۹۸۲۱", "خرید کارتخوان نامشخص", 9_200_000, 2),
        ("فروشگاه آنلاین نگین", "خرید اینترنتی درگاه شاپرک", 18_000_000, 4),
    ]
    for merch, desc, amt, days_ago in ambig_items:
        Transaction.objects.create(
            account=acc_main,
            direction=Direction.OUT,
            amount=amt,
            occurred_at=now - datetime.timedelta(days=days_ago, hours=4),
            category=None,
            merchant=merch,
            description=desc,
            source=DataSource.SMS,
            categorized_by=Transaction.CategorizedBy.DEFAULT,
            confidence=30,
            needs_review=True,
        )

    # ۱۱. چند رکورد خام نمونه برای تاریخچهٔ مرکز ورود داده (پردازش‌شده، ادغام‌شده، ناموفق)
    if created_txs:
        RawRecord.objects.create(
            account=acc_main,
            source=DataSource.SMS,
            raw_text="بانک بلو: برداشت مبلغ 11,500,000 ریال بابت اسنپ فود",
            status=RawRecord.Status.PROCESSED,
            transaction=created_txs[-1],
        )
        RawRecord.objects.create(
            account=acc_main,
            source=DataSource.API,
            raw_text="تأییدیه رسمی API بانک - ادغام با پیامک تکراری",
            external_id="demo-api-merge-001",
            status=RawRecord.Status.MERGED,
            transaction=created_txs[-1],
        )
        RawRecord.objects.create(
            account=acc_main,
            source=DataSource.SMS,
            raw_text="پیامک تبلیغاتی بانک بدون مبلغ مشخص برای تست مدیریت خطا",
            status=RawRecord.Status.FAILED,
            error="مبلغ معتبری در متن پیامک پیدا نشد.",
        )

    # ۱۲. چهار «جهان موازی» کامل برای مقایسهٔ شاخه‌دار و آزمون ضربهٔ زندگی
    # مسیر ۱: پایه (ادامه وضع فعلی)
    sc_base = Scenario.objects.create(
        user=user,
        goal=goal_car,
        title="ادامهٔ وضع فعلی",
        is_baseline=True,
        is_selected=True,
        annual_inflation_rate=Decimal("35.00"),
    )

    # مسیر ۲: وام فوری ۲۳٪ (پرریسک و گران)
    sc_instant = Scenario.objects.create(
        user=user,
        goal=goal_car,
        title="مسیر وام فوری ۲۳٪ (پرریسک)",
        is_baseline=False,
        annual_inflation_rate=Decimal("35.00"),
    )
    ScenarioAction.objects.create(
        scenario=sc_instant,
        action_type=ScenarioAction.ActionType.LOAN,
        product=products["loan_instant"],
        title="وام فوری ۳۰۰ میلیونی ۲۳٪",
        amount=3_000_000_000,
        months=24,
        start_after_months=0,
    )

    # مسیر ۳: ترکیبی هوشمند (اصلاح خرج + سپرده‌گذاری ۴ ماهه + وام ۱۴٪)
    sc_smart = Scenario.objects.create(
        user=user,
        goal=goal_car,
        title="مسیر هوشمند: اصلاح خرج + سپرده + وام ۱۴٪",
        is_baseline=False,
        spending_changes={"restaurant": -35, "clothing": -25, "entertainment": -20},
        annual_inflation_rate=Decimal("35.00"),
    )
    ScenarioAction.objects.create(
        scenario=sc_smart,
        action_type=ScenarioAction.ActionType.DEPOSIT,
        product=products["loan_deposit"],
        title="سپرده‌گذاری اولیه ۱۰۰ میلیونی",
        amount=1_000_000_000,
        months=4,
        start_after_months=0,
    )
    ScenarioAction.objects.create(
        scenario=sc_smart,
        action_type=ScenarioAction.ActionType.LOAN,
        product=products["loan_deposit"],
        title="وام کم‌بهره ۲۰۰ میلیونی ۱۴٪",
        amount=2_000_000_000,
        months=36,
        start_after_months=4,
    )

    # مسیر ۴: آزمون ضربهٔ زندگی (۳ ماه بیکاری بدون بیمه — آماده برای دکمهٔ یک‌کلیک افزودن بیمه در ارائه!)
    sc_stress = Scenario.objects.create(
        user=user,
        goal=goal_car,
        title="آزمون ضربه: ۳ ماه بیکاری (بدون بیمه)",
        is_baseline=False,
        annual_inflation_rate=Decimal("35.00"),
    )
    LifeEvent.objects.create(
        scenario=sc_stress,
        kind=LifeEventKind.JOB_LOSS,
        date=add_jalali_months(today, 2),
        one_time_amount=0,
        monthly_amount=-450_000_000,
        duration_months=3,
    )

    for sc in (sc_base, sc_instant, sc_smart, sc_stress):
        run_scenario_simulation(sc, horizon_months=12, runs=500, save=True)

    # ۱۳. پیشنهادهای هوشمند (تولید واقعی با موتور recommender -> شامل بله، با احتیاط و «نه» مستدل)
    generate_recommendations(user, goal=goal_car)

    # ۱۴. خرید پیش از خرید + پارک ۴۸ ساعته + پیروزی آرامش
    pc_parked = evaluate_purchase_check(
        user=user,
        title="گوشی آیفون ۱۶ پرو",
        amount=850_000_000,  # ۸۵ میلیون تومان
        installment_months=0,
        category=cats["clothing"],
        impacted_goal=goal_car,
    )
    pc_parked.status = PurchaseCheck.Status.PARKED
    pc_parked.remind_at = now + datetime.timedelta(hours=46, minutes=30)
    pc_parked.save(update_fields=["status", "remind_at"])

    pc_skipped = evaluate_purchase_check(
        user=user,
        title="ساعت هوشمند لوکس",
        amount=220_000_000,  # ۲۲ میلیون تومان
        installment_months=0,
        category=cats["clothing"],
        impacted_goal=goal_car,
    )
    pc_skipped.status = PurchaseCheck.Status.SKIPPED
    pc_skipped.save(update_fields=["status"])

    evaluate_purchase_check(
        user=user,
        title="کنسول بازی قسطی",
        amount=420_000_000,  # ۴۲ میلیون تومان در ۶ قسط
        installment_months=6,
        category=cats["entertainment"],
        impacted_goal=goal_car,
    )

    # ۱۵. کارنامهٔ شفاف دقت همزاد (۴ ماه گذشته: ۳ ماه درون بازه p10..p90 = ۷۵٪ دقت، ۱ ماه خارج بازه با دلیل)
    audits_spec = [
        (-4, 1_120_000_000, 1_240_000_000, 1_380_000_000, 1_270_000_000, "تطابق کامل با الگوی ماهانه"),
        (-3, 1_210_000_000, 1_350_000_000, 1_510_000_000, 1_440_000_000, "واریز بخشی از پروژه فریلنس"),
        (-2, 1_320_000_000, 1_480_000_000, 1_650_000_000, 1_230_000_000, "هزینه غیرمنتظره تعمیرات خودرو و دندانپزشکی"),
        (-1, 1_450_000_000, 1_610_000_000, 1_790_000_000, 1_685_000_000, "کنترل بهتر خرج رستوران در هفته آخر"),
    ]
    for offset, p10, p50, p90, actual, reason in audits_spec:
        ay, am = shift_ym(today_j.year, today_j.month, offset)
        ForecastAudit.objects.create(
            user=user,
            scenario=sc_base,
            jalali_year=ay,
            jalali_month=am,
            predicted_p10=p10,
            predicted_p50=p50,
            predicted_p90=p90,
            actual_balance=actual,
            drift_reason=reason,
        )

    # ۱۶. تولید خودکار هشدارهای روزانه (برخورد سررسید، بودجه، پول خوابیده، نشت عادت، صف بررسی)
    refresh_user_alerts(user)

    print("=" * 60)
    print(f"دیتای کامل نمایشی با موفقیت برای User #{user.pk} ساخته شد!")
    print(f"شماره موبایل ورود: {user.phone}")
    print(f"تعداد تراکنش‌ها: {Transaction.objects.for_user(user).count()}")
    print(f"تعداد افراد مشابه (PeerProfile): {PeerProfile.objects.count()}")
    print(f"تعداد جهان‌های موازی: {Scenario.objects.filter(user=user).count()}")
    print(f"تعداد پیشنهادها: {Recommendation.objects.filter(user=user).count()}")
    print(f"تعداد هشدارها: {Alert.objects.filter(user=user).count()}")
    print("=" * 60)


if __name__ == "__main__":
    uid = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    seed_for_user(uid)