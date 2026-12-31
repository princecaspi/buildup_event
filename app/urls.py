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

    # --- گام ۷: جهان‌های موازی مالی، آینهٔ تورم و آزمون ضربهٔ زندگی ---
    path("scenarios/", views.scenario_compare_view, name="scenario_compare"),
    path("scenarios/create/", views.scenario_create_view, name="scenario_create"),
    path("scenarios/<int:pk>/", views.scenario_detail_view, name="scenario_detail"),
    path("scenarios/<int:pk>/edit/", views.scenario_edit_view, name="scenario_edit"),
    path("scenarios/<int:pk>/select/", views.scenario_select_view, name="scenario_select"),
    path("scenarios/<int:pk>/clone/", views.scenario_clone_view, name="scenario_clone"),
    path("scenarios/<int:pk>/delete/", views.scenario_delete_view, name="scenario_delete"),
    path("scenarios/<int:pk>/rerun/", views.scenario_rerun_view, name="scenario_rerun"),
    path("scenarios/<int:pk>/apply-budgets/", views.scenario_apply_budgets_view, name="scenario_apply_budgets"),

    path("scenarios/<int:scenario_pk>/actions/create/", views.scenario_action_create_view,
         name="scenario_action_create"),
    path("scenarios/<int:scenario_pk>/actions/<int:pk>/edit/", views.scenario_action_edit_view,
         name="scenario_action_edit"),
    path("scenarios/<int:scenario_pk>/actions/<int:pk>/delete/", views.scenario_action_delete_view,
         name="scenario_action_delete"),

    path("scenarios/<int:scenario_pk>/events/create/", views.scenario_event_create_view, name="scenario_event_create"),
    path("scenarios/<int:scenario_pk>/events/preset/", views.scenario_event_preset_view, name="scenario_event_preset"),
    path("scenarios/<int:scenario_pk>/events/<int:pk>/edit/", views.scenario_event_edit_view,
         name="scenario_event_edit"),
    path("scenarios/<int:scenario_pk>/events/<int:pk>/delete/", views.scenario_event_delete_view,
         name="scenario_event_delete"),
    path("scenarios/<int:scenario_pk>/add-insurance/<int:product_pk>/", views.scenario_add_insurance_view,
         name="scenario_add_insurance"),

    # --- گام ۸: پیشنهادهای هوشمند، کاتالوگ محصولات و خرید پیش از خرید + پارک ۴۸ ساعته ---
    path("recommendations/", views.recommendation_list_view, name="recommendation_list"),
    path("recommendations/refresh/", views.recommendation_refresh_view, name="recommendation_refresh"),
    path("recommendations/<int:pk>/to-scenario/", views.recommendation_to_scenario_view,
         name="recommendation_to_scenario"),
    path("recommendations/<int:pk>/status/", views.recommendation_status_view, name="recommendation_status"),

    path("products/", views.product_list_view, name="product_list"),
    path("products/create/", views.product_create_view, name="product_create"),
    path("products/<int:pk>/edit/", views.product_edit_view, name="product_edit"),
    path("products/<int:pk>/toggle/", views.product_toggle_active_view, name="product_toggle_active"),
    path("products/<int:pk>/delete/", views.product_delete_view, name="product_delete"),

    path("purchase-check/", views.purchase_check_view, name="purchase_check"),
    path("purchase-check/<int:pk>/park/", views.purchase_park_view, name="purchase_park"),
    path("purchase-check/<int:pk>/bought/", views.purchase_bought_view, name="purchase_bought"),
    path("purchase-check/<int:pk>/skip/", views.purchase_skip_view, name="purchase_skip"),
    path("purchase-check/<int:pk>/edit/", views.purchase_edit_view, name="purchase_edit"),
    path("purchase-check/<int:pk>/delete/", views.purchase_delete_view, name="purchase_delete"),

    # --- گام ۹: مرکز هشدارها و کارنامهٔ دقت همزاد ---
    path("alerts/", views.alert_list_view, name="alert_list"),
    path("alerts/refresh/", views.alert_refresh_view, name="alert_refresh"),
    path("alerts/<int:pk>/read/", views.alert_mark_read_view, name="alert_mark_read"),
    path("alerts/read-all/", views.alert_mark_all_read_view, name="alert_mark_all_read"),
    path("alerts/<int:pk>/delete/", views.alert_delete_view, name="alert_delete"),

    path("accuracy/", views.audit_list_view, name="audit_list"),
    path("accuracy/generate/", views.audit_generate_view, name="audit_generate"),
    path("accuracy/create/", views.audit_create_view, name="audit_create"),
    path("accuracy/<int:pk>/edit/", views.audit_edit_view, name="audit_edit"),
    path("accuracy/<int:pk>/delete/", views.audit_delete_view, name="audit_delete"),
]