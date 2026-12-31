from django.db import transaction
from django.db.models import Sum

from ..models import (
    BankAccount,
    Direction,
    FinancialProduct,
    FinancialProfile,
    Goal,
    Recommendation,
    RecurringItem,
    RiskLevel,
)
from .planning import get_emergency_fund_benchmark
from .simulator import calculate_loan_installment, ensure_baseline_scenario


def _fmt_toman(rial: int) -> str:
    return f"{int(round(rial / 10)):,} تومان"


@transaction.atomic
def generate_recommendations(user, goal: Goal | None = None) -> list[Recommendation]:
    """
    ارزیابی همهٔ محصولات مالی فعال و تولید پیشنهادهای شخصی‌سازی‌شده با دلیل عددی.
    تفکیک صریح بین «واجد شرایط ارائه‌دهنده (is_eligible)» و «نظر همزاد (verdict)».
    """
    profile, _ = FinancialProfile.objects.get_or_create(user=user)
    baseline = ensure_baseline_scenario(user)
    base_res = baseline.results.first()
    emergency = get_emergency_fund_benchmark(user)

    monthly_income = profile.monthly_income or 300_000_000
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
    idle_cash_total = (
        BankAccount.objects.filter(
            user=user, status=BankAccount.Status.ACTIVE, include_in_idle_cash=True
        ).aggregate(s=Sum("balance"))["s"]
        or 0
    )
    excess_idle = max(0, idle_cash_total - emergency["recommended_total"])

    if goal is None:
        goal = Goal.objects.filter(user=user, status=Goal.Status.ACTIVE).order_by("priority").first()

    # حذف پیشنهادهای بررسی‌نشده قبلی برای تولید تحلیل تازه
    Recommendation.objects.filter(user=user, status=Recommendation.Status.NEW).delete()

    products = FinancialProduct.objects.filter(is_active=True)
    created_recs = []

    for prod in products:
        reasons = []
        is_eligible = True
        verdict = Recommendation.Verdict.RECOMMENDED
        score = 70.0

        # ۱. بررسی شرط درآمد ارائه‌دهنده
        if prod.min_monthly_income and monthly_income < prod.min_monthly_income:
            is_eligible = False
            verdict = Recommendation.Verdict.NOT_RECOMMENDED
            score -= 40
            reasons.append(
                f"حداقل درآمد موردنیاز این محصول {_fmt_toman(prod.min_monthly_income)} است."
            )

        # ۲. تحلیل اختصاصی بر اساس نوع محصول
        if prod.kind == FinancialProduct.Kind.LOAN:
            target_loan = (
                max(prod.min_amount, min(goal.target_amount - goal.saved_amount, prod.max_amount or 10**12))
                if goal
                else max(prod.min_amount, 1_500_000_000)
            )
            months = prod.max_months or 24
            inst = calculate_loan_installment(target_loan, prod.annual_rate or 23, months)
            new_debt_ratio = (base_installments + inst) / max(1, monthly_income)
            base_shortfall = base_res.shortfall_probability if base_res else 0.0

            if new_debt_ratio > 0.45 or base_shortfall > 0.20:
                verdict = Recommendation.Verdict.NOT_RECOMMENDED
                score -= 35
                reasons.append(
                    f"این وام را پیشنهاد نمی‌کنم؛ قسط ماهانهٔ آن ({_fmt_toman(inst)}) "
                    f"فشار اقساط را به {round(new_debt_ratio * 100)}٪ درآمد می‌رساند و خطر کسری دارد."
                )
            elif prod.waiting_months > 0:
                verdict = Recommendation.Verdict.RECOMMENDED if is_eligible else Recommendation.Verdict.NOT_RECOMMENDED
                score += 18
                reasons.append(
                    f"با نرخ {prod.annual_rate}٪ و {prod.waiting_months} ماه سپرده‌گذاری، قسط آن "
                    f"({_fmt_toman(inst)}) با جریان نقدی شما سازگار است."
                )
            else:
                verdict = Recommendation.Verdict.CAUTION if is_eligible else Recommendation.Verdict.NOT_RECOMMENDED
                score -= 5
                reasons.append(
                    f"قسط تخمینی {_fmt_toman(inst)} است ({round(new_debt_ratio * 100)}٪ درآمد)؛ "
                    f"نرخ {prod.annual_rate}٪ هزینهٔ سود بالایی ایجاد می‌کند."
                )

        elif prod.kind == FinancialProduct.Kind.FUND:
            if prod.risk_level >= RiskLevel.MEDIUM and not emergency["is_ready_for_risk"]:
                verdict = Recommendation.Verdict.NOT_RECOMMENDED
                score -= 35
                reasons.append(
                    "پیش از ورود به صندوق‌های پرنوسان، ابتدا صندوق اضطراری "
                    f"{emergency['target_months']} ماهه خود را تکمیل کنید."
                )
            elif prod.risk_level > profile.risk_level:
                verdict = Recommendation.Verdict.CAUTION
                score -= 15
                reasons.append("سطح ریسک این صندوق بالاتر از ریسک‌پذیری ثبت‌شده در پروفایل شماست.")
            elif excess_idle > 0 and prod.risk_level <= RiskLevel.LOW:
                verdict = Recommendation.Verdict.RECOMMENDED
                score += 22
                saved_inf = int(excess_idle * (float(prod.annual_rate or 28) / 100.0) / 4.0)
                reasons.append(
                    f"شما حدود {_fmt_toman(excess_idle)} پول خوابیده دارید؛ انتقال به این صندوق در ۳ ماه "
                    f"حدود {_fmt_toman(saved_inf)} از افت قدرت خرید تورمی را جبران می‌کند."
                )
            else:
                score += 5
                reasons.append(f"نرخ بازده تخمینی {prod.annual_rate}٪ متناسب با سطح ریسک شماست.")

        elif prod.kind == FinancialProduct.Kind.DEPOSIT:
            if excess_idle > 0:
                verdict = Recommendation.Verdict.RECOMMENDED
                score += 12
                reasons.append(
                    f"برای نگهداری امن {_fmt_toman(excess_idle)} مازاد نقدینگی با سود {prod.annual_rate}٪ مناسب است."
                )
            else:
                verdict = Recommendation.Verdict.CAUTION
                score -= 5
                reasons.append("فعلاً نقدینگی مازاد زیادی برای بلوکه کردن در سپرده ندارید.")

        elif prod.kind == FinancialProduct.Kind.INSURANCE:
            prem = prod.monthly_premium or 0
            if prem <= monthly_income * 0.05:
                verdict = Recommendation.Verdict.RECOMMENDED
                score += 16
                reasons.append(
                    f"حق بیمهٔ ماهانه ({_fmt_toman(prem)}) کمتر از ۵٪ درآمد شماست و در آزمون ضربهٔ زندگی "
                    "از افت شدید امتیاز آرامش جلوگیری می‌کند."
                )
            else:
                verdict = Recommendation.Verdict.CAUTION
                reasons.append(f"حق بیمهٔ {_fmt_toman(prem)} سهم قابل‌توجهی از بودجه ماهانه می‌گیرد.")

        rec = Recommendation.objects.create(
            user=user,
            product=prod,
            goal=goal,
            scenario=baseline,
            score=round(max(0.0, min(100.0, score)), 1),
            is_eligible=is_eligible,
            verdict=verdict,
            reasons=reasons,
            status=Recommendation.Status.NEW,
        )
        created_recs.append(rec)

    created_recs.sort(key=lambda r: r.score, reverse=True)
    return created_recs