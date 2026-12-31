from collections import defaultdict
import datetime
from statistics import mean, stdev

from django.utils import timezone
import jdatetime

from ..models import (
    Direction,
    FinancialProfile,
    PeerProfile,
    Transaction,
    add_jalali_months,
    aware_start_of_day,
)


def calculate_user_data_months(user) -> int:
    """تعداد ماه‌های جلالی متمایز که کاربر در آن‌ها حداقل ۳ تراکنش واقعی داشته است."""
    tx_dates = (
        Transaction.objects.for_user(user)
        .real_flow()
        .values_list("occurred_at", flat=True)
    )
    month_counts = defaultdict(int)
    for dt in tx_dates:
        local_d = timezone.localtime(dt).date() if timezone.is_aware(dt) else dt.date()
        jd = jdatetime.date.fromgregorian(date=local_d)
        month_counts[(jd.year, jd.month)] += 1

    return sum(1 for count in month_counts.values() if count >= 3)


def _user_age(user) -> int | None:
    if not getattr(user, "birth_date", None):
        return None
    today = timezone.localdate()
    return today.year - user.birth_date.year - (
        (today.month, today.day) < (user.birth_date.month, user.birth_date.day)
    )


def find_similar_peers(user, limit: int = 10) -> list[PeerProfile]:
    """رتبه‌بندی پروفایل‌های افراد مشابه بر اساس فاصلهٔ وزنی درآمد، مسکن، سطح شهر، خانواده و سن."""
    profile, _ = FinancialProfile.objects.get_or_create(user=user)
    peers = list(PeerProfile.objects.all())
    if not peers:
        return []

    user_income = profile.monthly_income or 300_000_000  # پیش‌فرض ۳۰ میلیون تومان (ریال)
    user_family = 1 + (1 if profile.marital_status == FinancialProfile.Marital.MARRIED else 0) + (profile.dependents or 0)
    age = _user_age(user)

    scored = []
    for p in peers:
        # فاصلهٔ نسبی درآمد (مهم‌ترین وزن)
        inc_diff = abs(p.monthly_income - user_income) / max(user_income, p.monthly_income, 1)
        dist = inc_diff * 4.0

        if profile.housing and p.housing and profile.housing != p.housing:
            dist += 1.5
        if profile.city_tier and p.city_tier and profile.city_tier != p.city_tier:
            dist += 1.0
        if profile.employment and p.employment and profile.employment != p.employment:
            dist += 0.8

        dist += abs((p.family_size or 1) - user_family) * 0.6

        if age is not None and p.age:
            dist += min(abs(p.age - age) / 15.0, 1.5) * 0.5

        scored.append((dist, p))

    scored.sort(key=lambda item: item[0])
    return [p for _, p in scored[:limit]]


def estimate_category_distributions(user) -> tuple[dict, int, int]:
    """
    ترکیب توزیع خرج ماهانهٔ کاربر با افراد مشابه با فرمول w = m / (m + 3).
    - ماه ۰: ۰٪ کاربر، ۱۰۰٪ افراد مشابه
    - ماه ۳: ۵۰٪ کاربر، ۵۰٪ افراد مشابه
    - ماه ۹: ۷۵٪ کاربر، ۲۵٪ افراد مشابه

    خروجی: (category_stats_dict, months_of_data, peer_sample_size)
    که هر کلید slug دسته و مقدارش {"mean": int, "std": int} به ریال است.
    """
    months_of_data = calculate_user_data_months(user)
    w = months_of_data / (months_of_data + 3)

    # ۱. استخراج آمار ماهانهٔ کاربر از ۱۲ ماه جلالی اخیر (بدون اقساط و اجارهٔ ثابت که جداگانه مدل می‌شوند)
    today = timezone.localdate()
    start_12m = add_jalali_months(today, -12)
    txs = (
        Transaction.objects.for_user(user)
        .real_flow()
        .filter(
            direction=Direction.OUT,
            occurred_at__gte=aware_start_of_day(start_12m),
            category__isnull=False,
        )
        .select_related("category")
    )

    user_monthly = defaultdict(lambda: defaultdict(int))
    all_user_months = set()
    for tx in txs:
        local_d = timezone.localtime(tx.occurred_at).date()
        jd = jdatetime.date.fromgregorian(date=local_d)
        ym = (jd.year, jd.month)
        all_user_months.add(ym)
        user_monthly[tx.category.slug][ym] += tx.amount

    user_stats = {}
    num_m = max(len(all_user_months), 1)
    for slug, month_map in user_monthly.items():
        values = [month_map.get(ym, 0) for ym in all_user_months]
        avg = int(mean(values)) if values else 0
        sd = int(stdev(values)) if len(values) >= 2 else int(avg * 0.2)
        user_stats[slug] = {"mean": avg, "std": max(sd, int(avg * 0.1))}

    # ۲. استخراج آمار افراد مشابه
    peers = find_similar_peers(user, limit=10)
    peer_sample_size = len(peers)
    peer_means = defaultdict(list)
    peer_stds = defaultdict(list)
    for p in peers:
        for slug, st in (p.category_stats or {}).items():
            if isinstance(st, dict):
                peer_means[slug].append(int(st.get("mean", 0)))
                peer_stds[slug].append(int(st.get("std", 0)))

    peer_stats = {}
    for slug, means_list in peer_means.items():
        p_mean = int(mean(means_list)) if means_list else 0
        p_std = int(mean(peer_stds[slug])) if peer_stds[slug] else int(p_mean * 0.2)
        peer_stats[slug] = {"mean": p_mean, "std": max(p_std, int(p_mean * 0.1))}

    # ۳. ترکیب وزنی
    all_slugs = set(user_stats.keys()) | set(peer_stats.keys())
    combined = {}
    for slug in all_slugs:
        u = user_stats.get(slug)
        p = peer_stats.get(slug)
        if u and p:
            c_mean = int(w * u["mean"] + (1 - w) * p["mean"])
            c_std = int(w * u["std"] + (1 - w) * p["std"])
        elif u:
            # اگر فقط کاربر این دسته را دارد، با وزن خود کاربر + حداقل کف منطقی
            eff_w = max(w, 0.5)
            c_mean = int(eff_w * u["mean"])
            c_std = int(eff_w * u["std"])
        else:
            c_mean = int((1 - w) * p["mean"])
            c_std = int((1 - w) * p["std"])

        if c_mean > 0:
            combined[slug] = {"mean": c_mean, "std": max(c_std, int(c_mean * 0.1))}

    return combined, months_of_data, peer_sample_size