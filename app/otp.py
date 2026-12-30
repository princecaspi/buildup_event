import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db.models import F
from django.utils import timezone

from .models import OTP

LIFETIME = timedelta(minutes=2)
COOLDOWN = timedelta(seconds=60)
MAX_ATTEMPTS = 5


def send_otp(request, phone, purpose):
    """کد جدید می‌سازد؛ False یعنی هنوز زمان ارسال مجدد نرسیده."""
    last = OTP.objects.filter(phone=phone, purpose=purpose).order_by("-created_at").first()
    if last and timezone.now() - last.created_at < COOLDOWN:
        return False
    code = f"{secrets.randbelow(900000) + 100000}"
    OTP.objects.filter(phone=phone, purpose=purpose).delete()
    OTP.objects.create(phone=phone, purpose=purpose, code_hash=make_password(code))
    if settings.DEBUG:  # فقط برای تست
        request.session["debug_code"] = code
    else:
        raise NotImplementedError("اینجا سرویس پیامک را وصل کنید")
    return True


def verify_otp(phone, purpose, code):
    otp = OTP.objects.filter(phone=phone, purpose=purpose).first()
    if not otp or timezone.now() - otp.created_at > LIFETIME or otp.attempts >= MAX_ATTEMPTS:
        return False
    OTP.objects.filter(pk=otp.pk).update(attempts=F("attempts") + 1)
    if not check_password(code, otp.code_hash):
        return False
    otp.delete()
    return True
