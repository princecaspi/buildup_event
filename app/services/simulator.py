import datetime
from decimal import Decimal
import random

from django.db.models import Sum
from django.utils import timezone
import jdatetime

from ..models import (
    BankAccount,
    Category,
    Direction,
    FinancialProfile,
    Goal,
    LifeEvent,
    RecurringItem,
    Scenario,
    ScenarioAction,
    SimulationResult,
    WeatherState,
    add_jalali_months,
)
from .peers import estimate_category_distributions


def calculate_loan_installment(principal: int, annual_rate_pct, months: int) -> int:
    """محاسبهٔ قسط ماهانهٔ وام با فرمول استاندارد بانکی (به ریال)."""
    if principal <= 0 or months <= 0:
        return 0
    rate = float(annual_rate_pct or 0)
    if rate <= 0:
        return int(round(principal / months))
    r = (rate / 100.0) / 12.0
    factor = (1 + r) ** months
    return int(round(principal * (r * factor) / (factor - 1)))


def _percentile(sorted_vals: list[int], pct: float) -> int:
    if not sorted_vals:
        return 0
    idx = (len(sorted_vals) - 1) * pct
    lo = int(idx)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = idx - lo
    return int(round(sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac))


def _user_starting_balance(user) -> int:
    return (
        BankAccount.objects.filter(user=user, status=BankAccount.Status.ACTIVE)
        .aggregate(s=Sum("balance"))["s"]
        or 0
    )


def simulate_30d_weather(user, scenario: Scenario | None = None) -> dict:
    """
    شبیه‌سازی روزبه‌روز جریان نقدی ۳۰ روز آینده برای:
    - تشخیص وضعیت هواشناسی (آفتابی / ابری / طوفانی)
    - کشف تاریخ دقیق برخورد سررسید نقدینگی (collision_dates)
    """
    today = timezone.localdate()
    profile, _ = FinancialProfile.objects.get_or_create(user=user)
    start_balance = _user_starting_balance(user)

    # برآورد خرج متغیر روزانه (بدون اجاره و قسط که از RecurringItem می‌آید)
    cat_stats, _, _ = estimate_category_distributions(user)
    spending_changes = (scenario.spending_changes or {}) if scenario else {}

    monthly_variable = 0
    for slug, st in cat_stats.items():
        if slug in ("rent", "installment", "insurance"):
            continue
        pct_change = float(spending_changes.get(slug, 0)) / 100.0
        monthly_variable += max(0, int(st["mean"] * (1 + pct_change)))

    daily_variable = int(monthly_variable / 30)

    # استخراج سررسیدهای دقیق در ۳۰ روز آینده
    rec_items = list(
        RecurringItem.objects.filter(user=user, is_active=True, confirmed=True)
    )
    events_by_day = {}
    for item in rec_items:
        due = item.next_due
        guard = 0
        while due <= today + datetime.timedelta(days=30) and guard < 3:
            if due >= today:
                events_by_day.setdefault(due, []).append(item)
            due = add_jalali_months(due, max(1, item.interval_months), item.due_day)
            guard += 1

    balance = start_balance
    min_balance = start_balance
    first_shortfall_date = None
    collision_dates = []
    daily_series = []

    for offset in range(30):
        day = today + datetime.timedelta(days=offset)
        day_in = 0
        day_out = daily_variable
        day_titles = []

        for item in events_by_day.get(day, []):
            if item.direction == Direction.IN:
                day_in += item.amount
            else:
                day_out += item.amount
                day_titles.append(item.title)

        balance += day_in - day_out
        if balance < min_balance:
            min_balance = balance
        if balance < 0 and first_shortfall_date is None:
            first_shortfall_date = day
        if len(day_titles) >= 2 or (balance < 0 and day_titles):
            collision_dates.append(
                {
                    "date": day.isoformat(),
                    "jalali": jdatetime.date.fromgregorian(date=day).strftime("%Y/%m/%d"),
                    "titles": day_titles,
                    "balance_after": balance,
                }
            )

        daily_series.append(
            {
                "day": jdatetime.date.fromgregorian(date=day).strftime("%m/%d"),
                "balance": balance,
            }
        )

    monthly_income = profile.monthly_income or 300_000_000
    if min_balance < 0:
        weather = WeatherState.STORMY
    elif min_balance < int(monthly_income * 0.20):
        weather = WeatherState.CLOUDY
    else:
        weather = WeatherState.SUNNY

    return {
        "weather_30d": weather,
        "min_balance": min_balance,
        "first_shortfall_date": first_shortfall_date,
        "collision_dates": collision_dates,
        "daily_series": daily_series,
    }


def _compute_calm_score(
    shortfall_prob: float,
    end_balance_p50: int,
    monthly_essential: int,
    emergency_months_target: int,
    monthly_installments: int,
    monthly_income: int,
) -> tuple[int, dict]:
    """
    محاسبهٔ امتیاز آرامش مالی (۰ تا ۱۰۰) با تفکیک ۳ جزء شفاف:
    ۱. نبود احتمال کسری (۴۵ امتیاز)
    ۲. پوشش صندوق اضطراری (۳۵ امتیاز)
    ۳. فشار اقساط نسبت به درآمد (۲۰ امتیاز)
    """
    no_shortfall_pts = round((1.0 - max(0.0, min(1.0, shortfall_prob))) * 45.0, 1)

    target_emergency = max(1, monthly_essential * max(1, emergency_months_target))
    em_ratio = max(0.0, min(1.0, end_balance_p50 / target_emergency)) if end_balance_p50 > 0 else 0.0
    emergency_pts = round(em_ratio * 35.0, 1)

    inc = max(1, monthly_income)
    debt_ratio = monthly_installments / inc
    if debt_ratio <= 0.30:
        debt_pts = 20.0
    elif debt_ratio >= 0.60:
        debt_pts = 0.0
    else:
        debt_pts = round((1.0 - (debt_ratio - 0.30) / 0.30) * 20.0, 1)

    total = int(round(max(0, min(100, no_shortfall_pts + emergency_pts + debt_pts))))
    breakdown = {
        "no_shortfall": no_shortfall_pts,
        "emergency_buffer": emergency_pts,
        "debt_pressure": debt_pts,
        "debt_ratio_pct": round(debt_ratio * 100, 1),
    }
    return total, breakdown


def run_scenario_simulation(
    scenario: Scenario,
    horizon_months: int = 12,
    runs: int = 500,
    save: bool = True,
) -> SimulationResult:
    """
    موتور شبیه‌سازی مونت‌کارلو برای یک جهان موازی روی افق ماه‌های جلالی آینده.
    شامل: رفتار کاربر + افراد مشابه، اقساط/درآمدهای تکراری، اقدام‌های ترکیبی،
    آزمون ضربهٔ زندگی با پوشش بیمه، آینهٔ تورم و امتیاز آرامش.
    """
    user = scenario.user
    profile, _ = FinancialProfile.objects.get_or_create(user=user)
    start_balance = _user_starting_balance(user)

    cat_stats, months_of_data, peer_sample_size = estimate_category_distributions(user)
    spending_changes = scenario.spending_changes or {}

    # تفکیک تعهدات و درآمدهای ثابت ماهانه از RecurringItem
    rec_items = list(RecurringItem.objects.filter(user=user, is_active=True, confirmed=True))
    fixed_monthly_in = sum(
        int(i.amount / max(1, i.interval_months)) for i in rec_items if i.direction == Direction.IN
    )
    if fixed_monthly_in <= 0:
        fixed_monthly_in = profile.monthly_income or 300_000_000

    fixed_monthly_out = sum(
        int(i.amount / max(1, i.interval_months)) for i in rec_items if i.direction == Direction.OUT
    )
    base_installments = sum(
        int(i.amount / max(1, i.interval_months))
        for i in rec_items
        if i.direction == Direction.OUT and i.kind in (RecurringItem.Kind.INSTALLMENT, RecurringItem.Kind.CHECK)
    )

    # دسته‌های ضروری برای محاسبهٔ صندوق اضطراری
    essential_slugs = set(Category.objects.filter(is_essential=True).values_list("slug", flat=True))
    variable_categories = []
    monthly_essential_var = 0
    for slug, st in cat_stats.items():
        if slug in ("rent", "installment", "insurance"):
            continue
        pct = float(spending_changes.get(slug, 0)) / 100.0
        adj_mean = max(0, int(st["mean"] * (1 + pct)))
        adj_std = max(0, int(st["std"] * (1 + pct)))
        variable_categories.append((slug, adj_mean, adj_std))
        if slug in essential_slugs:
            monthly_essential_var += adj_mean

    monthly_essential_total = fixed_monthly_out + monthly_essential_var

    # آماده‌سازی اقدام‌های ترکیبی (ScenarioAction) و بیمه‌های پوشش‌دهنده
    actions = list(scenario.actions.select_related("product").all())
    covered_event_map = {}  # event_kind -> product_name
    extra_monthly_installments = 0
    total_cost = 0

    for act in actions:
        if act.action_type == ScenarioAction.ActionType.INSURANCE and act.product:
            for ev_kind in (act.product.covered_events or []):
                covered_event_map[ev_kind] = act.product.name
        elif act.action_type == ScenarioAction.ActionType.LOAN:
            rate = act.product.annual_rate if act.product else Decimal("23.00")
            m = act.months or (act.product.max_months if act.product and act.product.max_months else 24)
            inst = calculate_loan_installment(act.amount, rate, m)
            extra_monthly_installments += inst
            total_cost += max(0, (inst * m) - act.amount)

    # آماده‌سازی تاریخ ماه‌های جلالی آینده
    today = timezone.localdate()
    today_j = jdatetime.date.fromgregorian(date=today)
    first_of_cur_j = jdatetime.date(today_j.year, today_j.month, 1).togregorian()

    month_labels = []
    month_dates = []
    for m_idx in range(1, horizon_months + 1):
        g_m = add_jalali_months(first_of_cur_j, m_idx)
        j_m = jdatetime.date.fromgregorian(date=g_m)
        month_labels.append(f"{j_m.year}/{j_m.month:02d}")
        month_dates.append((j_m.year, j_m.month))

    # آماده‌سازی ضربه‌های زندگی (LifeEvent) روی اندیس ماه‌های شبیه‌سازی
    life_events = list(scenario.events.all())
    event_impacts_by_month = [0] * horizon_months
    insurance_saves = []

    for ev in life_events:
        ev_j = jdatetime.date.fromgregorian(date=ev.date)
        try:
            start_idx = month_dates.index((ev_j.year, ev_j.month))
        except ValueError:
            # اگر تاریخ رویداد در ماه جاری یا کمی قبل بود، از ماه اول اعمال شود
            start_idx = 0 if ev.date <= add_jalali_months(first_of_cur_j, 1) else None
        if start_idx is None:
            continue

        cover_factor = 1.0
        if ev.kind in covered_event_map:
            cover_factor = 0.30  # بیمه ۷۰٪ هزینهٔ ضربه را جبران می‌کند
            insurance_saves.append(
                f"بیمه «{covered_event_map[ev.kind]}» ۷۰٪ اثر «{ev.get_kind_display()}» را پوشش داد."
            )

        if ev.one_time_amount:
            eff_one = int(ev.one_time_amount * cover_factor) if ev.one_time_amount < 0 else ev.one_time_amount
            event_impacts_by_month[start_idx] += eff_one

        if ev.monthly_amount:
            dur = ev.duration_months or (horizon_months - start_idx)
            eff_m = int(ev.monthly_amount * cover_factor) if ev.monthly_amount < 0 else ev.monthly_amount
            for k in range(start_idx, min(horizon_months, start_idx + dur)):
                event_impacts_by_month[k] += eff_m

    # محاسبهٔ جریان قطعی ماهانهٔ اکشن‌ها (ScenarioAction)
    action_flows_by_month = [0] * horizon_months
    for act in actions:
        start_m = max(0, act.start_after_months)
        if act.action_type == ScenarioAction.ActionType.LOAN:
            rate = act.product.annual_rate if act.product else Decimal("23.00")
            m_dur = act.months or (act.product.max_months if act.product and act.product.max_months else 24)
            inst = calculate_loan_installment(act.amount, rate, m_dur)
            if start_m < horizon_months:
                action_flows_by_month[start_m] += act.amount
            for k in range(start_m + 1, min(horizon_months, start_m + 1 + m_dur)):
                action_flows_by_month[k] -= inst

        elif act.action_type == ScenarioAction.ActionType.DEPOSIT:
            rate = float(act.product.annual_rate if act.product and act.product.annual_rate else 18.0)
            m_dur = act.months or 12
            monthly_profit = int(round(act.amount * (rate / 100.0) / 12.0))
            if start_m < horizon_months:
                action_flows_by_month[start_m] -= act.amount
            for k in range(start_m + 1, min(horizon_months, start_m + 1 + m_dur)):
                action_flows_by_month[k] += monthly_profit
            end_m = start_m + m_dur
            if end_m < horizon_months:
                action_flows_by_month[end_m] += act.amount

        elif act.action_type == ScenarioAction.ActionType.INSURANCE:
            prem = act.amount or (act.product.monthly_premium if act.product else 0)
            m_dur = act.months or horizon_months
            for k in range(start_m, min(horizon_months, start_m + m_dur)):
                action_flows_by_month[k] -= prem
                total_cost += prem

        elif act.action_type == ScenarioAction.ActionType.INVEST:
            rate = float(act.product.annual_rate if act.product and act.product.annual_rate else 30.0)
            m_dur = act.months or horizon_months
            monthly_profit = int(round(act.amount * (rate / 100.0) / 12.0))
            if start_m < horizon_months:
                action_flows_by_month[start_m] -= act.amount
            for k in range(start_m + 1, min(horizon_months, start_m + 1 + m_dur)):
                action_flows_by_month[k] += monthly_profit

        elif act.action_type == ScenarioAction.ActionType.LUMP_SUM:
            if start_m < horizon_months:
                action_flows_by_month[start_m] -= act.amount

    # اجرای مونت‌کارلو با سید قطعی برای پایداری نتیجه در دمو
    rng = random.Random(1405 + (scenario.pk or 0))
    monthly_samples = [[] for _ in range(horizon_months)]
    shortfall_runs = 0

    for _ in range(runs):
        bal = start_balance
        had_shortfall = False
        for m_idx in range(horizon_months):
            var_out = 0
            for _, m_val, sd_val in variable_categories:
                draw = int(rng.gauss(m_val, sd_val))
                if draw > 0:
                    var_out += draw

            net_flow = (
                fixed_monthly_in
                - fixed_monthly_out
                - var_out
                + action_flows_by_month[m_idx]
                + event_impacts_by_month[m_idx]
            )
            bal += net_flow
            if bal < 0:
                had_shortfall = True
            monthly_samples[m_idx].append(bal)

        if had_shortfall:
            shortfall_runs += 1

    # استخراج صدک‌ها و آینهٔ تورم (real_p50)
    annual_inf = float(scenario.annual_inflation_rate or 35.0) / 100.0
    monthly_inf = (1.0 + annual_inf) ** (1.0 / 12.0) - 1.0

    monthly_json = []
    min_p50 = start_balance
    goal_reached_month = None
    goal_needed = None
    if scenario.goal:
        goal_needed = max(0, scenario.goal.target_amount - scenario.goal.saved_amount)

    for m_idx in range(horizon_months):
        arr = sorted(monthly_samples[m_idx])
        p10 = _percentile(arr, 0.10)
        p50 = _percentile(arr, 0.50)
        p90 = _percentile(arr, 0.90)
        real_p50 = int(round(p50 / ((1.0 + monthly_inf) ** (m_idx + 1))))

        if p50 < min_p50:
            min_p50 = p50
        if goal_needed is not None and goal_reached_month is None and p50 >= goal_needed:
            goal_reached_month = m_idx + 1

        monthly_json.append(
            {
                "month": month_labels[m_idx],
                "p10": p10,
                "p50": p50,
                "p90": p90,
                "real_p50": real_p50,
            }
        )

    shortfall_prob = round(shortfall_runs / max(1, runs), 4)
    weather_info = simulate_30d_weather(user, scenario=scenario)
    end_p50 = monthly_json[-1]["p50"] if monthly_json else start_balance
    real_end_balance = monthly_json[-1]["real_p50"] if monthly_json else start_balance

    calm_score, calm_breakdown = _compute_calm_score(
        shortfall_prob=shortfall_prob,
        end_balance_p50=end_p50,
        monthly_essential=monthly_essential_total,
        emergency_months_target=profile.emergency_months_target or 3,
        monthly_installments=base_installments + extra_monthly_installments,
        monthly_income=fixed_monthly_in,
    )

    result = SimulationResult(
        scenario=scenario,
        horizon_months=horizon_months,
        runs=runs,
        monthly=monthly_json,
        weather_30d=weather_info["weather_30d"],
        min_projected_balance=min(min_p50, weather_info["min_balance"]),
        first_shortfall_date=weather_info["first_shortfall_date"],
        real_end_balance=real_end_balance,
        shortfall_probability=shortfall_prob,
        goal_reached_month=goal_reached_month,
        total_cost=total_cost,
        calm_score=calm_score,
        calm_breakdown=calm_breakdown,
        months_of_data=months_of_data,
        peer_sample_size=peer_sample_size,
        assumptions={
            "annual_inflation_pct": float(scenario.annual_inflation_rate or 35),
            "fixed_monthly_in": fixed_monthly_in,
            "fixed_monthly_out": fixed_monthly_out,
            "insurance_saves": insurance_saves,
        },
    )
    if save:
        result.save()
    return result


def ensure_baseline_scenario(user) -> Scenario:
    """اطمینان از وجود مسیر «ادامهٔ وضع فعلی» و حداقل یک نتیجهٔ شبیه‌سازی برای کاربر."""
    baseline = Scenario.objects.filter(user=user, is_baseline=True).first()
    if not baseline:
        first_goal = Goal.objects.filter(user=user, status=Goal.Status.ACTIVE).order_by("priority").first()
        baseline = Scenario.objects.create(
            user=user,
            goal=first_goal,
            title="ادامهٔ وضع فعلی",
            is_baseline=True,
            is_selected=not Scenario.objects.filter(user=user, is_selected=True).exists(),
            annual_inflation_rate=Decimal("35.00"),
        )
    if not baseline.results.exists():
        run_scenario_simulation(baseline, horizon_months=12, runs=300, save=True)
    return baseline