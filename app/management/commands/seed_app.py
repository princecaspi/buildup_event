import datetime
from decimal import Decimal
import random

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
import jdatetime

from ...models import (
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
    LifeEventKind,
    MerchantRule,
    PeerProfile,
    RecurringItem,
    RiskLevel,
    Scenario,
    Transaction,
    User,
    add_jalali_months,
    aware_start_of_day,
    jalali_month_days,
)

DEMO_SARA_PHONE = "09120000000"


def toman(amount_toman: int) -> int:
    """تبدیل خوانای تومان به ریال برای داده‌های اولیه."""
    return amount_toman * 10


class Command(BaseCommand):
    help = "ساخت ۱۵ دسته‌بندی، ۳۰ پروفایل افراد مشابه، ۱۰ محصول مالی نمونه و اکانت دموی سارا"

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="پاک‌سازی داده‌های دمو (سارا، پروفایل‌های ساختگی و محصولات نمونه) پیش از ساخت مجدد",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        if options["reset"]:
            self.stdout.write(self.style.WARNING("در حال پاک‌سازی داده‌های دمو..."))
            User.objects.filter(phone=DEMO_SARA_PHONE).delete()
            PeerProfile.objects.filter(is_synthetic=True).delete()
            FinancialProduct.objects.filter(is_sample=True).delete()

        categories = self._seed_categories()
        peers_count = self._seed_peers()
        products_count = self._seed_products()
        sara = self._seed_sara(categories)

        self.stdout.write(
            self.style.SUCCESS(
                f"آماده‌سازی «همزاد» کامل شد: {len(categories)} دسته، "
                f"{peers_count} فرد مشابه، {products_count} محصول مالی و اکانت دموی سارا "
                f"(موبایل: {sara.phone} | رمز عبور: hamzad1405)."
            )
        )

    def _seed_categories(self) -> dict[str, Category]:
        items = [
            # درآمدها
            ("حقوق و دستمزد", "salary", Direction.IN, True, "bi-cash-stack"),
            ("درآمد آزاد و پروژه", "freelance", Direction.IN, False, "bi-laptop"),
            # هزینه‌های ضروری
            ("اجاره و مسکن", "rent", Direction.OUT, True, "bi-house-door"),
            ("قسط و تعهد بانکی", "installment", Direction.OUT, True, "bi-bank"),
            ("خوراک و سوپرمارکت", "groceries", Direction.OUT, True, "bi-cart3"),
            ("حمل‌ونقل و سوخت", "transport", Direction.OUT, True, "bi-car-front"),
            ("درمان و دارو", "health", Direction.OUT, True, "bi-heart-pulse"),
            ("قبوض و اینترنت", "utilities", Direction.OUT, True, "bi-lightning-charge"),
            ("بیمه و پوشش مالی", "insurance", Direction.OUT, True, "bi-shield-check"),
            # هزینه‌های غیراضطراری / سبک زندگی
            ("رستوران و کافه", "restaurant", Direction.OUT, False, "bi-cup-hot"),
            ("پوشاک و خرید شخصی", "clothing", Direction.OUT, False, "bi-bag"),
            ("اشتراک و سرویس دیجیتال", "subscription", Direction.OUT, False, "bi-repeat"),
            ("تفریح و سفر", "entertainment", Direction.OUT, False, "bi-controller"),
            ("پس‌انداز و سرمایه‌گذاری", "savings", Direction.OUT, True, "bi-piggy-bank"),
            ("سایر هزینه‌ها", "other", Direction.OUT, False, "bi-three-dots"),
        ]
        result = {}
        for name, slug, direction, is_essential, icon in items:
            cat, _ = Category.objects.update_or_create(
                slug=slug,
                defaults={
                    "name": name,
                    "direction": direction,
                    "is_essential": is_essential,
                    "icon": icon,
                },
            )
            result[slug] = cat
        return result

    def _seed_peers(self) -> int:
        if PeerProfile.objects.filter(is_synthetic=True).exists():
            return PeerProfile.objects.filter(is_synthetic=True).count()

        rng = random.Random(1405)
        archetypes = [
            ("کارمند مجرد کلان‌شهر", 26, 33, 1, FinancialProfile.Marital.SINGLE, FinancialProfile.Housing.RENT, CityTier.METRO, FinancialProfile.Employment.SALARIED, 25_000_000, 42_000_000),
            ("کارمند متأهل مستأجر", 30, 42, 3, FinancialProfile.Marital.MARRIED, FinancialProfile.Housing.RENT, CityTier.METRO, FinancialProfile.Employment.SALARIED, 35_000_000, 60_000_000),
            ("متخصص آزادکار", 25, 38, 2, FinancialProfile.Marital.SINGLE, FinancialProfile.Housing.FAMILY, CityTier.PROVINCE_CAPITAL, FinancialProfile.Employment.FREELANCE, 28_000_000, 65_000_000),
            ("خانواده مالک مرکز استان", 34, 48, 4, FinancialProfile.Marital.MARRIED, FinancialProfile.Housing.OWNER, CityTier.PROVINCE_CAPITAL, FinancialProfile.Employment.SALARIED, 30_000_000, 55_000_000),
            ("صاحب کسب‌وکار خرد", 29, 45, 3, FinancialProfile.Marital.MARRIED, FinancialProfile.Housing.OWNER, CityTier.TOWN, FinancialProfile.Employment.BUSINESS, 40_000_000, 85_000_000),
            ("دانشجوی شاغل", 21, 26, 1, FinancialProfile.Marital.SINGLE, FinancialProfile.Housing.FAMILY, CityTier.METRO, FinancialProfile.Employment.STUDENT, 12_000_000, 22_000_000),
        ]

        peers_to_create = []
        for idx in range(30):
            persona, age_min, age_max, fam, marital, housing, tier, emp, inc_min, inc_max = archetypes[idx % len(archetypes)]
            income_toman = rng.randrange(inc_min, inc_max + 1, 1_000_000)
            income_rial = toman(income_toman)

            rent_ratio = 0.28 if housing == FinancialProfile.Housing.RENT else 0.0
            stats = {
                "rent": {"mean": int(income_rial * rent_ratio), "std": int(income_rial * 0.02)},
                "groceries": {"mean": int(income_rial * (0.14 + 0.03 * (fam - 1))), "std": int(income_rial * 0.03)},
                "restaurant": {"mean": int(income_rial * rng.uniform(0.05, 0.12)), "std": int(income_rial * 0.03)},
                "transport": {"mean": int(income_rial * rng.uniform(0.05, 0.09)), "std": int(income_rial * 0.02)},
                "health": {"mean": int(income_rial * rng.uniform(0.02, 0.05)), "std": int(income_rial * 0.03)},
                "utilities": {"mean": int(income_rial * rng.uniform(0.02, 0.04)), "std": int(income_rial * 0.01)},
                "clothing": {"mean": int(income_rial * rng.uniform(0.03, 0.07)), "std": int(income_rial * 0.03)},
                "entertainment": {"mean": int(income_rial * rng.uniform(0.03, 0.08)), "std": int(income_rial * 0.03)},
                "subscription": {"mean": int(income_rial * 0.015), "std": int(income_rial * 0.005)},
                "other": {"mean": int(income_rial * 0.04), "std": int(income_rial * 0.02)},
            }
            peers_to_create.append(
                PeerProfile(
                    persona=f"{persona} #{idx + 1}",
                    age=rng.randint(age_min, age_max),
                    family_size=fam,
                    marital_status=marital,
                    housing=housing,
                    city_tier=tier,
                    employment=emp,
                    risk_level=rng.choice([RiskLevel.LOW, RiskLevel.MEDIUM, RiskLevel.HIGH]),
                    monthly_income=income_rial,
                    savings_rate_mean=round(rng.uniform(0.08, 0.28), 2),
                    category_stats=stats,
                    is_synthetic=True,
                )
            )

        PeerProfile.objects.bulk_create(peers_to_create)
        return len(peers_to_create)

    def _seed_products(self) -> int:
        products = [
            {
                "kind": FinancialProduct.Kind.LOAN,
                "name": "تسهیلات فوری خرید کالا و خودرو",
                "provider": "بانک نمونه (دمو)",
                "annual_rate": Decimal("23.00"),
                "min_amount": toman(50_000_000),
                "max_amount": toman(400_000_000),
                "min_months": 12,
                "max_months": 36,
                "waiting_months": 0,
                "min_monthly_income": toman(20_000_000),
                "risk_level": RiskLevel.MEDIUM,
                "terms": {"guarantor": "یک ضامن رسمی یا اعتبارسنجی A/B"},
            },
            {
                "kind": FinancialProduct.Kind.LOAN,
                "name": "وام کم‌بهره با سپرده‌گذاری ۴ ماهه",
                "provider": "نئوبانک نمونه (دمو)",
                "annual_rate": Decimal("14.00"),
                "min_amount": toman(50_000_000),
                "max_amount": toman(350_000_000),
                "min_months": 12,
                "max_months": 48,
                "waiting_months": 4,
                "deposit_multiplier": Decimal("2.00"),
                "min_monthly_income": toman(18_000_000),
                "risk_level": RiskLevel.LOW,
                "terms": {"note": "پس از ۴ ماه معدل‌گیری، تا ۲ برابر سپرده وام پرداخت می‌شود."},
            },
            {
                "kind": FinancialProduct.Kind.LOAN,
                "name": "وام قرض‌الحسنه مهربانی (معدل ۶ ماهه)",
                "provider": "بانک قرض‌الحسنه نمونه",
                "annual_rate": Decimal("4.00"),
                "min_amount": toman(30_000_000),
                "max_amount": toman(300_000_000),
                "min_months": 12,
                "max_months": 60,
                "waiting_months": 6,
                "deposit_multiplier": Decimal("1.50"),
                "min_monthly_income": toman(15_000_000),
                "risk_level": RiskLevel.VERY_LOW,
                "terms": {"fee": "کارمزد ۴ درصد سالانه"},
            },
            {
                "kind": FinancialProduct.Kind.DEPOSIT,
                "name": "سپرده کوتاه‌مدت روزشمار",
                "provider": "بانک نمونه (دمو)",
                "annual_rate": Decimal("18.00"),
                "min_amount": toman(5_000_000),
                "max_amount": None,
                "min_months": 1,
                "max_months": 36,
                "risk_level": RiskLevel.VERY_LOW,
                "terms": {"liquidity": "برداشت آنی بدون جریمه"},
            },
            {
                "kind": FinancialProduct.Kind.DEPOSIT,
                "name": "سپرده بلندمدت یک‌ساله",
                "provider": "بانک نمونه (دمو)",
                "annual_rate": Decimal("22.50"),
                "min_amount": toman(20_000_000),
                "max_amount": None,
                "min_months": 12,
                "max_months": 24,
                "risk_level": RiskLevel.VERY_LOW,
                "terms": {"penalty": "نرخ شکست در صورت برداشت زودتر از موعد"},
            },
            {
                "kind": FinancialProduct.Kind.FUND,
                "name": "صندوق درآمد ثابت (صدور و ابطال آنی)",
                "provider": "تأمین سرمایه نمونه",
                "annual_rate": Decimal("30.00"),
                "min_amount": toman(1_000_000),
                "max_amount": None,
                "risk_level": RiskLevel.LOW,
                "is_sponsored": True,
                "disclosure_note": "معرفی با کارمزد همکاری؛ بدون هیچ اثری بر رتبه‌بندی و نظر همزاد.",
                "terms": {"liquidity": "تسویه ۱ روز کاری", "purpose": "مناسب برای صندوق اضطراری و جبران افت تورمی پول خوابیده"},
            },
            {
                "kind": FinancialProduct.Kind.FUND,
                "name": "صندوق طلای بورسی (ضد تورم)",
                "provider": "سبدگردان نمونه",
                "annual_rate": Decimal("38.00"),
                "min_amount": toman(2_000_000),
                "max_amount": None,
                "risk_level": RiskLevel.HIGH,
                "terms": {"volatility": "نوسان میان‌مدت؛ مناسب افق بالای ۱۲ ماه"},
            },
            {
                "kind": FinancialProduct.Kind.FUND,
                "name": "صندوق سهامی رشد بلندمدت",
                "provider": "سبدگردان نمونه",
                "annual_rate": Decimal("42.00"),
                "min_amount": toman(5_000_000),
                "max_amount": None,
                "risk_level": RiskLevel.VERY_HIGH,
                "terms": {"warning": "فقط پس از تکمیل صندوق اضطراری توصیه می‌شود."},
            },
            {
                "kind": FinancialProduct.Kind.INSURANCE,
                "name": "بیمه تکمیلی درمان انفرادی (طرح کامل)",
                "provider": "بیمه نمونه (دمو)",
                "monthly_premium": toman(950_000),
                "risk_level": RiskLevel.VERY_LOW,
                "covered_events": [LifeEventKind.ACCIDENT],
                "terms": {"ceiling": "سقف بستری و جراحی تا ۴۰۰ میلیون تومان"},
            },
            {
                "kind": FinancialProduct.Kind.INSURANCE,
                "name": "بیمه عمر، حادثه و جبران وقفه درآمد",
                "provider": "بیمه نمونه (دمو)",
                "monthly_premium": toman(1_200_000),
                "risk_level": RiskLevel.VERY_LOW,
                "covered_events": [LifeEventKind.ACCIDENT, LifeEventKind.JOB_LOSS],
                "terms": {"coverage": "پوشش حادثه، بیماری خاص و ذخیره بازخرید برای دوران بیکاری"},
            },
        ]

        for p in products:
            FinancialProduct.objects.update_or_create(
                name=p["name"],
                is_sample=True,
                defaults=p,
            )
        return FinancialProduct.objects.filter(is_sample=True).count()

    def _seed_sara(self, cats: dict[str, Category]) -> User:
        sara, created = User.objects.get_or_create(
            phone=DEMO_SARA_PHONE,
            defaults={
                "first_name": "سارا",
                "last_name": "رضایی",
                "email": "sara.demo@hamzad.ir",
                "birth_date": datetime.date(1997, 7, 15),
                "gender": "f",
                "education": "کارشناسی ارشد",
                "field_of_study": "مهندسی صنایع",
                "job": "کارشناس تحلیل محصول",
                "province": "تهران",
                "city": "تهران",
            },
        )
        if created:
            sara.set_password("hamzad1405")
            sara.save(update_fields=["password"])

        FinancialProfile.objects.update_or_create(
            user=sara,
            defaults={
                "marital_status": FinancialProfile.Marital.SINGLE,
                "dependents": 0,
                "housing": FinancialProfile.Housing.RENT,
                "city_tier": CityTier.METRO,
                "employment": FinancialProfile.Employment.SALARIED,
                "monthly_income": toman(35_000_000),
                "risk_level": RiskLevel.MEDIUM,
                "emergency_months_target": 3,
                "onboarding_completed": True,
            },
        )

        for kind in (Consent.Kind.SMS, Consent.Kind.STATEMENT, Consent.Kind.PEER_DATA):
            if not Consent.objects.filter(user=sara, kind=kind, revoked_at__isnull=True).exists():
                Consent.objects.create(user=sara, kind=kind)

        if sara.bank_accounts.exists():
            return sara

        now = timezone.localtime()
        today_j = jdatetime.date.fromgregorian(date=now.date())

        acc_main = BankAccount.objects.create(
            user=sara,
            title="حساب حقوقی بلوبانک",
            bank_name="بلوبانک",
            last4="4821",
            kind=BankAccount.Kind.BANK,
            source=DataSource.SMS,
            status=BankAccount.Status.ACTIVE,
            balance=toman(85_000_000),
            balance_updated_at=now,
            last_synced_at=now,
            include_in_idle_cash=True,
        )
        BankAccount.objects.create(
            user=sara,
            title="حساب پس‌انداز خرید ماشین",
            bank_name="بانک ملی",
            last4="9034",
            kind=BankAccount.Kind.SAVINGS,
            source=DataSource.API,
            status=BankAccount.Status.ACTIVE,
            balance=toman(180_000_000),
            balance_updated_at=now,
            last_synced_at=now,
            include_in_idle_cash=True,
        )

        MerchantRule.objects.create(user=sara, keyword="اسنپ فود", direction=Direction.OUT, category=cats["restaurant"], hit_count=9)
        MerchantRule.objects.create(user=sara, keyword="افق کوروش", direction=Direction.OUT, category=cats["groceries"], hit_count=6)
        MerchantRule.objects.create(user=sara, keyword="کافه", direction=Direction.OUT, category=cats["restaurant"], hit_count=7)
        MerchantRule.objects.create(user=sara, keyword="اسنپ", direction=Direction.OUT, category=cats["transport"], hit_count=12)

        def next_occurrence_for_day(day: int) -> datetime.date:
            d_this = min(day, jalali_month_days(today_j.year, today_j.month))
            cand = jdatetime.date(today_j.year, today_j.month, d_this).togregorian()
            if cand < now.date():
                return add_jalali_months(cand, 1, anchor_day=day)
            return cand

        rec_salary = RecurringItem.objects.create(
            user=sara,
            account=acc_main,
            category=cats["salary"],
            title="حقوق ماهانه شرکت",
            kind=RecurringItem.Kind.SALARY,
            direction=Direction.IN,
            amount=toman(35_000_000),
            interval_months=1,
            due_day=28,
            next_due=next_occurrence_for_day(28),
            confirmed=True,
        )
        rec_rent = RecurringItem.objects.create(
            user=sara,
            account=acc_main,
            category=cats["rent"],
            title="اجاره آپارتمان",
            kind=RecurringItem.Kind.RENT,
            direction=Direction.OUT,
            amount=toman(11_000_000),
            interval_months=1,
            due_day=3,
            next_due=next_occurrence_for_day(3),
            confirmed=True,
        )
        rec_loan = RecurringItem.objects.create(
            user=sara,
            account=acc_main,
            category=cats["installment"],
            title="قسط وام ضروری قبلی",
            kind=RecurringItem.Kind.INSTALLMENT,
            direction=Direction.OUT,
            amount=toman(4_200_000),
            interval_months=1,
            due_day=5,
            next_due=next_occurrence_for_day(5),
            remaining_count=9,
            confirmed=True,
        )
        RecurringItem.objects.create(
            user=sara,
            account=acc_main,
            category=cats["subscription"],
            title="اشتراک اینترنت و سرویس‌ها",
            kind=RecurringItem.Kind.SUBSCRIPTION,
            direction=Direction.OUT,
            amount=toman(650_000),
            interval_months=1,
            due_day=12,
            next_due=next_occurrence_for_day(12),
            detected_automatically=True,
            confirmed=False,
        )

        Budget.objects.create(user=sara, category=cats["restaurant"], monthly_limit=toman(4_000_000), alert_threshold_pct=80)
        Budget.objects.create(user=sara, category=cats["groceries"], monthly_limit=toman(6_000_000), alert_threshold_pct=80)
        Budget.objects.create(user=sara, category=cats["clothing"], monthly_limit=toman(3_000_000), alert_threshold_pct=85)

        goal_car = Goal.objects.create(
            user=sara,
            title="خرید خودرو (پژو ۲۰۷ کارکرده)",
            kind=Goal.Kind.PURCHASE,
            target_amount=toman(650_000_000),
            saved_amount=toman(220_000_000),
            target_date=add_jalali_months(now.date(), 11),
            priority=1,
        )
        Goal.objects.create(
            user=sara,
            title="صندوق اضطراری ۳ ماهه",
            kind=Goal.Kind.EMERGENCY,
            target_amount=toman(75_000_000),
            saved_amount=toman(45_000_000),
            target_date=add_jalali_months(now.date(), 4),
            priority=2,
        )

        def make_dt(jy: int, jm: int, jd: int, hour: int = 12, minute: int = 15) -> datetime.datetime:
            safe_day = min(jd, jalali_month_days(jy, jm))
            g_date = jdatetime.date(jy, jm, safe_day).togregorian()
            return aware_start_of_day(g_date) + datetime.timedelta(hours=hour, minutes=minute)

        tx_rows = []
        for offset in (-2, -1, 0):
            base_g = add_jalali_months(jdatetime.date(today_j.year, today_j.month, 1).togregorian(), offset)
            jm_obj = jdatetime.date.fromgregorian(date=base_g)
            jy, jm = jm_obj.year, jm_obj.month
            max_day = today_j.day if offset == 0 else jalali_month_days(jy, jm)

            monthly_template = [
                (1, Direction.IN, toman(35_000_000), "salary", "شرکت فناوری پارس", "واریز حقوق ماهانه", rec_salary),
                (3, Direction.OUT, toman(11_000_000), "rent", "مالک آپارتمان", "واریز اجاره ماهانه", rec_rent),
                (5, Direction.OUT, toman(4_200_000), "installment", "بانک ملت", "قسط تسهیلات", rec_loan),
                (6, Direction.OUT, toman(2_100_000), "groceries", "افق کوروش", "خرید سوپرمارکت هفتگی", None),
                (8, Direction.OUT, toman(1_350_000), "restaurant", "اسنپ فود", "سفارش شام رستوران", None),
                (10, Direction.OUT, toman(950_000), "transport", "اسنپ", "رفت‌وآمد شهری", None),
                (12, Direction.OUT, toman(1_150_000), "restaurant", "کافه لمون", "کافه با دوستان", None),
                (14, Direction.OUT, toman(1_900_000), "groceries", "هایپراستار", "خرید مواد غذایی", None),
                (16, Direction.OUT, toman(1_650_000), "restaurant", "رستوران گیلانی", "ناهار آخر هفته", None),
                (18, Direction.OUT, toman(780_000), "utilities", "همراه اول و فیبر", "قبض موبایل و اینترنت", None),
                (20, Direction.OUT, toman(1_400_000), "restaurant", "اسنپ فود", "سفارش آخر شب", None),
                (22, Direction.OUT, toman(1_850_000), "clothing", "فروشگاه پوشاک", "خرید لباس روزمره", None),
                (24, Direction.OUT, toman(890_000), "health", "داروخانه شبانه‌روزی", "خرید دارو و مکمل", None),
                (26, Direction.OUT, toman(1_250_000), "restaurant", "کافه بیکری", "صبحانه و قهوه", None),
                (27, Direction.OUT, toman(1_100_000), "entertainment", "سینما و کتاب", "خرید کتاب و بلیط", None),
            ]
            for day, direction, amount, cat_slug, merchant, desc, rec in monthly_template:
                if day > max_day:
                    continue
                tx_rows.append(
                    Transaction(
                        account=acc_main,
                        direction=direction,
                        amount=amount,
                        occurred_at=make_dt(jy, jm, day, 11 + (day % 9), 20),
                        category=cats[cat_slug],
                        merchant=merchant,
                        description=desc,
                        source=DataSource.SMS,
                        categorized_by=Transaction.CategorizedBy.RULE,
                        confidence=95,
                        needs_review=False,
                        recurring_item=rec,
                    )
                )

        tx_rows.extend(
            [
                Transaction(
                    account=acc_main,
                    direction=Direction.OUT,
                    amount=toman(1_450_000),
                    occurred_at=now - datetime.timedelta(hours=6),
                    category=None,
                    merchant="کارت‌به‌کارت به شهاب",
                    description="انتقال وجه شتابی - بدون شرح",
                    source=DataSource.SMS,
                    categorized_by=Transaction.CategorizedBy.DEFAULT,
                    confidence=35,
                    needs_review=True,
                ),
                Transaction(
                    account=acc_main,
                    direction=Direction.OUT,
                    amount=toman(2_300_000),
                    occurred_at=now - datetime.timedelta(days=1, hours=3),
                    category=cats["other"],
                    merchant="فروشگاه اینترنتی زرین‌پال",
                    description="خرید درگاه پرداخت شاپرک",
                    source=DataSource.SMS,
                    categorized_by=Transaction.CategorizedBy.AI,
                    confidence=55,
                    needs_review=True,
                ),
            ]
        )
        Transaction.objects.bulk_create(tx_rows)

        baseline = Scenario.objects.create(
            user=sara,
            goal=goal_car,
            title="ادامهٔ وضع فعلی",
            is_baseline=True,
            is_selected=True,
            annual_inflation_rate=Decimal("35.00"),
        )

        audit_samples = [
            (-3, toman(225_000_000), toman(240_000_000), toman(255_000_000), toman(243_000_000), ""),
            (-2, toman(238_000_000), toman(252_000_000), toman(268_000_000), toman(249_500_000), ""),
            (-1, toman(250_000_000), toman(266_000_000), toman(282_000_000), toman(246_000_000), "هزینهٔ پیش‌بینی‌نشدهٔ دندانپزشکی و هدیه تولد"),
        ]
        for offset, p10, p50, p90, actual, reason in audit_samples:
            g_start = add_jalali_months(jdatetime.date(today_j.year, today_j.month, 1).togregorian(), offset)
            j_start = jdatetime.date.fromgregorian(date=g_start)
            ForecastAudit.objects.update_or_create(
                user=sara,
                jalali_year=j_start.year,
                jalali_month=j_start.month,
                defaults={
                    "scenario": baseline,
                    "predicted_p10": p10,
                    "predicted_p50": p50,
                    "predicted_p90": p90,
                    "actual_balance": actual,
                    "drift_reason": reason,
                },
            )

        Alert.objects.create(
            user=sara,
            kind=Alert.Kind.LEAK,
            severity=Alert.Severity.WARNING,
            title="نشت مالی در خرج رستوران و کافه",
            body="میانگین ماهانهٔ رستوران و کافه حدود ۶.۸ میلیون تومان بوده که از سقف ۴ میلیونی بودجه بالاتر است؛ اصلاح این عادت رسیدن به هدف خودرو را ۳ ماه جلو می‌اندازد.",
            action_label="شبیه‌سازی در جهان‌های موازی",
        )
        Alert.objects.create(
            user=sara,
            kind=Alert.Kind.REVIEW,
            severity=Alert.Severity.INFO,
            title="۲ تراکنش منتظر پاسخ «برای چه بود؟» هستند",
            body="با تعیین دستهٔ این دو تراکنش، دقت پیش‌بینی و یادگیری همزاد بیشتر می‌شود.",
            action_label="بررسی سریع",
        )

        return sara