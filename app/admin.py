from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
import jdatetime
from jalali_date.admin import ModelAdminJalaliMixin, TabularInlineJalaliMixin

from .models import (
    Alert,
    BankAccount,
    Budget,
    Category,
    Consent,
    FinancialProduct,
    FinancialProfile,
    ForecastAudit,
    Goal,
    LifeEvent,
    MerchantRule,
    OTP,
    PeerProfile,
    PurchaseCheck,
    RawRecord,
    Recommendation,
    RecurringItem,
    Scenario,
    ScenarioAction,
    SimulationResult,
    Transaction,
    User,
    aware_start_of_day,
    jalali_year_range,
    to_jalali_str,
)


def fmt_toman(rial_val) -> str:
    if rial_val is None:
        return "—"
    return f"{int(round(rial_val / 10)):,} ت"


class JalaliYearFilter(admin.SimpleListFilter):
    title = "سال جلالی"
    parameter_name = "jyear"

    def lookups(self, request, model_admin):
        current_year = jdatetime.date.today().year
        return [(str(y), str(y)) for y in range(current_year, current_year - 6, -1)]

    def queryset(self, request, queryset):
        if self.value():
            start, end = jalali_year_range(int(self.value()))
            return queryset.filter(
                occurred_at__gte=aware_start_of_day(start),
                occurred_at__lt=aware_start_of_day(end),
            )
        return queryset


@admin.register(User)
class UserAdmin(ModelAdminJalaliMixin, BaseUserAdmin):
    list_display = ("phone", "first_name", "last_name", "city", "is_staff", "is_active", "get_joined_j")
    list_filter = ("is_staff", "is_active", "gender", "province")
    search_fields = ("phone", "first_name", "last_name", "national_code", "email")
    ordering = ("-date_joined",)
    readonly_fields = ("last_login", "date_joined")

    fieldsets = (
        ("اطلاعات ورود", {"fields": ("phone", "password")}),
        (
            "مشخصات هویتی",
            {
                "fields": (
                    "first_name",
                    "last_name",
                    "email",
                    "national_code",
                    "birth_date",
                    "gender",
                    "education",
                    "field_of_study",
                    "job",
                )
            },
        ),
        ("نشانی", {"fields": ("province", "city", "postal_code", "address")}),
        (
            "دسترسی‌ها",
            {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")},
        ),
        ("تاریخ‌ها", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("phone", "first_name", "last_name", "password1", "password2", "is_staff"),
            },
        ),
    )

    @admin.display(description="تاریخ عضویت", ordering="date_joined")
    def get_joined_j(self, obj):
        return to_jalali_str(obj.date_joined, "%Y/%m/%d %H:%M")


@admin.register(OTP)
class OTPAdmin(ModelAdminJalaliMixin, admin.ModelAdmin):
    list_display = ("phone", "purpose", "attempts", "get_created_j", "get_expires_j")
    list_filter = ("purpose",)
    search_fields = ("phone",)
    readonly_fields = ("code_hash", "created_at")

    @admin.display(description="ایجاد", ordering="created_at")
    def get_created_j(self, obj):
        return to_jalali_str(obj.created_at, "%Y/%m/%d %H:%M")

    @admin.display(description="انقضا")
    def get_expires_j(self, obj):
        exp = getattr(obj, "expires_at", None)
        return to_jalali_str(exp, "%Y/%m/%d %H:%M") if exp else "—"


@admin.register(FinancialProfile)
class FinancialProfileAdmin(ModelAdminJalaliMixin, admin.ModelAdmin):
    list_display = (
        "user",
        "marital_status",
        "housing",
        "city_tier",
        "employment",
        "get_income",
        "risk_level",
        "onboarding_completed",
    )
    list_filter = ("marital_status", "housing", "city_tier", "employment", "risk_level", "onboarding_completed")
    search_fields = ("user__phone", "user__first_name", "user__last_name")
    raw_id_fields = ("user",)

    @admin.display(description="درآمد ماهانه", ordering="monthly_income")
    def get_income(self, obj):
        return fmt_toman(obj.monthly_income)


@admin.register(Consent)
class ConsentAdmin(ModelAdminJalaliMixin, admin.ModelAdmin):
    list_display = ("user", "kind", "is_active", "get_granted_j", "get_revoked_j")
    list_filter = ("kind",)
    search_fields = ("user__phone",)
    raw_id_fields = ("user",)

    @admin.display(description="اعطا", ordering="granted_at")
    def get_granted_j(self, obj):
        return to_jalali_str(obj.granted_at, "%Y/%m/%d %H:%M")

    @admin.display(description="لغو", ordering="revoked_at")
    def get_revoked_j(self, obj):
        return to_jalali_str(obj.revoked_at, "%Y/%m/%d %H:%M") or "فعال"


@admin.register(BankAccount)
class BankAccountAdmin(ModelAdminJalaliMixin, admin.ModelAdmin):
    list_display = ("title", "user", "bank_name", "kind", "source", "status", "get_balance", "include_in_idle_cash")
    list_filter = ("kind", "source", "status", "include_in_idle_cash")
    search_fields = ("title", "bank_name", "last4", "user__phone")
    raw_id_fields = ("user",)

    @admin.display(description="موجودی", ordering="balance")
    def get_balance(self, obj):
        return fmt_toman(obj.balance)


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "parent", "direction", "is_essential", "icon")
    list_filter = ("direction", "is_essential")
    search_fields = ("name", "slug")


@admin.register(MerchantRule)
class MerchantRuleAdmin(ModelAdminJalaliMixin, admin.ModelAdmin):
    list_display = ("keyword", "direction", "category", "user", "hit_count")
    list_filter = ("direction", "category")
    search_fields = ("keyword", "user__phone")
    raw_id_fields = ("user",)


@admin.register(RecurringItem)
class RecurringItemAdmin(ModelAdminJalaliMixin, admin.ModelAdmin):
    list_display = (
        "title",
        "user",
        "kind",
        "direction",
        "get_amount",
        "due_day",
        "get_next_due_j",
        "confirmed",
        "is_active",
    )
    list_filter = ("kind", "direction", "confirmed", "is_active", "detected_automatically")
    search_fields = ("title", "user__phone")
    raw_id_fields = ("user", "account")

    @admin.display(description="مبلغ", ordering="amount")
    def get_amount(self, obj):
        return fmt_toman(obj.amount)

    @admin.display(description="سررسید بعدی", ordering="next_due")
    def get_next_due_j(self, obj):
        return to_jalali_str(obj.next_due)


@admin.register(Budget)
class BudgetAdmin(ModelAdminJalaliMixin, admin.ModelAdmin):
    list_display = ("user", "category", "get_limit", "alert_threshold_pct")
    list_filter = ("category",)
    search_fields = ("user__phone", "category__name")
    raw_id_fields = ("user",)

    @admin.display(description="سقف ماهانه", ordering="monthly_limit")
    def get_limit(self, obj):
        return fmt_toman(obj.monthly_limit)


@admin.register(Goal)
class GoalAdmin(ModelAdminJalaliMixin, admin.ModelAdmin):
    list_display = (
        "title",
        "user",
        "kind",
        "get_target",
        "get_saved",
        "progress_pct",
        "get_target_date_j",
        "priority",
        "status",
    )
    list_filter = ("kind", "status")
    search_fields = ("title", "user__phone")
    raw_id_fields = ("user",)

    @admin.display(description="مبلغ هدف", ordering="target_amount")
    def get_target(self, obj):
        return fmt_toman(obj.target_amount)

    @admin.display(description="پس‌انداز فعلی", ordering="saved_amount")
    def get_saved(self, obj):
        return fmt_toman(obj.saved_amount)

    @admin.display(description="تاریخ هدف", ordering="target_date")
    def get_target_date_j(self, obj):
        return to_jalali_str(obj.target_date) or "—"


@admin.register(Transaction)
class TransactionAdmin(ModelAdminJalaliMixin, admin.ModelAdmin):
    list_display = (
        "get_occurred_j",
        "account",
        "direction",
        "get_amount",
        "category",
        "merchant",
        "source",
        "categorized_by",
        "needs_review",
        "is_internal_transfer",
    )
    list_filter = (
        JalaliYearFilter,
        "direction",
        "source",
        "categorized_by",
        "needs_review",
        "is_internal_transfer",
        "category",
    )
    search_fields = ("merchant", "description", "note", "account__user__phone")
    raw_id_fields = ("account", "transfer_pair", "recurring_item")

    @admin.display(description="زمان", ordering="occurred_at")
    def get_occurred_j(self, obj):
        return to_jalali_str(obj.occurred_at, "%Y/%m/%d %H:%M")

    @admin.display(description="مبلغ", ordering="amount")
    def get_amount(self, obj):
        return fmt_toman(obj.amount)


@admin.register(RawRecord)
class RawRecordAdmin(ModelAdminJalaliMixin, admin.ModelAdmin):
    list_display = ("account", "source", "status", "external_id", "transaction", "get_created_j")
    list_filter = ("source", "status")
    search_fields = ("raw_text", "external_id", "fingerprint", "account__user__phone")
    raw_id_fields = ("account", "transaction")
    readonly_fields = ("fingerprint", "created_at")

    @admin.display(description="زمان ثبت", ordering="created_at")
    def get_created_j(self, obj):
        return to_jalali_str(obj.created_at, "%Y/%m/%d %H:%M")


@admin.register(FinancialProduct)
class FinancialProductAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "kind",
        "provider",
        "annual_rate",
        "waiting_months",
        "risk_level",
        "is_sponsored",
        "is_active",
    )
    list_filter = ("kind", "risk_level", "is_sponsored", "is_sample", "is_active")
    search_fields = ("name", "provider")


@admin.register(PeerProfile)
class PeerProfileAdmin(admin.ModelAdmin):
    list_display = ("persona", "age", "family_size", "housing", "city_tier", "employment", "get_income", "is_synthetic")
    list_filter = ("housing", "city_tier", "employment", "marital_status", "is_synthetic")
    search_fields = ("persona",)

    @admin.display(description="درآمد ماهانه", ordering="monthly_income")
    def get_income(self, obj):
        return fmt_toman(obj.monthly_income)


class ScenarioActionInline(TabularInlineJalaliMixin, admin.TabularInline):
    model = ScenarioAction
    extra = 0


class LifeEventInline(TabularInlineJalaliMixin, admin.TabularInline):
    model = LifeEvent
    extra = 0


@admin.register(Scenario)
class ScenarioAdmin(ModelAdminJalaliMixin, admin.ModelAdmin):
    list_display = ("title", "user", "goal", "is_baseline", "is_selected", "annual_inflation_rate", "get_created_j")
    list_filter = ("is_baseline", "is_selected")
    search_fields = ("title", "user__phone")
    raw_id_fields = ("user", "goal")
    inlines = (ScenarioActionInline, LifeEventInline)

    @admin.display(description="ایجاد", ordering="created_at")
    def get_created_j(self, obj):
        return to_jalali_str(obj.created_at, "%Y/%m/%d")


@admin.register(ScenarioAction)
class ScenarioActionAdmin(admin.ModelAdmin):
    list_display = ("scenario", "action_type", "product", "get_amount", "months", "start_after_months")
    list_filter = ("action_type",)
    raw_id_fields = ("scenario", "product")

    @admin.display(description="مبلغ", ordering="amount")
    def get_amount(self, obj):
        return fmt_toman(obj.amount)


@admin.register(LifeEvent)
class LifeEventAdmin(ModelAdminJalaliMixin, admin.ModelAdmin):
    list_display = ("scenario", "kind", "get_date_j", "one_time_amount", "monthly_amount", "duration_months")
    list_filter = ("kind",)
    raw_id_fields = ("scenario",)

    @admin.display(description="تاریخ", ordering="date")
    def get_date_j(self, obj):
        return to_jalali_str(obj.date)


@admin.register(SimulationResult)
class SimulationResultAdmin(ModelAdminJalaliMixin, admin.ModelAdmin):
    list_display = (
        "scenario",
        "horizon_months",
        "weather_30d",
        "calm_score",
        "shortfall_probability",
        "months_of_data",
        "get_created_j",
    )
    list_filter = ("weather_30d", "horizon_months")
    raw_id_fields = ("scenario",)

    @admin.display(description="زمان اجرا", ordering="created_at")
    def get_created_j(self, obj):
        return to_jalali_str(obj.created_at, "%Y/%m/%d %H:%M")


@admin.register(Recommendation)
class RecommendationAdmin(ModelAdminJalaliMixin, admin.ModelAdmin):
    list_display = ("product", "user", "verdict", "is_eligible", "score", "status", "get_created_j")
    list_filter = ("verdict", "is_eligible", "status")
    search_fields = ("product__name", "user__phone")
    raw_id_fields = ("user", "product", "goal", "scenario")

    @admin.display(description="تاریخ", ordering="created_at")
    def get_created_j(self, obj):
        return to_jalali_str(obj.created_at, "%Y/%m/%d")


@admin.register(PurchaseCheck)
class PurchaseCheckAdmin(ModelAdminJalaliMixin, admin.ModelAdmin):
    list_display = (
        "title",
        "user",
        "get_amount",
        "installment_months",
        "verdict",
        "status",
        "goal_delay_days",
        "get_created_j",
    )
    list_filter = ("verdict", "status")
    search_fields = ("title", "user__phone")
    raw_id_fields = ("user", "impacted_goal")

    @admin.display(description="مبلغ", ordering="amount")
    def get_amount(self, obj):
        return fmt_toman(obj.amount)

    @admin.display(description="زمان", ordering="created_at")
    def get_created_j(self, obj):
        return to_jalali_str(obj.created_at, "%Y/%m/%d %H:%M")


@admin.register(Alert)
class AlertAdmin(ModelAdminJalaliMixin, admin.ModelAdmin):
    list_display = ("title", "user", "kind", "severity", "is_read", "get_created_j")
    list_filter = ("kind", "severity", "is_read")
    search_fields = ("title", "body", "user__phone")
    raw_id_fields = ("user",)

    @admin.display(description="زمان", ordering="created_at")
    def get_created_j(self, obj):
        return to_jalali_str(obj.created_at, "%Y/%m/%d %H:%M")


@admin.register(ForecastAudit)
class ForecastAuditAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "jalali_year",
        "jalali_month",
        "get_p50",
        "get_actual",
        "in_confidence_band",
        "drift_reason",
    )
    list_filter = ("jalali_year", "in_confidence_band")
    search_fields = ("user__phone", "drift_reason")
    raw_id_fields = ("user", "scenario")

    @admin.display(description="پیش‌بینی میانه", ordering="predicted_p50")
    def get_p50(self, obj):
        return fmt_toman(obj.predicted_p50)

    @admin.display(description="واقعیت", ordering="actual_balance")
    def get_actual(self, obj):
        return fmt_toman(obj.actual_balance)