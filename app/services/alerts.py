from django.db.models import Sum
from django.utils import timezone
import jdatetime

from ..models import (
    Alert,
    BankAccount,
    Direction,
    Goal,
    PurchaseCheck,
    Transaction,
    WeatherState,
    add_jalali_months,
    aware_start_of_day,
)
from .planning import get_emergency_fund_benchmark, get_jalali_month_budgets
from .simulator import simulate_30d_weather


def _fmt_toman(rial: int) -> str:
    return f"{int(round(rial / 10)):,} تومان"


def _create_alert_if_new_today(
    user,
    kind: str,
    severity: str,
    title: str,
    body: str,
    action_label: str = "",
    payload: dict | None = None,
):
    """جلوگیری از ساخت هشدار تکراری خوانده‌نشده از یک نوع در همان روز."""
    today = timezone.localdate()
    exists = Alert.objects.filter(
        user=user,
        kind=kind,
        is_read=False,
        created_at__gte=aware_start_of_day(today),
    ).exists()
    if exists:
        return None
    return Alert.objects.create(
        user=user,
        kind=kind,
        severity=severity,
        title=title[:100],
        body=body,
        action_label=action_label[:50],
        payload=payload or {},
    )


def refresh_user_alerts(user) -> int:
    """تولید هوشمند هشدارهای روزانه (هواشناسی، برخورد نقدینگی، بودجه، پول خوابیده، نشت عادت، پارک ۴۸ ساعته، بررسی)."""
    created = 0
    now = timezone.now()
    today = timezone.localdate()
    today_j = jdatetime.date.fromgregorian(date=today)

    # ۱. هواشناسی ۳۰ روزه و بمب‌سنج برخورد نقدینگی
    weather = simulate_30d_weather(user)
    if weather["weather_30d"] == WeatherState.STORMY:
        if _create_alert_if_new_today(
            user=user,
            kind=Alert.Kind.WEATHER,
            severity=Alert.Severity.DANGER,
            title="هشدار هواشناسی مالی: احتمال کسری در ۳۰ روز آینده",
            body=f"بر اساس سررسیدهای پیش‌رو، کف موجودی شما به {_fmt_toman(weather['min_balance'])} می‌رسد.",
            action_label="بررسی در جهان‌های موازی",
            payload={"min_balance": weather["min_balance"]},
        ):
            created += 1

    if weather["collision_dates"]:
        first_col = weather["collision_dates"][0]
        titles_str = " و ".join(first_col["titles"])
        if _create_alert_if_new_today(
            user=user,
            kind=Alert.Kind.COLLISION,
            severity=Alert.Severity.WARNING,
            title=f"برخورد سررسید نقدینگی در {first_col['jalali']}",
            body=f"تعهدات ({titles_str}) هم‌زمان در این تاریخ سررسید می‌شوند؛ پیش از موعد موجودی حساب را آماده کنید.",
            action_label="مشاهده تقویم اقساط",
            payload=first_col,
        ):
            created += 1

    # ۲. بودجه ماه جلالی جاری
    budget_data = get_jalali_month_budgets(user, today_j.year, today_j.month)
    for row in budget_data["rows"]:
        if row["status"] in ("warning", "danger"):
            sev = Alert.Severity.DANGER if row["status"] == "danger" else Alert.Severity.WARNING
            if _create_alert_if_new_today(
                user=user,
                kind=Alert.Kind.BUDGET,
                severity=sev,
                title=f"بودجهٔ «{row['budget'].category.name}» به {row['pct']}٪ رسید",
                body=f"تا امروز {_fmt_toman(row['spent'])} از سقف {_fmt_toman(row['budget'].monthly_limit)} خرج شده است.",
                action_label="مدیریت بودجه",
                payload={"category_id": row["budget"].category_id, "pct": row["pct"]},
            ):
                created += 1
            break

    # ۳. تشخیص پول خوابیده و آینهٔ تورم
    emergency = get_emergency_fund_benchmark(user)
    idle_total = (
        BankAccount.objects.filter(
            user=user, status=BankAccount.Status.ACTIVE, include_in_idle_cash=True
        ).aggregate(s=Sum("balance"))["s"]
        or 0
    )
    excess_idle = idle_total - emergency["recommended_total"]
    if emergency["recommended_total"] > 0 and excess_idle >= 200_000_000:  # حداقل ۲۰ میلیون تومان مازاد
        loss_3m = int(excess_idle * (0.35 / 4.0))
        if _create_alert_if_new_today(
            user=user,
            kind=Alert.Kind.IDLE_CASH,
            severity=Alert.Severity.INFO,
            title="تشخیص پول خوابیده در برابر تورم",
            body=(
                f"حدود {_fmt_toman(excess_idle)} مازاد بر صندوق اضطراری در حساب‌های جاری شما خوابیده است "
                f"که طی ۳ ماه حدود {_fmt_toman(loss_3m)} قدرت خرید از دست می‌دهد."
            ),
            action_label="مشاهده پیشنهادهای سپرده و صندوق",
            payload={"excess_idle": excess_idle, "loss_3m": loss_3m},
        ):
            created += 1

    # ۴. نشت‌سنج عادت‌های غیرضروری (۳ ماه اخیر)
    start_3m = add_jalali_months(today, -3)
    top_leak = (
        Transaction.objects.for_user(user)
        .real_flow()
        .filter(
            direction=Direction.OUT,
            category__is_essential=False,
            occurred_at__gte=aware_start_of_day(start_3m),
        )
        .values("category__name")
        .annotate(total=Sum("amount"))
        .order_by("-total")
        .first()
    )
    if top_leak and top_leak["total"] >= 100_000_000:
        annual_est = int((top_leak["total"] / 3) * 12)
        if _create_alert_if_new_today(
            user=user,
            kind=Alert.Kind.LEAK,
            severity=Alert.Severity.WARNING,
            title=f"نشت مالی در دستهٔ «{top_leak['category__name']}»",
            body=(
                f"ادامهٔ این روند در سال حدود {_fmt_toman(annual_est)} هزینه دارد؛ "
                "می‌توانید اثر اصلاح ۲۰ تا ۴۰ درصدی آن را در جهان‌های موازی ببینید."
            ),
            action_label="شبیه‌سازی اصلاح خرج",
            payload={"category": top_leak["category__name"], "annual_est": annual_est},
        ):
            created += 1

    # ۵. پایان زمان پارک ۴۸ ساعته
    due_parked = PurchaseCheck.objects.filter(
        user=user, status=PurchaseCheck.Status.PARKED, remind_at__lte=now
    ).first()
    if due_parked:
        if _create_alert_if_new_today(
            user=user,
            kind=Alert.Kind.COOLING_OFF,
            severity=Alert.Severity.INFO,
            title=f"زمان پارک ۴۸ ساعتهٔ «{due_parked.title}» تمام شد",
            body="هنوز قصد خریدش را دارید یا از آن منصرف می‌شوید تا به عنوان پیروزی آرامش ثبت شود؟",
            action_label="تصمیم‌گیری درباره خرید",
            payload={"purchase_id": due_parked.pk},
        ):
            created += 1

    # ۶. تراکنش‌های نیازمند پاسخ «برای چه بود؟»
    pending_count = Transaction.objects.for_user(user).pending_review().count()
    if pending_count > 0:
        if _create_alert_if_new_today(
            user=user,
            kind=Alert.Kind.REVIEW,
            severity=Alert.Severity.INFO,
            title=f"{pending_count} تراکنش منتظر پاسخ «برای چه بود؟»",
            body="با مشخص کردن دستهٔ این تراکنش‌ها، دقت پیش‌بینی و یادگیری همزاد بیشتر می‌شود.",
            action_label="پاسخ سریع",
            payload={"pending_count": pending_count},
        ):
            created += 1

    return created