import datetime
import math

from django.db import transaction as db_transaction
from django.db.models import Sum
from django.utils import timezone

from ..models import (
    BankAccount,
    Category,
    Direction,
    FinancialProfile,
    Goal,
    LifeEvent,
    LifeEventKind,
    PurchaseCheck,
    Recommendation,
    RecurringItem,
)
from .simulator import _compute_calm_score, ensure_baseline_scenario, run_scenario_simulation


def _fmt_toman(rial: int) -> str:
    return f"{int(round((rial or 0) / 10)):,} تومان"


def evaluate_purchase_check(
    user,
    title: str,
    amount: int,
    installment_months: int = 0,
    category: Category | None = None,
    impacted_goal: Goal | None = None,
    instance: PurchaseCheck | None = None,
) -> PurchaseCheck:
    """
    ارزیابی اثر واقعی یک خرید نقدی یا قسطی روی:
    - امتیاز آرامش مالی (قبل و بعد)
    - احتمال کسری نقدینگی در افق ۱۲ ماهه
    - روزهای تأخیر در رسیدن به هدف مرتبط
    و تولید حکم شفاف همزاد (پیشنهاد می‌شود / با احتیاط / پیشنهاد نمی‌شود).
    """
    profile, _ = FinancialProfile.objects.get_or_create(user=user)
    baseline = ensure_baseline_scenario(user)
    start_balance = (
        BankAccount.objects.filter(user=user, status=BankAccount.Status.ACTIVE)
        .aggregate(s=Sum("balance"))["s"]
        or 0
    )

    installment_months = max(0, int(installment_months or 0))
    monthly_installment = int(math.ceil(amount / installment_months)) if installment_months > 0 else 0

    # ۱. شبیه‌سازی وضعیت قبل و بعد با مقایسهٔ هم‌تراز (بدون ذخیرهٔ رکورد موقت در دیتابیس)
    base_res = run_scenario_simulation(baseline, horizon_months=12, runs=300, save=False)

    with db_transaction.atomic():
        sid = db_transaction.savepoint()
        LifeEvent.objects.create(
            scenario=baseline,
            kind=LifeEventKind.PURCHASE,
            date=timezone.localdate(),
            one_time_amount=-amount if installment_months == 0 else 0,
            monthly_amount=-monthly_installment if installment_months > 0 else 0,
            duration_months=installment_months if installment_months > 0 else None,
        )
        after_res = run_scenario_simulation(baseline, horizon_months=12, runs=300, save=False)
        db_transaction.savepoint_rollback(sid)

    calm_before = int(base_res.calm_score)
    calm_after = int(after_res.calm_score)

    # ۲. لحاظ کردن فشار قسط جدید روی امتیاز آرامش در خریدهای قسطی
    monthly_income = (base_res.assumptions or {}).get("fixed_monthly_in") or profile.monthly_income or 300_000_000
    base_installments = (
        RecurringItem.objects.filter(
            user=user,
            is_active=True,
            confirmed=True,
            direction=Direction.OUT,
            kind__in=[RecurringItem.Kind.INSTALLMENT, RecurringItem.Kind.CHECK],
        ).aggregate(s=Sum("amount"))["s"]
        or 0
    )
    new_debt_ratio_pct = round(((base_installments + monthly_installment) / max(1, monthly_income)) * 100, 1)

    if installment_months > 0:
        base_debt_pts = float((after_res.calm_breakdown or {}).get("debt_pressure", 20.0))
        _, adj_bd = _compute_calm_score(
            shortfall_prob=after_res.shortfall_probability,
            end_balance_p50=(after_res.monthly[-1]["p50"] if after_res.monthly else start_balance),
            monthly_essential=max(1, (base_res.assumptions or {}).get("fixed_monthly_out", 1)),
            emergency_months_target=profile.emergency_months_target or 3,
            monthly_installments=base_installments + monthly_installment,
            monthly_income=monthly_income,
        )
        debt_delta = float(adj_bd["debt_pressure"]) - base_debt_pts
        calm_after = int(round(max(0, min(100, calm_after + debt_delta))))

    # ۳. محاسبهٔ روزهای تأخیر هدف مرتبط
    goal_delay_days = 0
    if impacted_goal:
        end_p50_before = base_res.monthly[-1]["p50"] if base_res.monthly else start_balance
        monthly_net_saving = (end_p50_before - start_balance) / max(1, len(base_res.monthly or [1]))
        if monthly_net_saving > 0:
            goal_delay_days = max(1, min(3650, int(round((amount / monthly_net_saving) * 30))))
        else:
            fallback_saving = max(1, int(monthly_income * 0.15))
            goal_delay_days = max(1, min(3650, int(round((amount / fallback_saving) * 30))))

    # ۴. تعیین حکم نهایی همزاد
    calm_drop = calm_before - calm_after
    shortfall_after = float(after_res.shortfall_probability or 0.0)
    shortfall_before = float(base_res.shortfall_probability or 0.0)
    exceeds_cash = (installment_months == 0) and (amount > start_balance)

    if (
        exceeds_cash
        or shortfall_after >= 0.25
        or calm_drop >= 15
        or calm_after < 45
        or (installment_months > 0 and new_debt_ratio_pct > 45)
    ):
        verdict = Recommendation.Verdict.NOT_RECOMMENDED
    elif (
        shortfall_after >= 0.10
        or (shortfall_after - shortfall_before) >= 0.05
        or calm_drop >= 5
        or calm_after < 70
        or goal_delay_days >= 30
    ):
        verdict = Recommendation.Verdict.CAUTION
    else:
        verdict = Recommendation.Verdict.RECOMMENDED

    # ۵. ساخت توضیح شفاف و انسانی به فارسی
    parts = []
    if installment_months == 0:
        parts.append(f"خرید نقدی به مبلغ {_fmt_toman(amount)} بررسی شد.")
        if exceeds_cash:
            parts.append(
                f"این مبلغ از مجموع موجودی فعال فعلی شما ({_fmt_toman(start_balance)}) بیشتر است و مستقیماً باعث کسری می‌شود."
            )
    else:
        parts.append(
            f"خرید قسطی در {installment_months} قسط ماهانه به مبلغ حدود {_fmt_toman(monthly_installment)} بررسی شد "
            f"(فشار کل اقساط: {new_debt_ratio_pct}٪ درآمد)."
        )

    if calm_drop > 0:
        parts.append(f"امتیاز آرامش شما را از {calm_before} به {calm_after} کاهش می‌دهد ({calm_drop} امتیاز افت).")
    else:
        parts.append(f"امتیاز آرامش شما در سطح {calm_after} از ۱۰۰ پایدار می‌ماند.")

    sf_before_pct = round(shortfall_before * 100, 1)
    sf_after_pct = round(shortfall_after * 100, 1)
    if sf_after_pct > sf_before_pct:
        parts.append(f"احتمال کسری نقدینگی در ۱۲ ماه آینده از {sf_before_pct}٪ به {sf_after_pct}٪ افزایش می‌یابد.")

    if impacted_goal and goal_delay_days > 0:
        parts.append(f"این خرید رسیدن به هدف «{impacted_goal.title}» را حدود {goal_delay_days} روز به تعویق می‌اندازد.")

    if verdict == Recommendation.Verdict.NOT_RECOMMENDED:
        parts.append("پیشنهاد همزاد: فعلاً این خرید را انجام ندهید یا حداقل ۴۸ ساعت در پارک بگذارید تا تصمیم هیجانی نگیرید.")
    elif verdict == Recommendation.Verdict.CAUTION:
        parts.append("پیشنهاد همزاد: این خرید فشار قابل‌توجهی ایجاد می‌کند؛ پارک ۴۸ ساعته به شما کمک می‌کند مطمئن‌تر تصمیم بگیرید.")
    else:
        parts.append("پیشنهاد همزاد: با توجه به جریان نقدی فعلی، این خرید در محدودهٔ امن قرار دارد.")

    explanation = " ".join(parts)

    if instance is not None:
        instance.title = title.strip()[:120]
        instance.amount = amount
        instance.installment_months = installment_months
        instance.category = category
        instance.impacted_goal = impacted_goal
        instance.goal_delay_days = goal_delay_days
        instance.calm_score_before = calm_before
        instance.calm_score_after = calm_after
        instance.verdict = verdict
        instance.explanation = explanation
        instance.save()
        return instance

    return PurchaseCheck.objects.create(
        user=user,
        title=title.strip()[:120],
        amount=amount,
        installment_months=installment_months,
        category=category,
        impacted_goal=impacted_goal,
        goal_delay_days=goal_delay_days,
        calm_score_before=calm_before,
        calm_score_after=calm_after,
        verdict=verdict,
        explanation=explanation,
        status=PurchaseCheck.Status.CHECKED,
    )