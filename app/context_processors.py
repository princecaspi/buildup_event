from .models import Alert, Transaction


def hamzad_globals(request):
    """تزریق شمارندهٔ هشدارهای خوانده‌نشده و تراکنش‌های نیازمند تأیید به همهٔ قالب‌ها."""
    if not getattr(request, "user", None) or not request.user.is_authenticated:
        return {
            "unread_alerts_count": 0,
            "pending_review_count": 0,
        }

    return {
        "unread_alerts_count": Alert.objects.filter(user=request.user, is_read=False).count(),
        "pending_review_count": Transaction.objects.for_user(request.user).pending_review().count(),
    }