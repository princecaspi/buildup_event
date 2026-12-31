import datetime
from decimal import Decimal
import re

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from ..models import (
    FinancialProduct,
    LifeEvent,
    LifeEventKind,
    Recommendation,
    Scenario,
    ScenarioAction,
    SimulationResult,
    User,
)
from ..services.alerts import refresh_user_alerts
from ..services.recommender import generate_recommendations
from ..services.simulator import (
    calculate_loan_installment,
    ensure_baseline_scenario,
    run_scenario_simulation,
)


class HamzadSimulationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_hamzad")
        cls.sara = User.objects.get(phone="09120000000")

    def test_own_data_weight_formula(self):
        """بررسی دقیق فرمول m/(m+3) در ماه‌های ۰، ۳ و ۹."""
        sc = ensure_baseline_scenario(self.sara)
        r0 = SimulationResult(scenario=sc, months_of_data=0)
        r3 = SimulationResult(scenario=sc, months_of_data=3)
        r9 = SimulationResult(scenario=sc, months_of_data=9)

        self.assertAlmostEqual(r0.own_data_weight, 0.0, places=4)
        self.assertAlmostEqual(r3.own_data_weight, 0.5, places=4)
        self.assertAlmostEqual(r9.own_data_weight, 0.75, places=4)

    def test_loan_installment_calculation(self):
        inst_zero = calculate_loan_installment(120_000_000, 0, 12)
        self.assertEqual(inst_zero, 10_000_000)

        inst_23 = calculate_loan_installment(1_000_000_000, 23, 24)
        self.assertGreater(inst_23, 50_000_000)

    def test_jalali_month_keys_and_inflation_mirror(self):
        sc = ensure_baseline_scenario(self.sara)
        res = run_scenario_simulation(sc, horizon_months=12, runs=150, save=True)

        self.assertEqual(len(res.monthly), 12)
        self.assertTrue(re.fullmatch(r"14\d{2}/\d{2}", res.monthly[0]["month"]))
        self.assertLessEqual(res.monthly[-1]["p10"], res.monthly[-1]["p50"])
        self.assertLessEqual(res.monthly[-1]["p50"], res.monthly[-1]["p90"])
        # در صورت مثبت بودن موجودی، قدرت خرید واقعی باید کمتر از عدد اسمی باشد
        if res.monthly[-1]["p50"] > 0:
            self.assertLess(res.monthly[-1]["real_p50"], res.monthly[-1]["p50"])

    def test_life_event_and_insurance_protection(self):
        """آزمون ضربهٔ ۳ ماه بیکاری بدون بیمه در برابر با بیمهٔ پوشش‌دهنده."""
        sc_no_ins = Scenario.objects.create(
            user=self.sara, title="ضربه بیکاری بدون بیمه", annual_inflation_rate=Decimal("35.00")
        )
        LifeEvent.objects.create(
            scenario=sc_no_ins,
            kind=LifeEventKind.JOB_LOSS,
            date=timezone.localdate() + datetime.timedelta(days=40),
            monthly_amount=-350_000_000,
            duration_months=3,
        )
        res_no_ins = run_scenario_simulation(sc_no_ins, horizon_months=12, runs=150, save=True)

        ins_prod = FinancialProduct.objects.filter(
            kind=FinancialProduct.Kind.INSURANCE, covered_events__contains=LifeEventKind.JOB_LOSS
        ).first()
        # اگر دیتابیس SQLite باشد contains روی JSON ممکن است فرق کند؛ جست‌وجوی ایمن در پایتون:
        if not ins_prod:
            ins_prod = next(
                (
                    p
                    for p in FinancialProduct.objects.filter(kind=FinancialProduct.Kind.INSURANCE)
                    if LifeEventKind.JOB_LOSS in (p.covered_events or [])
                ),
                None,
            )
        self.assertIsNotNone(ins_prod)

        sc_with_ins = Scenario.objects.create(
            user=self.sara, title="ضربه بیکاری با بیمه", annual_inflation_rate=Decimal("35.00")
        )
        ScenarioAction.objects.create(
            scenario=sc_with_ins,
            action_type=ScenarioAction.ActionType.INSURANCE,
            product=ins_prod,
            amount=ins_prod.monthly_premium,
            months=12,
        )
        LifeEvent.objects.create(
            scenario=sc_with_ins,
            kind=LifeEventKind.JOB_LOSS,
            date=timezone.localdate() + datetime.timedelta(days=40),
            monthly_amount=-350_000_000,
            duration_months=3,
        )
        res_with_ins = run_scenario_simulation(sc_with_ins, horizon_months=12, runs=150, save=True)

        self.assertGreater(res_with_ins.monthly[-1]["p50"], res_no_ins.monthly[-1]["p50"])
        self.assertTrue(res_with_ins.assumptions.get("insurance_saves"))

    def test_recommender_can_say_no(self):
        recs = generate_recommendations(self.sara)
        self.assertTrue(len(recs) >= 5)
        verdicts = {r.verdict for r in recs}
        # سارا هنوز صندوق اضطراری ۳ ماهه‌اش کامل نیست، پس حداقل یک صندوق پرریسک باید NOT_RECOMMENDED شود
        self.assertIn(Recommendation.Verdict.NOT_RECOMMENDED, verdicts)

    def test_refresh_alerts(self):
        count = refresh_user_alerts(self.sara)
        self.assertGreaterEqual(count, 0)