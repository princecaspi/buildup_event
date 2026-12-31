import csv
import datetime
import io
import random
import re

from django.db import transaction as db_transaction
from django.db.models import F, Q
from django.utils import timezone
import jdatetime

from ..models import (
    BankAccount,
    Category,
    DataSource,
    Direction,
    MerchantRule,
    RawRecord,
    RecurringItem,
    SOURCE_PRIORITY,
    Transaction,
    normalize_persian,
)

# کلیدواژه‌های پیش‌فرض هوشمند برای دسته‌بندی اولیه (نگاشت به slug دسته‌ها)
BUILTIN_KEYWORDS = [
    # درآمدها
    (Direction.IN, "salary", ["حقوق", "دستمزد", "مزایا", "عیدی", "پاداش", "فیش حقوق"]),
    (Direction.IN, "freelance", ["پروژه", "طراحی", "مشاوره", "فریلنس", "تسویه فاکتور", "حق الزحمه"]),
    # هزینه‌ها (کلیدواژه‌های دقیق‌تر بالاتر)
    (Direction.OUT, "restaurant", ["اسنپ فود", "تپسی فود", "رستوران", "کافه", "فست فود", "پیتزا", "برگر", "قهوه", "بیکری", "شیرینی", "کباب", "بستنی"]),
    (Direction.OUT, "groceries", ["افق کوروش", "هایپراستار", "رفاه", "شهروند", "جانبو", "دیلی مارکت", "سوپرمارکت", "هایپر", "میوه", "نانوایی", "پروتئین", "بقالی"]),
    (Direction.OUT, "transport", ["اسنپ", "تپسی", "ماکسیم", "پمپ بنزین", "جایگاه سوخت", "مترو", "بی آر تی", "تاکسی", "آژانس", "پارکینگ", "عوارض", "تعمیرگاه"]),
    (Direction.OUT, "rent", ["اجاره", "شارژ ساختمان", "رهن", "ودیعه"]),
    (Direction.OUT, "installment", ["قسط", "تسهیلات", "وام", "اقساط", "چک صیادی"]),
    (Direction.OUT, "health", ["داروخانه", "درمانگاه", "بیمارستان", "دکتر", "پزشک", "دندانپزشک", "آزمایشگاه", "کلینیک", "عینک", "دارو"]),
    (Direction.OUT, "utilities", ["قبض", "برق", "آب و فاضلاب", "گاز", "همراه اول", "ایرانسل", "رایتل", "شاتل", "مخابرات", "فیبر", "اینترنت", "شارژ سیم کارت"]),
    (Direction.OUT, "insurance", ["بیمه", "تأمین اجتماعی", "تامین اجتماعی", "ثالث", "بدنه", "تکمیلی"]),
    (Direction.OUT, "clothing", ["پوشاک", "لباس", "کفش", "کیف", "بوتیک", "شلوار", "مانتو", "دیجی استایل"]),
    (Direction.OUT, "subscription", ["اشتراک", "فیلیمو", "نماوا", "اسپاتیفای", "تلگرام پرمیوم", "سرویس", "اپلیکیشن"]),
    (Direction.OUT, "entertainment", ["سینما", "کنسرت", "تئاتر", "کتاب", "هتل", "بلیت", "بلیط", "هواپیما", "قطار", "سفر", "باشگاه", "استخر"]),
    (Direction.OUT, "savings", ["صندوق", "بورس", "کارگزاری", "طلا", "سکه", "سپرده"]),
]

IN_WORDS = ("واریز", "افزایش", "دریافت", "سود سپرده", "برگشت وجه", "بستانکار")
OUT_WORDS = ("برداشت", "انتقال", "خرید", "کسر", "پرداخت", "قسط", "کارمزد", "بدهکار", "کارت به کارت", "کارت‌به‌کارت")

JALALI_DATE_RE = re.compile(r"(1[34]\d{2})[/-](\d{1,2})[/-](\d{1,2})(?:\s+(\d{1,2}):(\d{2}))?")
BALANCE_RE = re.compile(r"(?:مانده|موجودی)\s*(?:فعلی|حساب)?\s*[:：\-]?\s*([+-]?[\d,٬،_]+)\s*(ریال|تومان)?")
LABELED_AMOUNT_RE = re.compile(
    r"(?:مبلغ|برداشت|واریز|انتقال\s*وجه|انتقال|خرید|کسر|پرداخت)\s*(?:وجه|مبلغ)?\s*[:：\-]?\s*([+-]?[\d,٬،_]+)\s*(ریال|تومان)?"
)
CURRENCY_AMOUNT_RE = re.compile(r"([+-]?[\d,٬،_]{4,})\s*(ریال|تومان)")
MERCHANT_RE = re.compile(r"(?:بابت|پذیرنده|فروشگاه|شرح|توضیحات)\s*[:：\-]?\s*([^\n]+)")


def _parse_int_amount(num_str: str, unit: str | None) -> int:
    cleaned = re.sub(r"[,٬،_\s]", "", num_str).replace("+", "")
    val = abs(int(cleaned))
    if unit == "تومان":
        val *= 10
    return val


def _parse_jalali_datetime_from_str(text: str) -> datetime.datetime | None:
    m = JALALI_DATE_RE.search(text)
    if not m:
        return None
    jy, jm, jd = int(m.group(1)), int(m.group(2)), int(m.group(3))
    hour = int(m.group(4)) if m.group(4) else 12
    minute = int(m.group(5)) if m.group(5) else 0
    try:
        g_dt = jdatetime.datetime(jy, jm, jd, min(hour, 23), min(minute, 59)).togregorian()
        return timezone.make_aware(g_dt) if timezone.is_naive(g_dt) else g_dt
    except ValueError:
        return None


def parse_bank_sms(raw_text: str) -> dict:
    """
    پارس پیامک‌های بانکی ایران و تبدیل به دیکشنری استاندارد با مبلغ ریالی.
    در صورت ناتوانی در استخراج جهت یا مبلغ، ValueError با پیام روشن فارسی برمی‌گرداند.
    """
    if not raw_text or not raw_text.strip():
        raise ValueError("متن پیامک خالی است.")

    # حفظ خطوط برای استخراج شرح، اما نرمال‌سازی حروف و ارقام
    lines = [normalize_persian(line) for line in raw_text.splitlines() if line.strip()]
    text_lines = "\n".join(lines)
    flat_text = " ".join(lines)

    # ۱. تشخیص جهت واریز یا برداشت
    has_in = any(w in flat_text for w in IN_WORDS)
    has_out = any(w in flat_text for w in OUT_WORDS)

    if has_in and not has_out:
        direction = Direction.IN
    elif has_out and not has_in:
        direction = Direction.OUT
    elif has_in and has_out:
        # هر کلمه‌ای که زودتر در متن آمده اولویت دارد
        first_in = min((flat_text.find(w) for w in IN_WORDS if w in flat_text), default=9999)
        first_out = min((flat_text.find(w) for w in OUT_WORDS if w in flat_text), default=9999)
        direction = Direction.IN if first_in < first_out else Direction.OUT
    else:
        if re.search(r"(?:^|\s)\+[\d,]+", flat_text):
            direction = Direction.IN
        elif re.search(r"(?:^|\s)-[\d,]+", flat_text):
            direction = Direction.OUT
        else:
            raise ValueError("نوع تراکنش (واریز یا برداشت) در متن پیامک تشخیص داده نشد.")

    # ۲. استخراج تاریخ و ساعت جلالی (اختیاری)
    occurred_at = _parse_jalali_datetime_from_str(text_lines) or timezone.now()
    work_text = JALALI_DATE_RE.sub(" ", text_lines)

    # ۳. استخراج مانده حساب (اختیاری) و حذف آن از متن کاری تا با مبلغ تراکنش اشتباه نشود
    balance_after = None
    bal_match = BALANCE_RE.search(work_text)
    if bal_match:
        bal_unit = bal_match.group(2)
        if not bal_unit and "تومان" in flat_text and "ریال" not in flat_text:
            bal_unit = "تومان"
        try:
            balance_after = _parse_int_amount(bal_match.group(1), bal_unit)
            if bal_match.group(1).strip().startswith("-"):
                balance_after = -balance_after
        except ValueError:
            balance_after = None
        work_text = work_text[: bal_match.start()] + " " + work_text[bal_match.end() :]

    # ۴. حذف شماره حساب/کارت‌های چهاررقمی یا ۱۶ رقمی خط‌تیره‌دار تا با مبلغ قاطی نشوند
    work_no_cards = re.sub(r"\b\d{4}[-*]\d{4}(?:[-*]\d{4}){0,2}\b", " ", work_text)
    work_no_cards = re.sub(r"(?:حساب|کارت|شماره)\s*[:：\-]?\s*[\d*.-]+", " ", work_no_cards)

    # ۵. استخراج مبلغ اصلی تراکنش
    amount = None
    m_labeled = LABELED_AMOUNT_RE.search(work_no_cards)
    if m_labeled:
        unit = m_labeled.group(2)
        if not unit and "تومان" in flat_text and "ریال" not in flat_text:
            unit = "تومان"
        amount = _parse_int_amount(m_labeled.group(1), unit)

    if not amount:
        m_curr = CURRENCY_AMOUNT_RE.search(work_no_cards)
        if m_curr:
            amount = _parse_int_amount(m_curr.group(1), m_curr.group(2))

    if not amount:
        # آخرین تلاش: عدد کامادار حداقل ۴ رقمی
        m_comma = re.search(r"\b(\d{1,3}(?:[,٬،]\d{3})+)\b", work_no_cards)
        if m_comma:
            unit = "تومان" if ("تومان" in flat_text and "ریال" not in flat_text) else "ریال"
            amount = _parse_int_amount(m_comma.group(1), unit)

    if not amount or amount <= 0:
        raise ValueError("مبلغ معتبری در متن پیامک پیدا نشد.")

    # ۶. استخراج پذیرنده و شرح
    merchant = ""
    m_merch = MERCHANT_RE.search(text_lines)
    if m_merch:
        merchant = m_merch.group(1).strip()[:100]
    else:
        # انتخاب خطی که نه عدد محض است و نه صرفاً نام بانک/مانده
        for line in lines:
            if BALANCE_RE.search(line) or JALALI_DATE_RE.fullmatch(line):
                continue
            if any(k in line for k in ("خرید از", "انتقال", "پرداخت", "فروشگاه", "کافه", "رستوران", "اسنپ", "قسط", "اجاره", "حقوق")):
                merchant = line[:100]
                break

    description = " | ".join(lines)[:255]
    return {
        "direction": direction,
        "amount": amount,
        "occurred_at": occurred_at,
        "balance_after": balance_after,
        "merchant": merchant,
        "description": description,
    }


def categorize_transaction(
    user, direction: str, merchant: str = "", description: str = ""
) -> tuple[Category | None, str, int]:
    """
    دسته‌بندی خودکار تراکنش:
    اولویت ۱: قوانین یادگرفته‌شده کاربر (MerchantRule) -> اطمینان ۹۵
    اولویت ۲: کلیدواژه‌های هوشمند فارسی -> اطمینان ۸۰
    در غیر این صورت -> (None, DEFAULT, 30)
    """
    haystack = normalize_persian(f"{merchant} {description}")
    if not haystack:
        return None, Transaction.CategorizedBy.DEFAULT, 30

    # اولویت ۱: MerchantRule کاربر
    rules_qs = MerchantRule.objects.filter(user=user).select_related("category")
    if direction in (Direction.IN, Direction.OUT):
        rules_qs = rules_qs.filter(Q(direction=direction) | Q(direction=""))

    matched_rules = []
    for rule in rules_qs:
        if rule.keyword and rule.keyword in haystack:
            priority = (1 if rule.direction == direction else 0, len(rule.keyword), rule.hit_count)
            matched_rules.append((priority, rule))

    if matched_rules:
        matched_rules.sort(key=lambda item: item[0], reverse=True)
        best_rule = matched_rules[0][1]
        MerchantRule.objects.filter(pk=best_rule.pk).update(hit_count=F("hit_count") + 1)
        return best_rule.category, Transaction.CategorizedBy.RULE, 95

    # اولویت ۲: دیکشنری کلیدواژه‌های پیش‌فرض فارسی
    for kw_dir, slug, keywords in BUILTIN_KEYWORDS:
        if kw_dir != direction:
            continue
        for kw in keywords:
            if normalize_persian(kw) in haystack:
                cat = Category.objects.filter(slug=slug).first()
                if cat:
                    return cat, Transaction.CategorizedBy.AI, 80

    return None, Transaction.CategorizedBy.DEFAULT, 30


def find_duplicate_transaction(
    account: BankAccount, amount: int, direction: str, occurred_at: datetime.datetime
) -> Transaction | None:
    """جست‌وجوی تراکنش هم‌حساب، هم‌مبلغ و هم‌جهت در پنجرهٔ ۱۵ دقیقه برای ادغام بین منابع."""
    window = datetime.timedelta(minutes=15)
    return (
        Transaction.objects.filter(
            account=account,
            amount=amount,
            direction=direction,
            occurred_at__gte=occurred_at - window,
            occurred_at__lte=occurred_at + window,
        )
        .order_by("occurred_at")
        .first()
    )


def detect_internal_transfer(tx: Transaction) -> bool:
    """تشخیص انتقال بین دو حساب متعلق به یک کاربر در بازهٔ ۳۰ دقیقه و جفت‌سازی آن‌ها."""
    if tx.is_internal_transfer or tx.transfer_pair_id:
        return True

    opposite = Direction.IN if tx.direction == Direction.OUT else Direction.OUT
    window = datetime.timedelta(minutes=30)
    candidate = (
        Transaction.objects.filter(
            account__user=tx.account.user,
            direction=opposite,
            amount=tx.amount,
            transfer_pair__isnull=True,
            occurred_at__gte=tx.occurred_at - window,
            occurred_at__lte=tx.occurred_at + window,
        )
        .exclude(account=tx.account)
        .exclude(pk=tx.pk)
        .order_by("occurred_at")
        .first()
    )
    if not candidate:
        return False

    tx.is_internal_transfer = True
    tx.transfer_pair = candidate
    tx.needs_review = False
    tx.save(update_fields=["is_internal_transfer", "transfer_pair", "needs_review"])

    candidate.is_internal_transfer = True
    candidate.transfer_pair = tx
    candidate.needs_review = False
    candidate.save(update_fields=["is_internal_transfer", "transfer_pair", "needs_review"])
    return True


def match_recurring_item(
    user, direction: str, amount: int, occurred_at: datetime.datetime
) -> RecurringItem | None:
    """اتصال خودکار تراکنش به قسط/اجاره/حقوق منطبق (±۵٪ مبلغ و ±۷ روز سررسید)."""
    tx_date = timezone.localtime(occurred_at).date() if timezone.is_aware(occurred_at) else occurred_at.date()
    min_amt = int(amount * 0.95)
    max_amt = int(amount * 1.05)
    return (
        RecurringItem.objects.filter(
            user=user,
            is_active=True,
            confirmed=True,
            direction=direction,
            amount__gte=min_amt,
            amount__lte=max_amt,
            next_due__gte=tx_date - datetime.timedelta(days=7),
            next_due__lte=tx_date + datetime.timedelta(days=7),
        )
        .order_by("next_due")
        .first()
    )


def apply_balance_delta(account: BankAccount, direction: str, amount: int, sign: int = 1):
    """اعمال یا برگرداندن اثر یک تراکنش روی موجودی حساب (sign=1 ثبت، sign=-1 حذف/برگشت)."""
    delta = amount if direction == Direction.IN else -amount
    account.balance += delta * sign
    account.balance_updated_at = timezone.now()
    account.save(update_fields=["balance", "balance_updated_at"])


def _process_raw_into_transaction(raw: RawRecord, parsed: dict) -> tuple[RawRecord, str]:
    account = raw.account
    direction = parsed["direction"]
    amount = int(parsed["amount"])
    occurred_at = parsed.get("occurred_at") or timezone.now()
    if timezone.is_naive(occurred_at):
        occurred_at = timezone.make_aware(occurred_at)
    balance_after = parsed.get("balance_after")
    merchant = (parsed.get("merchant") or "")[:100]
    description = (parsed.get("description") or "")[:255]

    # بررسی تکراری بودن بین منابع مختلف (مثلاً پیامک + API بانک)
    existing = find_duplicate_transaction(account, amount, direction, occurred_at)
    if existing:
        if SOURCE_PRIORITY.get(raw.source, 99) < SOURCE_PRIORITY.get(existing.source, 99):
            existing.source = raw.source
            if description:
                existing.description = description
            if merchant and not existing.merchant:
                existing.merchant = merchant
            if balance_after is not None:
                existing.balance_after = balance_after
            existing.save(update_fields=["source", "description", "merchant", "balance_after"])

        raw.status = RawRecord.Status.MERGED
        raw.transaction = existing
        raw.error = ""
        raw.save(update_fields=["status", "transaction", "error"])
        return raw, "merged"

    # دسته‌بندی هوشمند
    category, cat_by, confidence = categorize_transaction(account.user, direction, merchant, description)
    needs_review = (confidence < 75) or (category is None)
    recurring = match_recurring_item(account.user, direction, amount, occurred_at)

    tx = Transaction.objects.create(
        account=account,
        direction=direction,
        amount=amount,
        occurred_at=occurred_at,
        category=category,
        merchant=merchant,
        description=description,
        source=raw.source,
        categorized_by=cat_by,
        confidence=confidence,
        needs_review=needs_review,
        balance_after=balance_after,
        recurring_item=recurring,
    )

    # تشخیص انتقال داخلی بین حساب‌های خود کاربر
    detect_internal_transfer(tx)

    # به‌روزرسانی موجودی حساب
    if balance_after is not None:
        latest_tx = account.transactions.order_by("-occurred_at").first()
        if not latest_tx or tx.occurred_at >= latest_tx.occurred_at:
            account.balance = balance_after
            account.balance_updated_at = timezone.now()
            account.save(update_fields=["balance", "balance_updated_at"])
    else:
        apply_balance_delta(account, direction, amount, sign=1)

    raw.status = RawRecord.Status.PROCESSED
    raw.transaction = tx
    raw.error = ""
    raw.save(update_fields=["status", "transaction", "error"])
    return raw, "processed"


@db_transaction.atomic
def ingest_raw_record(
    account: BankAccount,
    source: str,
    raw_text: str = "",
    data: dict | None = None,
    external_id: str = "",
) -> tuple[RawRecord, str]:
    """
    نقطه ورود یکپارچه همه منابع داده (SMS / API / FILE).
    خروجی: (RawRecord, outcome) که outcome یکی از processed | merged | duplicate | failed است.
    """
    payload = dict(data or {})
    candidate = RawRecord(
        account=account,
        source=source,
        raw_text=raw_text or "",
        data=payload,
        external_id=external_id or "",
    )
    fp = candidate.build_fingerprint()

    if fp:
        existing_raw = RawRecord.objects.filter(account=account, source=source, fingerprint=fp).first()
        if existing_raw:
            return existing_raw, "duplicate"

    candidate.save()

    try:
        if source == DataSource.SMS and not payload.get("amount"):
            parsed = parse_bank_sms(raw_text)
            candidate.data = {
                "direction": parsed["direction"],
                "amount": parsed["amount"],
                "occurred_at": parsed["occurred_at"].isoformat(),
                "balance_after": parsed["balance_after"],
                "merchant": parsed["merchant"],
                "description": parsed["description"],
            }
            candidate.save(update_fields=["data"])
        else:
            parsed = dict(payload)
            if isinstance(parsed.get("occurred_at"), str):
                parsed["occurred_at"] = datetime.datetime.fromisoformat(parsed["occurred_at"])
            if not parsed.get("amount") or parsed.get("direction") not in (Direction.IN, Direction.OUT):
                raise ValueError("دادهٔ ساخت‌یافته ناقص است (مبلغ یا جهت مشخص نیست).")
    except Exception as exc:
        candidate.status = RawRecord.Status.FAILED
        candidate.error = str(exc)[:255]
        candidate.save(update_fields=["status", "error"])
        return candidate, "failed"

    return _process_raw_into_transaction(candidate, parsed)


@db_transaction.atomic
def retry_raw_record(raw: RawRecord) -> tuple[RawRecord, str]:
    """تلاش مجدد برای پردازش یک رکورد خام ناموفق یا در انتظار."""
    if raw.transaction_id:
        return raw, "processed"
    try:
        if raw.source == DataSource.SMS:
            parsed = parse_bank_sms(raw.raw_text)
        else:
            parsed = dict(raw.data or {})
            if isinstance(parsed.get("occurred_at"), str):
                parsed["occurred_at"] = datetime.datetime.fromisoformat(parsed["occurred_at"])
            if not parsed.get("amount") or parsed.get("direction") not in (Direction.IN, Direction.OUT):
                raise ValueError("دادهٔ رکورد خام برای ثبت تراکنش کافی نیست.")
    except Exception as exc:
        raw.status = RawRecord.Status.FAILED
        raw.error = str(exc)[:255]
        raw.save(update_fields=["status", "error"])
        return raw, "failed"

    return _process_raw_into_transaction(raw, parsed)


def simulate_bank_api_sync(account: BankAccount) -> dict:
    """
    شبیه‌ساز دریافت گردش حساب از API بانک برای دمو:
    ۳ تا ۵ تراکنش واقعی ایرانی می‌سازد (شامل یک مورد ادغام‌پذیر با پیامک اخیر و یک مورد نیازمند بررسی).
    """
    now = timezone.now()
    stats = {"processed": 0, "merged": 0, "duplicate": 0, "failed": 0}
    samples = []

    # اگر تراکنش پیامکی اخیر دارد، یک نمونه هم‌زمان برای نمایش قدرت تلفیق (Merge) بساز
    recent_sms_tx = account.transactions.filter(source=DataSource.SMS).order_by("-occurred_at").first()
    if recent_sms_tx:
        samples.append(
            {
                "external_id": f"api-merge-{recent_sms_tx.pk}-{int(now.timestamp())}",
                "direction": recent_sms_tx.direction,
                "amount": recent_sms_tx.amount,
                "occurred_at": recent_sms_tx.occurred_at + datetime.timedelta(minutes=2),
                "merchant": recent_sms_tx.merchant or "تأییدیه API بانک",
                "description": f"تأیید رسمی API بانک - {recent_sms_tx.description}"[:250],
                "balance_after": None,
            }
        )

    pool = [
        (Direction.OUT, 9_800_000, "اسنپ فود", "خرید اینترنتی درگاه شاپرک - اسنپ فود"),
        (Direction.OUT, 16_500_000, "افق کوروش", "خرید کارتخوان فروشگاه افق کوروش"),
        (Direction.OUT, 4_600_000, "اسنپ", "پرداخت هزینه سفر شهری اسنپ"),
        (Direction.OUT, 12_400_000, "داروخانه رازی", "خرید کارتخوان داروخانه رازی"),
        (Direction.IN, 25_000_000, "واریز پروژه مشاوره", "حواله پایا - تسویه فاکتور"),
        (Direction.OUT, 7_200_000, "کافه ویکولو", "خرید پایانه فروش کافه"),
    ]
    chosen = random.sample(pool, k=3)
    for idx, (direction, amount, merchant, desc) in enumerate(chosen, start=1):
        samples.append(
            {
                "external_id": f"api-{account.pk}-{int(now.timestamp())}-{idx}",
                "direction": direction,
                "amount": amount,
                "occurred_at": now - datetime.timedelta(hours=idx * 5),
                "merchant": merchant,
                "description": desc,
                "balance_after": None,
            }
        )

    # یک تراکنش مبهم بدون کلیدواژه برای تست صف «برای چه بود؟»
    samples.append(
        {
            "external_id": f"api-ambig-{account.pk}-{int(now.timestamp())}",
            "direction": Direction.OUT,
            "amount": random.choice([8_500_000, 13_200_000, 19_000_000]),
            "occurred_at": now - datetime.timedelta(hours=2),
            "merchant": "انتقال شتابی شخصی",
            "description": "کارت به کارت خروجی بدون شرح",
            "balance_after": None,
        }
    )

    for item in samples:
        ext_id = item.pop("external_id")
        data_for_json = dict(item)
        data_for_json["occurred_at"] = item["occurred_at"].isoformat()
        _, outcome = ingest_raw_record(
            account=account,
            source=DataSource.API,
            raw_text=item["description"],
            data=data_for_json,
            external_id=ext_id,
        )
        stats[outcome] = stats.get(outcome, 0) + 1

    account.last_synced_at = timezone.now()
    account.save(update_fields=["last_synced_at"])
    return stats


def import_statement_csv(account: BankAccount, uploaded_file) -> dict:
    """
    خواندن فایل CSV صورت‌حساب بانکی با تاریخ جلالی و عبور سطرها از موتور یکپارچه ورود داده.
    ستون‌های پشتیبانی‌شده: تاریخ/date، شرح/description، پذیرنده/merchant، واریز/credit، برداشت/debit، مبلغ/amount، مانده/balance
    """
    raw_bytes = uploaded_file.read()
    text = None
    for enc in ("utf-8-sig", "utf-8", "cp1256"):
        try:
            text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("رمزگذاری فایل CSV پشتیبانی نمی‌شود؛ لطفاً فایل را با فرمت UTF-8 ذخیره کنید.")

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("فایل CSV خالی است یا سرتیتر ستون‌ها را ندارد.")

    stats = {"processed": 0, "merged": 0, "duplicate": 0, "failed": 0}

    def pick(row: dict, *keys: str) -> str:
        norm_map = {normalize_persian(k): (v or "").strip() for k, v in row.items() if k}
        for k in keys:
            val = norm_map.get(normalize_persian(k))
            if val:
                return val
        return ""

    for idx, row in enumerate(reader, start=2):
        date_str = normalize_persian(pick(row, "تاریخ", "date", "زمان"))
        desc = pick(row, "شرح", "توضیحات", "description")
        merchant = pick(row, "پذیرنده", "طرف حساب", "merchant") or desc[:80]
        credit_str = normalize_persian(pick(row, "واریز", "بستانکار", "credit", "in"))
        debit_str = normalize_persian(pick(row, "برداشت", "بدهکار", "debit", "out"))
        amount_str = normalize_persian(pick(row, "مبلغ", "amount"))
        dir_str = normalize_persian(pick(row, "نوع", "جهت", "direction"))
        balance_str = normalize_persian(pick(row, "مانده", "موجودی", "balance"))

        raw_line = f"row:{idx} | {date_str} | {desc} | +{credit_str} | -{debit_str} | {amount_str}"
        try:
            occurred_at = _parse_jalali_datetime_from_str(date_str) or timezone.now()
            direction = None
            amount = 0

            if credit_str and re.sub(r"[^\d]", "", credit_str) not in ("", "0"):
                direction = Direction.IN
                amount = _parse_int_amount(credit_str, "ریال")
            elif debit_str and re.sub(r"[^\d]", "", debit_str) not in ("", "0"):
                direction = Direction.OUT
                amount = _parse_int_amount(debit_str, "ریال")
            elif amount_str:
                amount = _parse_int_amount(amount_str, "ریال")
                if any(w in dir_str for w in ("واریز", "in", "بستانکار")) or amount_str.startswith("+"):
                    direction = Direction.IN
                else:
                    direction = Direction.OUT

            if not amount or not direction:
                raise ValueError(f"ردیف {idx}: مبلغ واریز یا برداشت معتبر نیست.")

            balance_after = None
            if balance_str and re.sub(r"[^\d]", "", balance_str):
                balance_after = _parse_int_amount(balance_str, "ریال")
                if balance_str.startswith("-"):
                    balance_after = -balance_after

            payload = {
                "direction": direction,
                "amount": amount,
                "occurred_at": occurred_at.isoformat(),
                "balance_after": balance_after,
                "merchant": merchant[:100],
                "description": desc[:255],
            }
            _, outcome = ingest_raw_record(
                account=account,
                source=DataSource.FILE,
                raw_text=raw_line,
                data=payload,
            )
            stats[outcome] = stats.get(outcome, 0) + 1
        except Exception as exc:
            RawRecord.objects.create(
                account=account,
                source=DataSource.FILE,
                raw_text=raw_line,
                status=RawRecord.Status.FAILED,
                error=str(exc)[:255],
            )
            stats["failed"] += 1

    account.last_synced_at = timezone.now()
    account.save(update_fields=["last_synced_at"])
    return stats