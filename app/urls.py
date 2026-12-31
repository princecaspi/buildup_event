from django.urls import path

from . import views

app_name = "accounts"

urlpatterns = [
    # --- فرود و دمو ---
    path("", views.landing_view, name="landing"),
    path("demo/sara/", views.demo_sara_login_view, name="demo_sara_login"),
    path("demo/sara/reset/", views.demo_sara_reset_view, name="demo_sara_reset"),

    # --- احراز هویت ---
    path("start/", views.start, name="start"),
    path("password/", views.password, name="password"),
    path("otp/", views.request_otp, name="request_otp"),
    path("verify/", views.verify, name="verify"),
    path("register/", views.register, name="register"),
    path("reset/", views.reset, name="reset"),
    path("change-password/", views.change_password, name="change_password"),
    path("logout/", views.sign_out, name="sign_out"),

    # --- گام ۲: ویزارد شروع کار، پروفایل مالی و رضایت‌ها ---
    path("onboarding/step/<int:step>/", views.onboarding_step_view, name="onboarding_step"),
    path("profile/", views.profile, name="profile"),
    path("profile/financial/", views.financial_profile_view, name="financial_profile"),
    path("profile/consents/", views.consents_view, name="consents"),
    path("profile/consents/grant/<str:kind>/", views.consent_grant_view, name="consent_grant"),
    path("profile/consents/<int:pk>/revoke/", views.consent_revoke_view, name="consent_revoke"),

    # --- گام ۹: داشبورد صبحگاهی ---
    path("dashboard/", views.dashboard_view, name="dashboard"),

    # --- گام ۳: حساب‌ها، دسته‌بندی‌ها و قوانین پذیرنده ---
    path("accounts/", views.account_list_view, name="account_list"),
    path("accounts/create/", views.account_create_view, name="account_create"),
    path("accounts/<int:pk>/edit/", views.account_edit_view, name="account_edit"),
    path("accounts/<int:pk>/toggle/", views.account_toggle_status_view, name="account_toggle_status"),
    path("accounts/<int:pk>/adjust-balance/", views.account_adjust_balance_view, name="account_adjust_balance"),
    path("accounts/<int:pk>/delete/", views.account_delete_view, name="account_delete"),

    path("categories/", views.category_list_view, name="category_list"),
    path("categories/create/", views.category_create_view, name="category_create"),
    path("categories/<int:pk>/edit/", views.category_edit_view, name="category_edit"),
    path("categories/<int:pk>/delete/", views.category_delete_view, name="category_delete"),

    path("rules/", views.rule_list_view, name="rule_list"),
    path("rules/create/", views.rule_create_view, name="rule_create"),
    path("rules/<int:pk>/edit/", views.rule_edit_view, name="rule_edit"),
    path("rules/<int:pk>/delete/", views.rule_delete_view, name="rule_delete"),
    path("rules/test/", views.rule_test_api_view, name="rule_test_api"),

    # --- گام ۴: تراکنش‌ها، صف «برای چه بود؟» و مرکز ورود داده ---
    path("transactions/", views.transaction_list_view, name="transaction_list"),
    path("transactions/create/", views.transaction_create_view, name="transaction_create"),
    path("transactions/<int:pk>/edit/", views.transaction_edit_view, name="transaction_edit"),
    path("transactions/<int:pk>/delete/", views.transaction_delete_view, name="transaction_delete"),
    path("transactions/<int:pk>/toggle-transfer/", views.transaction_toggle_transfer_view, name="transaction_toggle_transfer"),

    path("transactions/review/", views.transaction_review_list_view, name="transaction_review"),
    path("transactions/review/<int:pk>/resolve/", views.transaction_review_resolve_view, name="transaction_review_resolve"),

    path("import/", views.import_center_view, name="import_center"),
    path("import/sms/", views.import_sms_view, name="import_sms"),
    path("import/bank-api/<int:account_id>/", views.import_bank_api_view, name="import_bank_api"),
    path("import/csv/", views.import_csv_view, name="import_csv"),
    path("import/csv/sample/", views.import_sample_csv_view, name="import_sample_csv"),
    path("import/raw/<int:pk>/retry/", views.raw_record_retry_view, name="raw_record_retry"),
    path("import/raw/<int:pk>/ignore/", views.raw_record_ignore_view, name="raw_record_ignore"),
    path("import/raw/<int:pk>/delete/", views.raw_record_delete_view, name="raw_record_delete"),

    # --- گام ۵: اقساط و تعهدات، بودجهٔ ماه جلالی و هدف‌های مالی ---
    path("planning/recurring/", views.recurring_list_view, name="recurring_list"),
    path("planning/recurring/create/", views.recurring_create_view, name="recurring_create"),
    path("planning/recurring/<int:pk>/edit/", views.recurring_edit_view, name="recurring_edit"),
    path("planning/recurring/<int:pk>/confirm/", views.recurring_confirm_view, name="recurring_confirm"),
    path("planning/recurring/<int:pk>/toggle/", views.recurring_toggle_view, name="recurring_toggle"),
    path("planning/recurring/<int:pk>/mark-paid/", views.recurring_mark_paid_view, name="recurring_mark_paid"),
    path("planning/recurring/<int:pk>/delete/", views.recurring_delete_view, name="recurring_delete"),
    path("planning/recurring/scan/", views.recurring_scan_view, name="recurring_scan"),

    path("planning/budgets/", views.budget_list_view, name="budget_list"),
    path("planning/budgets/create/", views.budget_create_view, name="budget_create"),
    path("planning/budgets/<int:pk>/edit/", views.budget_edit_view, name="budget_edit"),
    path("planning/budgets/<int:pk>/delete/", views.budget_delete_view, name="budget_delete"),

    path("planning/goals/", views.goal_list_view, name="goal_list"),
    path("planning/goals/create/", views.goal_create_view, name="goal_create"),
    path("planning/goals/<int:pk>/edit/", views.goal_edit_view, name="goal_edit"),
    path("planning/goals/<int:pk>/contribute/", views.goal_contribute_view, name="goal_contribute"),
    path("planning/goals/<int:pk>/reorder/", views.goal_reorder_view, name="goal_reorder"),
    path("planning/goals/<int:pk>/status/", views.goal_status_view, name="goal_status"),
    path("planning/goals/<int:pk>/delete/", views.goal_delete_view, name="goal_delete"),
]