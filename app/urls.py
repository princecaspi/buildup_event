from django.urls import path

from . import views

app_name = "accounts"

urlpatterns = [
    # فرود و دمو
    path("", views.landing_view, name="landing"),
    path("demo/sara/", views.demo_sara_login_view, name="demo_sara_login"),

    # احراز هویت فعلی شما
    path("start/", views.start, name="start"),
    path("password/", views.password, name="password"),
    path("otp/", views.request_otp, name="request_otp"),
    path("verify/", views.verify, name="verify"),
    path("register/", views.register, name="register"),
    path("reset/", views.reset, name="reset"),
    path("change-password/", views.change_password, name="change_password"),
    path("logout/", views.sign_out, name="sign_out"),

    # ویزارد شروع کار
    path("onboarding/step/<int:step>/", views.onboarding_step_view, name="onboarding_step"),

    # پروفایل و رضایت‌ها
    path("profile/", views.profile, name="profile"),
    path("profile/financial/", views.financial_profile_view, name="financial_profile"),
    path("profile/consents/", views.consents_view, name="consents"),
    path("profile/consents/grant/<str:kind>/", views.consent_grant_view, name="consent_grant"),
    path("profile/consents/<int:pk>/revoke/", views.consent_revoke_view, name="consent_revoke"),

    # داشبورد (نسخه کامل در گام ۹ جایگزین می‌شود)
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
]