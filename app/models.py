import datetime
from datetime import timedelta
from decimal import Decimal
import hashlib
import re

import jdatetime

from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.utils import timezone


# ==================== توابع کمکی ====================

PERSIAN_CHAR_MAP = str.maketrans({
    "ي": "ی",
    "ك": "ک",
    "ة": "ه",
    "ۀ": "ه",
    "ؤ": "و",
    "إ": "ا",
    "أ": "ا",
    "۰": "0", "۱": "1", "۲": "2", "۳": "3", "۴": "4",
    "۵": "5", "۶": "6", "۷": "7", "۸": "8", "۹": "9",
    "٠": "0", "١": "1", "٢": "2", "٣": "3", "٤": "4",
    "٥": "5", "٦": "6", "٧": "7", "٨": "8", "٩": "9",
})


def normalize_persian(text: str) -> str:
    """یکسان‌سازی حروف فارسی/عربی، اعداد و فاصله‌ها برای تطبیق دقیق‌تر متن‌ها."""
    if not text:
        return ""
    cleaned = text.translate(PERSIAN_CHAR_MAP).strip().lower()
    return re.sub(r"\s+", " ", cleaned)


def digits10(label: str):
    return RegexValidator(r"^\d{10}$", f"{label} باید ۱۰ رقم باشد.")


phone_validator = RegexValidator(
    r"^09\d{9}$",
    "شماره موبایل باید ۱۱ رقم باشد و با 09 شروع شود.",
)


def default_otp_expiry():
    return timezone.now() + timedelta(minutes=2)


def jalali_month_days(jy: int, jm: int) -> int:
    """تعداد روزهای یک ماه جلالی با لحاظ کبیسه."""
    if jm <= 6:
        return 31
    if jm <= 11:
        return 30
    return 30 if jdatetime.date(jy, 1, 1).isleap() else 29


def jalali_month_range(jy: int, jm: int):
    """شروع (شامل) و پایان (غیرشامل) ماه جلالی به صورت date میلادی."""
    start = jdatetime.date(jy, jm, 1).togregorian()
    ny, nm = (jy + 1, 1) if jm == 12 else (jy, jm + 1)
    end = jdatetime.date(ny, nm, 1).togregorian()
    return start, end


def jalali_year_range(jy: int):
    return (
        jdatetime.date(jy, 1, 1).togregorian(),
        jdatetime.date(jy + 1, 1, 1).togregorian(),
    )


def add_jalali_months(g_date: datetime.date, months: int, anchor_day: int | None = None) -> datetime.date:
    """اضافه‌کردن N ماه جلالی بدون لغزش روز در ماه‌های ۳۰ و ۲۹ روزه (مثل قسط آخر برج)."""
    jd = jdatetime.date.fromgregorian(date=g_date)
    total = (jd.year * 12 + (jd.month - 1)) + months
    ny, zero_m = divmod(total, 12)
    nm = zero_m + 1
    day = min(anchor_day or jd.day, jalali_month_days(ny, nm))
    return jdatetime.date(ny, nm, day).togregorian()


def to_jalali_str(value, fmt: str = "%Y/%m/%d") -> str:
    if not value:
        return ""
    if isinstance(value, datetime.datetime):
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return jdatetime.datetime.fromgregorian(datetime=value).strftime(fmt)
    return jdatetime.date.fromgregorian(date=value).strftime(fmt)


def aware_start_of_day(d: datetime.date) -> datetime.datetime:
    dt = datetime.datetime.combine(d, datetime.time.min)
    return timezone.make_aware(dt) if settings.USE_TZ else dt


# ==================== کاربر و ورود ====================


class UserManager(BaseUserManager):
    def create_user(self, phone, password=None, **extra):
        if not phone:
            raise ValueError("شماره موبایل الزامی است.")
        phone = normalize_persian(phone)
        user = self.model(phone=phone, **extra)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_superuser(self, phone, password=None, **extra):
        extra.update(is_staff=True, is_superuser=True)
        return self.create_user(phone, password, **extra)


class User(AbstractBaseUser, PermissionsMixin):
    GENDERS = [("m", "مرد"), ("f", "زن")]

    phone = models.CharField("شماره موبایل", max_length=11, unique=True, validators=[phone_validator])
    first_name = models.CharField("نام", max_length=50)
    last_name = models.CharField("نام خانوادگی", max_length=50)
    email = models.EmailField("ایمیل", blank=True)
    national_code = models.CharField("کد ملی", max_length=10, blank=True, validators=[digits10("کد ملی")])
    birth_date = models.DateField("تاریخ تولد", null=True, blank=True)
    gender = models.CharField("جنسیت", max_length=1, choices=GENDERS, blank=True)
    education = models.CharField("تحصیلات", max_length=100, blank=True)
    field_of_study = models.CharField("رشته تحصیلی", max_length=100, blank=True)
    job = models.CharField("شغل", max_length=100, blank=True)
    province = models.CharField("استان", max_length=50, blank=True)
    city = models.CharField("شهر", max_length=50, blank=True)
    postal_code = models.CharField("کد پستی", max_length=10, blank=True, validators=[digits10("کد پستی")])
    address = models.TextField("آدرس", blank=True)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    date_joined = models.DateTimeField(default=timezone.now)

    objects = UserManager()
    USERNAME_FIELD = "phone"
    REQUIRED_FIELDS = ["first_name", "last_name"]

    def __str__(self):
        return self.phone


class OTP(models.Model):
    class Purpose(models.TextChoices):
        LOGIN = "login", "ورود"
        VERIFY = "verify", "تأیید هویت"
        SENSITIVE = "sensitive", "عملیات حساس"

    phone = models.CharField(max_length=11, db_index=True, validators=[phone_validator])
    purpose = models.CharField(max_length=12, choices=Purpose.choices, default=Purpose.LOGIN)
    code_hash = models.CharField(max_length=128)
    attempts = models.PositiveSmallIntegerField(default=0)
    expires_at = models.DateTimeField(default=default_otp_expiry)
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["phone", "purpose", "-created_at"])]

    @property
    def is_valid(self):
        return self.used_at is None and self.attempts < 5 and timezone.now() < self.expires_at


# ==================== انتخاب‌های مشترک ====================


class DataSource(models.TextChoices):
    API = "api", "API بانک"
    SMS = "sms", "پیامک"
    FILE = "file", "صورت‌حساب"
    MANUAL = "manual", "دستی"


# عدد کمتر یعنی منبع معتبرتر؛ در تلفیق تراکنش‌های تکراری استفاده می‌شود
SOURCE_PRIORITY = {
    DataSource.API: 1,
    DataSource.SMS: 2,
    DataSource.FILE: 3,
    DataSource.MANUAL: 4,
}


class Direction(models.TextChoices):
    IN = "in", "واریز"
    OUT = "out", "برداشت"


class WeatherState(models.TextChoices):
    SUNNY = "sunny", "آفتابی"
    CLOUDY = "cloudy", "ابری"
    STORMY = "stormy", "طوفانی"


class LifeEventKind(models.TextChoices):
    MARRIAGE = "marriage", "ازدواج"
    CHILD = "child", "فرزند"
    JOB_CHANGE = "job_change", "تغییر شغل"
    JOB_LOSS = "job_loss", "بیکاری"
    ACCIDENT = "accident", "حادثه یا بیماری"
    PURCHASE = "purchase", "خرید بزرگ"


class RiskLevel(models.IntegerChoices):
    VERY_LOW = 1, "بسیار محتاط"
    LOW = 2, "محتاط"
    MEDIUM = 3, "متعادل"
    HIGH = 4, "ریسک‌پذیر"
    VERY_HIGH = 5, "بسیار ریسک‌پذیر"


class CityTier(models.TextChoices):
    METRO = "metro", "کلان‌شهر"
    PROVINCE_CAPITAL = "capital", "مرکز استان"
    TOWN = "town", "شهرستان"


# ==================== پروفایل مالی و رضایت ====================


class FinancialProfile(models.Model):
    """اطلاعات مالی کاربر. مشخصات هویتی و شغل در مدل User است."""

    class Marital(models.TextChoices):
        SINGLE = "single", "مجرد"
        MARRIED = "married", "متأهل"

    class Housing(models.TextChoices):
        OWNER = "owner", "مالک"
        RENT = "rent", "مستأجر"
        FAMILY = "family", "همراه خانواده"

    class Employment(models.TextChoices):
        SALARIED = "salaried", "حقوق‌بگیر"
        FREELANCE = "freelance", "آزاد"
        BUSINESS = "business", "صاحب کسب‌وکار"
        STUDENT = "student", "دانشجو"
        UNEMPLOYED = "unemployed", "بیکار"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="financial_profile"
    )
    marital_status = models.CharField("وضعیت تأهل", max_length=10, choices=Marital.choices, blank=True)
    dependents = models.PositiveSmallIntegerField("افراد تحت تکفل", default=0)
    housing = models.CharField("مسکن", max_length=10, choices=Housing.choices, blank=True)
    city_tier = models.CharField("سطح شهر", max_length=10, choices=CityTier.choices, blank=True)
    employment = models.CharField("نوع اشتغال", max_length=12, choices=Employment.choices, blank=True)
    monthly_income = models.PositiveBigIntegerField("درآمد ماهانه (ریال)", default=0)
    risk_level = models.PositiveSmallIntegerField(
        "ریسک‌پذیری", choices=RiskLevel.choices, default=RiskLevel.MEDIUM
    )
    emergency_months_target = models.PositiveSmallIntegerField(
        "هدف صندوق اضطراری (ماه)", default=3, validators=[MinValueValidator(1), MaxValueValidator(24)]
    )
    onboarding_completed = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"پروفایل {self.user}"


class Consent(models.Model):
    class Kind(models.TextChoices):
        BANK_API = "bank_api", "اتصال بانک"
        SMS = "sms", "خواندن پیامک"
        STATEMENT = "file", "بارگذاری صورت‌حساب"
        PEER_DATA = "peer", "استفاده ناشناس در مقایسه"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="consents")
    kind = models.CharField("نوع اجازه", max_length=10, choices=Kind.choices)
    granted_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "kind"],
                condition=models.Q(revoked_at__isnull=True),
                name="one_active_consent_per_kind",
            )
        ]

    @property
    def is_active(self):
        return self.revoked_at is None

    def revoke(self):
        if self.revoked_at is None:
            self.revoked_at = timezone.now()
            self.save(update_fields=["revoked_at"])

    def __str__(self):
        return f"{self.user} - {self.get_kind_display()}"


# ==================== حساب‌ها و دسته‌ها ====================


class BankAccount(models.Model):
    class Kind(models.TextChoices):
        BANK = "bank", "حساب بانکی"
        SAVINGS = "savings", "حساب پس‌انداز / سپرده"
        CASH = "cash", "پول نقد"

    class Status(models.TextChoices):
        ACTIVE = "active", "فعال"
        DISCONNECTED = "disconnected", "قطع"
        ERROR = "error", "خطا"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="bank_accounts")
    title = models.CharField("عنوان", max_length=60)
    bank_name = models.CharField("نام بانک", max_length=50, blank=True)
    last4 = models.CharField("چهار رقم آخر", max_length=4, blank=True)
    kind = models.CharField("نوع", max_length=8, choices=Kind.choices, default=Kind.BANK)
    source = models.CharField("منبع داده", max_length=6, choices=DataSource.choices, default=DataSource.MANUAL)
    status = models.CharField("وضعیت", max_length=12, choices=Status.choices, default=Status.ACTIVE)
    balance = models.BigIntegerField("موجودی (ریال)", default=0)
    balance_updated_at = models.DateTimeField(null=True, blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    include_in_idle_cash = models.BooleanField("محاسبه در پول خوابیده", default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def clean(self):
        if self.kind == self.Kind.CASH and self.source != DataSource.MANUAL:
            raise ValidationError({"source": "پول نقد فقط به صورت دستی ثبت می‌شود."})

    def __str__(self):
        return f"{self.title} ({self.user})"


class Category(models.Model):
    name = models.CharField("نام", max_length=50)
    slug = models.SlugField(unique=True)
    parent = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="children"
    )
    direction = models.CharField("نوع", max_length=3, choices=Direction.choices, default=Direction.OUT)
    is_essential = models.BooleanField("ضروری", default=False)
    icon = models.CharField("آیکون", max_length=40, blank=True)

    class Meta:
        verbose_name_plural = "categories"

    def __str__(self):
        return self.name


class MerchantRule(models.Model):
    """قاعده‌ای که از پاسخ کاربر یاد گرفته می‌شود."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="merchant_rules"
    )
    keyword = models.CharField("نشانه", max_length=100)
    direction = models.CharField("جهت تراکنش", max_length=3, choices=Direction.choices, blank=True)
    category = models.ForeignKey(Category, on_delete=models.CASCADE)
    hit_count = models.PositiveIntegerField("تعداد تطبیق", default=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "keyword", "direction"],
                name="unique_rule_per_user_direction",
            )
        ]

    def save(self, *args, **kwargs):
        self.keyword = normalize_persian(self.keyword)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.keyword} → {self.category}"


# ==================== برنامه‌ریزی ====================


class RecurringItem(models.Model):
    class Kind(models.TextChoices):
        SALARY = "salary", "حقوق"
        RENT = "rent", "اجاره"
        INSTALLMENT = "installment", "قسط"
        CHECK = "check", "چک صیادی"
        POOL = "pool", "قرعه‌کشی خانگی"
        INSURANCE = "insurance", "بیمه"
        SUBSCRIPTION = "subscription", "اشتراک"
        OTHER = "other", "سایر"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="recurring_items"
    )
    account = models.ForeignKey(
        BankAccount, on_delete=models.SET_NULL, null=True, blank=True, related_name="recurring_items"
    )
    category = models.ForeignKey(Category, on_delete=models.SET_NULL, null=True, blank=True)
    title = models.CharField("عنوان", max_length=80)
    kind = models.CharField("نوع", max_length=12, choices=Kind.choices, default=Kind.OTHER)
    direction = models.CharField(max_length=3, choices=Direction.choices, default=Direction.OUT)
    amount = models.PositiveBigIntegerField("مبلغ (ریال)", validators=[MinValueValidator(1)])
    interval_months = models.PositiveSmallIntegerField(
        "هر چند ماه", default=1, validators=[MinValueValidator(1)]
    )
    due_day = models.PositiveSmallIntegerField(
        "روز سررسید در ماه جلالی",
        null=True,
        blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(31)],
    )
    next_due = models.DateField("سررسید بعدی")
    end_date = models.DateField("پایان", null=True, blank=True)
    remaining_count = models.PositiveSmallIntegerField("تعداد باقی‌مانده", null=True, blank=True)
    detected_automatically = models.BooleanField(default=False)
    confirmed = models.BooleanField("تأیید کاربر", default=True)
    is_active = models.BooleanField("فعال", default=True)

    class Meta:
        indexes = [models.Index(fields=["user", "is_active", "next_due"])]

    def save(self, *args, **kwargs):
        if self.due_day is None and self.next_due:
            self.due_day = jdatetime.date.fromgregorian(date=self.next_due).day
        super().save(*args, **kwargs)

    def advance_next_due(self):
        """انتقال سررسید به دورهٔ جلالی بعدی و کم‌کردن تعداد اقساط باقی‌مانده."""
        self.next_due = add_jalali_months(self.next_due, self.interval_months, self.due_day)
        if self.remaining_count is not None:
            self.remaining_count = max(0, self.remaining_count - 1)
            if self.remaining_count == 0:
                self.is_active = False
        if self.end_date and self.next_due > self.end_date:
            self.is_active = False

    def __str__(self):
        return f"{self.title} ({to_jalali_str(self.next_due)})"


class Budget(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="budgets")
    category = models.ForeignKey(Category, on_delete=models.CASCADE)
    monthly_limit = models.PositiveBigIntegerField("سقف ماهانه (ریال)", validators=[MinValueValidator(1)])
    alert_threshold_pct = models.PositiveSmallIntegerField(
        "آستانه هشدار (٪)", default=80, validators=[MinValueValidator(10), MaxValueValidator(100)]
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "category"], name="unique_budget")]

    def __str__(self):
        return f"{self.category}: {self.monthly_limit:,}"


class Goal(models.Model):
    class Kind(models.TextChoices):
        EMERGENCY = "emergency", "صندوق اضطراری"
        PURCHASE = "purchase", "خرید"
        INVESTMENT = "investment", "سرمایه‌گذاری"
        DEBT = "debt", "تسویه بدهی"
        OTHER = "other", "سایر"

    class Status(models.TextChoices):
        ACTIVE = "active", "فعال"
        DONE = "done", "رسیده"
        CANCELLED = "cancelled", "لغو"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="goals")
    title = models.CharField("عنوان", max_length=80)
    kind = models.CharField("نوع هدف", max_length=12, choices=Kind.choices, default=Kind.PURCHASE)
    target_amount = models.PositiveBigIntegerField("مبلغ هدف (ریال)", validators=[MinValueValidator(1)])
    saved_amount = models.PositiveBigIntegerField("پس‌انداز فعلی (ریال)", default=0)
    target_date = models.DateField("تاریخ دلخواه", null=True, blank=True)
    priority = models.PositiveSmallIntegerField("اولویت", default=1)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["priority"]

    @property
    def progress_pct(self):
        if not self.target_amount:
            return 0
        return min(100, round((self.saved_amount / self.target_amount) * 100, 1))

    def __str__(self):
        return self.title


# ==================== تراکنش و داده خام ====================


class TransactionQuerySet(models.QuerySet):
    def for_user(self, user):
        return self.filter(account__user=user)

    def real_flow(self):
        """بدون انتقال بین حساب‌های خود کاربر"""
        return self.filter(is_internal_transfer=False)

    def pending_review(self):
        return self.filter(needs_review=True)

    def in_jalali_month(self, year: int, month: int):
        start, end = jalali_month_range(year, month)
        return self.filter(
            occurred_at__gte=aware_start_of_day(start),
            occurred_at__lt=aware_start_of_day(end),
        )

    def in_jalali_year(self, year: int):
        start, end = jalali_year_range(year)
        return self.filter(
            occurred_at__gte=aware_start_of_day(start),
            occurred_at__lt=aware_start_of_day(end),
        )

    def current_jalali_month(self):
        today_j = jdatetime.date.fromgregorian(date=timezone.localdate())
        return self.in_jalali_month(today_j.year, today_j.month)


class Transaction(models.Model):
    class CategorizedBy(models.TextChoices):
        USER = "user", "کاربر"
        RULE = "rule", "قاعده یادگرفته‌شده"
        AI = "ai", "هوش مصنوعی"
        DEFAULT = "default", "پیش‌فرض"

    account = models.ForeignKey(BankAccount, on_delete=models.CASCADE, related_name="transactions")
    direction = models.CharField("نوع", max_length=3, choices=Direction.choices)
    amount = models.PositiveBigIntegerField("مبلغ (ریال)", validators=[MinValueValidator(1)])
    occurred_at = models.DateTimeField("زمان", default=timezone.now)
    category = models.ForeignKey(
        Category, on_delete=models.SET_NULL, null=True, blank=True, related_name="transactions"
    )
    merchant = models.CharField("پذیرنده / طرف حساب", max_length=100, blank=True, db_index=True)
    description = models.CharField("شرح", max_length=255, blank=True)
    note = models.CharField("یادداشت کاربر", max_length=255, blank=True)
    source = models.CharField("منبع", max_length=6, choices=DataSource.choices, default=DataSource.MANUAL)
    categorized_by = models.CharField(
        "روش دسته‌بندی", max_length=10, choices=CategorizedBy.choices, default=CategorizedBy.DEFAULT
    )
    confidence = models.PositiveSmallIntegerField(
        "اطمینان دسته‌بندی (۰ تا ۱۰۰)", default=100, validators=[MaxValueValidator(100)]
    )
    needs_review = models.BooleanField("نیاز به تأیید", default=False)
    is_internal_transfer = models.BooleanField("انتقال داخلی", default=False)
    transfer_pair = models.OneToOneField(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="paired_transfer"
    )
    balance_after = models.BigIntegerField(null=True, blank=True)
    recurring_item = models.ForeignKey(
        RecurringItem, on_delete=models.SET_NULL, null=True, blank=True, related_name="transactions"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    objects = TransactionQuerySet.as_manager()

    class Meta:
        ordering = ["-occurred_at"]
        indexes = [
            models.Index(fields=["account", "occurred_at"]),
            models.Index(fields=["account", "needs_review"]),
            models.Index(fields=["account", "amount", "direction", "occurred_at"]),
        ]

    def clean(self):
        if self.transfer_pair_id and self.transfer_pair_id == self.pk:
            raise ValidationError({"transfer_pair": "تراکنش نمی‌تواند جفت خودش باشد."})
        if self.transfer_pair and self.transfer_pair.direction == self.direction:
            raise ValidationError({"transfer_pair": "تراکنش جفت باید جهت مخالف داشته باشد."})

    def __str__(self):
        return f"{self.get_direction_display()} {self.amount:,}"


class RawRecord(models.Model):
    """داده خام هر منبع. چند رکورد خام می‌توانند به یک تراکنش وصل شوند (تلفیق)."""

    class Status(models.TextChoices):
        PENDING = "pending", "در انتظار"
        PROCESSED = "processed", "ثبت شده"
        MERGED = "merged", "ادغام شده"
        FAILED = "failed", "ناموفق"
        IGNORED = "ignored", "نادیده"

    account = models.ForeignKey(BankAccount, on_delete=models.CASCADE, related_name="raw_records")
    source = models.CharField(max_length=6, choices=DataSource.choices)
    raw_text = models.TextField("متن خام", blank=True)
    data = models.JSONField("داده خام", default=dict, blank=True)
    external_id = models.CharField("شناسه بانک", max_length=100, blank=True)
    # استفاده از NULL به جای رشته خالی باعث می‌شود قید یکتایی در MySQL و PostgreSQL هر دو درست کار کند
    fingerprint = models.CharField(max_length=64, null=True, blank=True, editable=False)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    error = models.CharField(max_length=255, blank=True)
    transaction = models.ForeignKey(
        Transaction, on_delete=models.SET_NULL, null=True, blank=True, related_name="raw_records"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["account", "source", "fingerprint"],
                name="unique_raw_record",
            )
        ]

    def build_fingerprint(self):
        """اثر انگشت برای جلوگیری از ثبت دوباره یک پیامک یا تراکنش بانک."""
        if self.source == DataSource.MANUAL:
            return None
        key = self.external_id.strip() or normalize_persian(self.raw_text)
        return hashlib.sha256(key.encode()).hexdigest() if key else None

    def save(self, *args, **kwargs):
        self.fingerprint = self.build_fingerprint()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.get_source_display()} - {self.get_status_display()}"


# ==================== محصولات مالی ====================


class FinancialProduct(models.Model):
    class Kind(models.TextChoices):
        LOAN = "loan", "وام"
        DEPOSIT = "deposit", "سپرده"
        CARD = "card", "کارت"
        INSURANCE = "insurance", "بیمه"
        FUND = "fund", "صندوق سرمایه‌گذاری"

    kind = models.CharField("نوع", max_length=10, choices=Kind.choices)
    name = models.CharField("نام", max_length=100)
    provider = models.CharField("ارائه‌دهنده", max_length=100, blank=True)
    annual_rate = models.DecimalField("نرخ سالانه (٪)", max_digits=5, decimal_places=2, null=True, blank=True)
    min_amount = models.PositiveBigIntegerField(default=0)
    max_amount = models.PositiveBigIntegerField(null=True, blank=True)
    min_months = models.PositiveSmallIntegerField("حداقل مدت (ماه)", null=True, blank=True)
    max_months = models.PositiveSmallIntegerField("حداکثر مدت (ماه)", null=True, blank=True)
    waiting_months = models.PositiveSmallIntegerField("ماه‌های سپرده‌گذاری پیش از وام", default=0)
    deposit_multiplier = models.DecimalField(
        "ضریب تسهیلات به سپرده", max_digits=4, decimal_places=2, null=True, blank=True
    )
    min_monthly_income = models.PositiveBigIntegerField("حداقل درآمد ماهانه", default=0)
    monthly_premium = models.PositiveBigIntegerField("حق بیمه ماهانه", default=0)
    risk_level = models.PositiveSmallIntegerField(
        "سطح ریسک محصول", choices=RiskLevel.choices, default=RiskLevel.LOW
    )
    # مثال برای بیمه: ["accident", "job_loss"] برای اتصال به آزمون ضربه زندگی
    covered_events = models.JSONField("رویدادهای تحت پوشش", default=list, blank=True)
    terms = models.JSONField("شرایط دیگر", default=dict, blank=True)
    is_sponsored = models.BooleanField("همکاری تبلیغاتی / کارمزدی", default=False)
    disclosure_note = models.CharField("توضیح شفافیت درآمدی", max_length=200, blank=True)
    is_sample = models.BooleanField("داده نمونه", default=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


# ==================== پیش‌بینی و جهان‌های موازی ====================


class PeerProfile(models.Model):
    """فرد مشابه (در دمو ساختگی و بدون ارتباط با کاربر واقعی)"""

    persona = models.CharField("تیپ", max_length=50, blank=True)
    age = models.PositiveSmallIntegerField()
    family_size = models.PositiveSmallIntegerField(default=1)
    marital_status = models.CharField(
        max_length=10, choices=FinancialProfile.Marital.choices, blank=True
    )
    housing = models.CharField(max_length=10, choices=FinancialProfile.Housing.choices, blank=True)
    city_tier = models.CharField(max_length=10, choices=CityTier.choices, blank=True)
    employment = models.CharField(
        max_length=12, choices=FinancialProfile.Employment.choices, blank=True
    )
    risk_level = models.PositiveSmallIntegerField(choices=RiskLevel.choices, default=RiskLevel.MEDIUM)
    monthly_income = models.PositiveBigIntegerField()
    savings_rate_mean = models.FloatField("میانگین نرخ پس‌انداز", default=0.1)
    category_stats = models.JSONField("دسته: mean و std", default=dict)
    is_synthetic = models.BooleanField(default=True)

    class Meta:
        indexes = [models.Index(fields=["monthly_income", "housing", "city_tier"])]

    def __str__(self):
        return f"{self.persona or 'peer'} #{self.pk}"


class Scenario(models.Model):
    """یک جهان موازی (می‌تواند وضع فعلی یا ترکیبی از چند اقدام مالی باشد)"""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="scenarios")
    goal = models.ForeignKey(
        Goal, on_delete=models.CASCADE, null=True, blank=True, related_name="scenarios"
    )
    title = models.CharField("نام مسیر", max_length=80)
    is_baseline = models.BooleanField("مسیر ادامه وضع فعلی", default=False)
    spending_changes = models.JSONField("تغییر خرج (دسته: درصد)", default=dict, blank=True)
    annual_inflation_rate = models.DecimalField(
        "نرخ تورم سالانه مفروض (٪)", max_digits=5, decimal_places=2, default=Decimal("35.00")
    )
    is_selected = models.BooleanField("انتخاب کاربر", default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.title


class ScenarioAction(models.Model):
    """اقدام‌های یک جهان موازی (مثلاً سپرده ۴ ماهه + وام + بیمه عمر در یک مسیر ترکیبی)"""

    class ActionType(models.TextChoices):
        LOAN = "loan", "دریافت وام"
        DEPOSIT = "deposit", "سپرده‌گذاری"
        INSURANCE = "insurance", "خرید بیمه"
        INVEST = "invest", "سرمایه‌گذاری"
        LUMP_SUM = "lump_sum", "پرداخت یا دریافت یک‌باره"

    scenario = models.ForeignKey(Scenario, on_delete=models.CASCADE, related_name="actions")
    action_type = models.CharField("نوع اقدام", max_length=12, choices=ActionType.choices)
    product = models.ForeignKey(FinancialProduct, on_delete=models.SET_NULL, null=True, blank=True)
    title = models.CharField("عنوان اقدام", max_length=80, blank=True)
    amount = models.PositiveBigIntegerField("مبلغ (ریال)", default=0)
    months = models.PositiveSmallIntegerField("مدت (ماه)", default=0)
    start_after_months = models.PositiveSmallIntegerField("شروع بعد از چند ماه", default=0)

    def __str__(self):
        return self.title or f"{self.get_action_type_display()} ({self.scenario})"


class LifeEvent(models.Model):
    """آزمون ضربهٔ زندگی روی یک مسیر"""

    scenario = models.ForeignKey(Scenario, on_delete=models.CASCADE, related_name="events")
    kind = models.CharField("نوع", max_length=12, choices=LifeEventKind.choices)
    date = models.DateField("تاریخ")
    one_time_amount = models.BigIntegerField("اثر یک‌باره (هزینه منفی)", default=0)
    monthly_amount = models.BigIntegerField("اثر ماهانه (هزینه منفی)", default=0)
    duration_months = models.PositiveSmallIntegerField(
        "مدت اثر ماهانه؛ خالی یعنی دائمی", null=True, blank=True
    )

    def __str__(self):
        return f"{self.get_kind_display()} - {to_jalali_str(self.date)}"


class SimulationResult(models.Model):
    scenario = models.ForeignKey(Scenario, on_delete=models.CASCADE, related_name="results")
    horizon_months = models.PositiveSmallIntegerField(default=12)
    runs = models.PositiveIntegerField(default=1000)
    # مثال هر آیتم: {"month": "1405/08", "p10": ..., "p50": ..., "p90": ..., "real_p50": ...}
    monthly = models.JSONField("ماه به ماه جلالی: month, p10, p50, p90, real_p50", default=list)
    weather_30d = models.CharField(
        "هواشناسی ۳۰ روز آینده", max_length=10, choices=WeatherState.choices, default=WeatherState.SUNNY
    )
    min_projected_balance = models.BigIntegerField("کف موجودی پیش‌بینی‌شده (ریال)", default=0)
    first_shortfall_date = models.DateField("اولین تاریخ احتمالی کسری", null=True, blank=True)
    real_end_balance = models.BigIntegerField("موجودی واقعی پایان دوره با لحاظ تورم (ریال)", default=0)
    shortfall_probability = models.FloatField(
        "احتمال کسری", default=0, validators=[MinValueValidator(0), MaxValueValidator(1)]
    )
    goal_reached_month = models.PositiveSmallIntegerField(null=True, blank=True)
    total_cost = models.BigIntegerField("هزینه کل مسیر", default=0)
    calm_score = models.PositiveSmallIntegerField(
        "امتیاز آرامش", default=0, validators=[MaxValueValidator(100)]
    )
    calm_breakdown = models.JSONField("اجزای امتیاز آرامش", default=dict, blank=True)
    months_of_data = models.PositiveSmallIntegerField(default=0)
    peer_sample_size = models.PositiveSmallIntegerField("تعداد افراد مشابه استفاده‌شده", default=0)
    assumptions = models.JSONField("مفروضات اجرا", default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        get_latest_by = "created_at"

    @property
    def own_data_weight(self):
        return self.months_of_data / (self.months_of_data + 3)

    def __str__(self):
        return f"{self.scenario} ({self.horizon_months} ماه)"


class Recommendation(models.Model):
    """پیشنهادی که می‌تواند با دلیل «نه» هم بگوید."""

    class Verdict(models.TextChoices):
        RECOMMENDED = "recommended", "پیشنهاد می‌شود"
        CAUTION = "caution", "با احتیاط"
        NOT_RECOMMENDED = "not_recommended", "پیشنهاد نمی‌شود"

    class Status(models.TextChoices):
        NEW = "new", "جدید"
        ACCEPTED = "accepted", "پذیرفته"
        DISMISSED = "dismissed", "رد"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="recommendations"
    )
    product = models.ForeignKey(
        FinancialProduct, on_delete=models.CASCADE, related_name="recommendations"
    )
    goal = models.ForeignKey(Goal, on_delete=models.CASCADE, null=True, blank=True)
    scenario = models.ForeignKey(Scenario, on_delete=models.SET_NULL, null=True, blank=True)
    score = models.FloatField("امتیاز", default=0)
    is_eligible = models.BooleanField("واجد شرایط ارائه‌دهنده", default=True)
    verdict = models.CharField("نظر همزاد", max_length=16, choices=Verdict.choices, default=Verdict.RECOMMENDED)
    reasons = models.JSONField("دلایل پیشنهاد یا رد", default=list, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.NEW)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-score"]

    def __str__(self):
        return f"{self.product} ({self.get_verdict_display()}) برای {self.user}"


# ==================== تجربه روزانه، خرید پیش از خرید و سنجش دقت ====================


class PurchaseCheck(models.Model):
    """قابلیت «خرید پیش از خرید» و «پارک ۴۸ ساعته»."""

    class Status(models.TextChoices):
        CHECKED = "checked", "بررسی شده"
        PARKED = "parked", "پارک ۴۸ ساعته"
        BOUGHT = "bought", "خریداری شد"
        SKIPPED = "skipped", "منصرف شد (پیروزی آرامش)"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="purchase_checks"
    )
    title = models.CharField("شرح خرید", max_length=120)
    amount = models.PositiveBigIntegerField("مبلغ (ریال)", validators=[MinValueValidator(1)])
    installment_months = models.PositiveSmallIntegerField("تعداد قسط (۰ یعنی نقدی)", default=0)
    category = models.ForeignKey(Category, on_delete=models.SET_NULL, null=True, blank=True)
    impacted_goal = models.ForeignKey(Goal, on_delete=models.SET_NULL, null=True, blank=True)
    goal_delay_days = models.IntegerField("تأخیر هدف (روز)", default=0)
    calm_score_before = models.PositiveSmallIntegerField(default=0, validators=[MaxValueValidator(100)])
    calm_score_after = models.PositiveSmallIntegerField(default=0, validators=[MaxValueValidator(100)])
    verdict = models.CharField(
        max_length=16, choices=Recommendation.Verdict.choices, default=Recommendation.Verdict.CAUTION
    )
    explanation = models.TextField("توضیح اثر خرید", blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.CHECKED)
    remind_at = models.DateTimeField("زمان یادآوری پارک ۴۸ ساعته", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.title} ({self.amount:,})"


class Alert(models.Model):
    """هشدارهای هوشمند، برخورد نقدینگی، نشت عادت و اقدام مهم روزانه."""

    class Kind(models.TextChoices):
        WEATHER = "weather", "هواشناسی مالی"
        COLLISION = "collision", "برخورد سررسید نقدینگی"
        BUDGET = "budget", "نزدیک به سقف بودجه"
        IDLE_CASH = "idle_cash", "پول خوابیده و تورم"
        LEAK = "leak", "نشت مالی و عادت"
        COOLING_OFF = "cooling_off", "پایان پارک ۴۸ ساعته"
        REVIEW = "review", "تراکنش نیازمند تأیید"

    class Severity(models.TextChoices):
        INFO = "info", "اطلاع"
        WARNING = "warning", "هشدار"
        DANGER = "danger", "بحرانی"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="alerts")
    kind = models.CharField("نوع", max_length=14, choices=Kind.choices)
    severity = models.CharField("شدت", max_length=10, choices=Severity.choices, default=Severity.INFO)
    title = models.CharField("عنوان", max_length=100)
    body = models.TextField("متن")
    action_label = models.CharField("متن دکمه اقدام", max_length=50, blank=True)
    payload = models.JSONField("اطلاعات تکمیلی", default=dict, blank=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "is_read", "-created_at"])]

    def __str__(self):
        return f"[{self.get_severity_display()}] {self.title}"


class ForecastAudit(models.Model):
    """سنجش دقت همزاد: مقایسه ماهانه پیش‌بینی در برابر واقعیت (بر اساس ماه جلالی)."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="forecast_audits"
    )
    scenario = models.ForeignKey(Scenario, on_delete=models.SET_NULL, null=True, blank=True)
    jalali_year = models.PositiveSmallIntegerField(
        "سال جلالی", validators=[MinValueValidator(1390), MaxValueValidator(1500)]
    )
    jalali_month = models.PositiveSmallIntegerField(
        "ماه جلالی", validators=[MinValueValidator(1), MaxValueValidator(12)]
    )
    month_start = models.DateField("اول ماه ارزیابی (میلادی)", editable=False)
    predicted_p10 = models.BigIntegerField("پیش‌بینی بدبینانه (ریال)")
    predicted_p50 = models.BigIntegerField("پیش‌بینی میانه (ریال)")
    predicted_p90 = models.BigIntegerField("پیش‌بینی خوش‌بینانه (ریال)")
    actual_balance = models.BigIntegerField("موجودی واقعی پایان ماه (ریال)")
    in_confidence_band = models.BooleanField("درون بازه پیش‌بینی", default=False)
    drift_reason = models.CharField("علت اصلی اختلاف", max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-jalali_year", "-jalali_month"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "jalali_year", "jalali_month"],
                name="unique_audit_per_jalali_month",
            )
        ]

    def save(self, *args, **kwargs):
        self.month_start = jdatetime.date(self.jalali_year, self.jalali_month, 1).togregorian()
        self.in_confidence_band = self.predicted_p10 <= self.actual_balance <= self.predicted_p90
        super().save(*args, **kwargs)

    def __str__(self):
        return f"ارزیابی {self.user} - {self.jalali_year}/{self.jalali_month:02d}"