from collections import defaultdict
import datetime
from statistics import median

from django.db.models import Q, Sum
from django.utils import timezone
import jdatetime

from ..models import (
    Budget,
    Category,
    Direction,
    FinancialProfile,
    Goal,
    RecurringItem,
    Transaction,
    add_jalali_months,
    aware_start_of_day,
    jalali_month_days,
    jalali_month_range,
    normalize_persian,
)

JALALI_MONTH_NAMES = {
    1: "فروردین",
    2: "اردیبهشت",
    3: "خرداد",
    4: "تیر",
    5: "مرداد",
    6: "شهریور",
    7: "مهر",
    8: "آبان",
    9: "آذر",
    10: "دی",
    11: "بهمن",
    12: "اسفند",
}


def get_jalali_month_label(jy: int, jm: int) -> str:
    return f"{JALALI_MONTH_NAMES.get(jm, jm)} {jy}"


def shift_jalali_month(jy: int, jm: int, delta: int) -> tuple[int, int]:
    total = (jy * 12 + (jm - 1)) + delta
    ny, zero_m = divmod(total, 12)
    return ny, zero_m + 1


def _infer_recurring_kind(direction: str, cat_slug: str, label: str) -> str:
    norm = normalize_persian(label)
    if direction == Direction.IN:
        return RecurringItem.Kind.SALARY if (cat_slug == "salary" or "حقوق" in norm) else RecurringItem.Kind.OTHER
    if cat_slug == "rent" or "اجاره" in norm:
        return RecurringItem.Kind.RENT
    if cat_slug == "installment" or any(w in norm for w in ("قسط", "وام", "تسهیلات")):
        return RecurringItem.Kind.INSTALLMENT
    if "چک" in norm:
        return RecurringItem.Kind.CHECK
    if "قرعه" in norm:
        return RecurringItem.Kind.POOL
    if cat_slug == "insurance" or "بیمه" in norm:
        return RecurringItem.Kind.INSURANCE
    if cat_slug == "subscription" or any(w in norm for w in ("اشتراک", "اینترنت", "فیبر")):
        return RecurringItem.Kind.SUBSCRIPTION
    return RecurringItem.Kind.OTHER


def detect_recurring_candidates(user) -> int:
    """
    اسکن تراکنش‌های واقعی ۴ ماه جلالی اخیر برای کشف درآمدها و تعهدات تکراری
    (هم‌جهت، هم‌دسته/پذیرنده، مبلغ با اختلاف حداکثر ۵٪ در حداقل ۲ ماه جلالی مجزا).
    موارد کشف‌شده با detected_automatically=True و confirmed=False ثبت می‌شوند.
    """
    today = timezone.localdate()
    start_date = add_jalali_months(today, -4)

    txs = (
        Transaction.objects.for_user(user)
        .real_flow()
        .filter(occurred_at__gte=aware_start_of_day(start_date))
        .select_related("account", "category")
        .order_by("occurred_at")
    )

    groups = defaultdict(list)
    for tx in txs:
        key_label = normalize_persian(tx.merchant) or (tx.category.slug if tx.category else "")
        if not key_label:
            continue
        group_key = (tx.direction, tx.category_id, key_label)
        groups[group_key].append(tx)

    existing_items = list(RecurringItem.objects.filter(user=user))
    created_count = 0

    for (direction, category_id, key_label), items in groups.items():
        # گروه‌بندی به تفکیک ماه جلالی
        by_month = defaultdict(list)
        for tx in items:
            local_d = timezone.localtime(tx.occurred_at).date()
            jd = jdatetime.date.fromgregorian(date=local_d)
            by_month[(jd.year, jd.month)].append(tx)

        if len(by_month) < 2:
            continue

        # بررسی ثبات مبلغ (±۵٪ نسبت به میانه) و تکرار تقریباً یک‌بار در ماه
        rep_txs = [month_txs[-1] for _, month_txs in sorted(by_month.items())]
        amounts = [t.amount for t in rep_txs]
        med_amount = int(median(amounts))
        if med_amount <= 0:
            continue

        stable_txs = [t for t in rep_txs if abs(t.amount - med_amount) <= med_amount * 0.05]
        if len(stable_txs) < 2:
            continue

        last_tx = stable_txs[-1]
        last_local = timezone.localtime(last_tx.occurred_at).date()
        last_j = jdatetime.date.fromgregorian(date=last_local)

        # جلوگیری از ساخت تکراری اگر قبلاً مورد مشابه (تأییدشده یا در انتظار) وجود دارد
        duplicate = False
        for ex in existing_items:
            same_dir = ex.direction == direction
            similar_amt = abs(ex.amount - med_amount) <= max(med_amount, ex.amount) * 0.08
            same_cat = (category_id is not None) and (ex.category_id == category_id)
            similar_title = key_label in normalize_persian(ex.title) or normalize_persian(ex.title) in key_label
            if same_dir and similar_amt and (same_cat or similar_title):
                duplicate = True
                break
        if duplicate:
            continue

        # محاسبه سررسید بعدی در ماه جلالی آینده (یا همین ماه اگر هنوز نرسیده)
        next_due = add_jalali_months(last_local, 1, anchor_day=last_j.day)
        while next_due < today:
            next_due = add_jalali_months(next_due, 1, anchor_day=last_j.day)

        title_base = last_tx.merchant.strip() or (last_tx.category.name if last_tx.category else "تعهد تکراری")
        cat_slug = last_tx.category.slug if last_tx.category else ""
        kind = _infer_recurring_kind(direction, cat_slug, title_base)

        new_item = RecurringItem.objects.create(
            user=user,
            account=last_tx.account,
            category=last_tx.category,
            title=title_base[:80],
            kind=kind,
            direction=direction,
            amount=med_amount,
            interval_months=1,
            due_day=last_j.day,
            next_due=next_due,
            detected_automatically=True,
            confirmed=False,
            is_active=True,
        )
        existing_items.append(new_item)
        created_count += 1

    return created_count


def get_upcoming_recurring_items(user, days: int = 30) -> list[dict]:
    """لیست سررسیدهای عقب‌افتاده و ۳۰ روز آینده برای خط‌زمان تعهدات و درآمدها."""
    today = timezone.localdate()
    horizon = today + datetime.timedelta(days=days)

    items = (
        RecurringItem.objects.filter(
            user=user,
            is_active=True,
            confirmed=True,
            next_due__lte=horizon,
        )
        .select_related("account", "category")
        .order_by("next_due")
    )

    timeline = []
    for item in items:
        days_left = (item.next_due - today).days
        if days_left < 0:
            urgency = "overdue"
            urgency_label = f"{abs(days_left)} روز گذشته"
            badge_class = "bg-danger text-white"
        elif days_left == 0:
            urgency = "today"
            urgency_label = "سررسید امروز"
            badge_class = "bg-danger-subtle text-danger border border-danger-subtle"
        elif days_left <= 5:
            urgency = "soon"
            urgency_label = f"{days_left} روز مانده"
            badge_class = "bg-warning-subtle text-warning border border-warning-subtle"
        else:
            urgency = "normal"
            urgency_label = f"{days_left} روز مانده"
            badge_class = "bg-info-subtle text-info border border-info-subtle"

        timeline.append(
            {
                "item": item,
                "days_left": days_left,
                "urgency": urgency,
                "urgency_label": urgency_label,
                "badge_class": badge_class,
            }
        )
    return timeline


def get_jalali_month_budgets(user, jy: int, jm: int) -> dict:
    """
    محاسبهٔ وضعیت بودجه‌های کاربر در یک ماه جلالی مشخص بر اساس تراکنش‌های واقعی (real_flow).
    خروجی هم برای صفحهٔ بودجه و هم برای داشبورد گام ۹ قابل استفاده است.
    """
    budgets = (
        Budget.objects.filter(user=user)
        .select_related("category")
        .order_by("category__name")
    )

    month_txs = (
        Transaction.objects.for_user(user)
        .real_flow()
        .in_jalali_month(jy, jm)
        .filter(direction=Direction.OUT)
    )

    spent_by_cat = {
        row["category_id"]: row["total"] or 0
        for row in month_txs.values("category_id").annotate(total=Sum("amount"))
    }

    rows = []
    total_limit = 0
    total_spent_budgeted = 0
    budgeted_cat_ids = set()

    for b in budgets:
        budgeted_cat_ids.add(b.category_id)
        spent = spent_by_cat.get(b.category_id, 0)
        total_limit += b.monthly_limit
        total_spent_budgeted += spent

        pct = round((spent / b.monthly_limit) * 100, 1) if b.monthly_limit else 0.0
        remaining = b.monthly_limit - spent

        if pct >= 100:
            status = "danger"
            status_label = "عبور از سقف"
        elif pct >= b.alert_threshold_pct:
            status = "warning"
            status_label = "نزدیک به سقف"
        else:
            status = "success"
            status_label = "در محدوده امن"

        rows.append(
            {
                "budget": b,
                "spent": spent,
                "remaining": remaining,
                "pct": pct,
                "bar_pct": min(100, pct),
                "status": status,
                "status_label": status_label,
            }
        )

    # مرتب‌سازی از بحرانی‌ترین به امن‌ترین
    rows.sort(key=lambda r: r["pct"], reverse=True)

    # دسته‌های هزینه‌ای که در این ماه خرج داشته‌اند اما برایشان بودجه تعریف نشده
    unbudgeted_ids = [cid for cid in spent_by_cat.keys() if cid and cid not in budgeted_cat_ids]
    unbudgeted_cats = {c.pk: c for c in Category.objects.filter(pk__in=unbudgeted_ids)}
    unbudgeted_rows = [
        {"category": unbudgeted_cats[cid], "spent": spent_by_cat[cid]}
        for cid in unbudgeted_ids
        if cid in unbudgeted_cats
    ]
    unbudgeted_rows.sort(key=lambda r: r["spent"], reverse=True)

    total_all_out = sum(spent_by_cat.values())
    overall_pct = round((total_spent_budgeted / total_limit) * 100, 1) if total_limit else 0.0

    start_g, end_g = jalali_month_range(jy, jm)
    return {
        "jy": jy,
        "jm": jm,
        "month_label": get_jalali_month_label(jy, jm),
        "start_date": start_g,
        "end_date": end_g - datetime.timedelta(days=1),
        "rows": rows,
        "unbudgeted_rows": unbudgeted_rows,
        "total_limit": total_limit,
        "total_spent_budgeted": total_spent_budgeted,
        "total_remaining": total_limit - total_spent_budgeted,
        "total_all_out": total_all_out,
        "overall_pct": overall_pct,
        "overall_bar_pct": min(100, overall_pct),
    }


def get_emergency_fund_benchmark(user) -> dict:
    """
    محاسبهٔ مبلغ پیشنهادی صندوق اضطراری بر اساس emergency_months_target پروفایل مالی
    و میانگین هزینه‌های ضروری ماهانه کاربر (یا تعهدات ضروری).
    """
    profile, _ = FinancialProfile.objects.get_or_create(user=user)
    target_months = profile.emergency_months_target or 3

    # محاسبه میانگین هزینه ضروری از ۳ ماه اخیر
    today = timezone.localdate()
    start_3m = add_jalali_months(today, -3)
    essential_txs = (
        Transaction.objects.for_user(user)
        .real_flow()
        .filter(
            direction=Direction.OUT,
            category__is_essential=True,
            occurred_at__gte=aware_start_of_day(start_3m),
        )
    )
    total_3m = essential_txs.aggregate(s=Sum("amount"))["s"] or 0

    # تعداد ماه‌های جلالی متمایز دارای داده ضروری
    distinct_months = set()
    for dt in essential_txs.values_list("occurred_at", flat=True):
        jd = jdatetime.date.fromgregorian(date=timezone.localtime(dt).date())
        distinct_months.add((jd.year, jd.month))

    if distinct_months:
        monthly_essential = int(total_3m / len(distinct_months))
    else:
        # جایگزین: تعهدات تکراری فعال یا ۶۰٪ درآمد پروفایل
        rec_out = (
            RecurringItem.objects.filter(
                user=user, is_active=True, confirmed=True, direction=Direction.OUT
            ).aggregate(s=Sum("amount"))["s"]
            or 0
        )
        monthly_essential = rec_out or int((profile.monthly_income or 0) * 0.6)

    recommended_total = monthly_essential * target_months
    emergency_saved = (
        Goal.objects.filter(user=user, kind=Goal.Kind.EMERGENCY, status=Goal.Status.ACTIVE)
        .aggregate(s=Sum("saved_amount"))["s"]
        or 0
    )
    months_covered = round(emergency_saved / monthly_essential, 1) if monthly_essential > 0 else 0.0
    coverage_pct = min(100, round((emergency_saved / recommended_total) * 100, 1)) if recommended_total > 0 else 0.0

    return {
        "target_months": target_months,
        "monthly_essential": monthly_essential,
        "recommended_total": recommended_total,
        "emergency_saved": emergency_saved,
        "months_covered": months_covered,
        "coverage_pct": coverage_pct,
        "is_ready_for_risk": (recommended_total > 0 and emergency_saved >= recommended_total),
    }