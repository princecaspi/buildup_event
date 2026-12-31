import datetime

from django import template
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
import jdatetime

from ..models import WeatherState

register = template.Library()


@register.filter(name="jdate")
def jdate(value, fmt: str = "%Y/%m/%d") -> str:
    """تبدیل date یا datetime میلادی (با وقت محلی تهران) به تاریخ جلالی."""
    if not value:
        return "—"
    if isinstance(value, datetime.datetime):
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return jdatetime.datetime.fromgregorian(datetime=value).strftime(fmt)
    if isinstance(value, datetime.date):
        return jdatetime.date.fromgregorian(date=value).strftime(fmt)
    return str(value)


@register.filter(name="jdatetime")
def jdatetime_filter(value, fmt: str = "%Y/%m/%d - %H:%M") -> str:
    """تبدیل datetime میلادی به تاریخ و ساعت جلالی با وقت محلی."""
    if not value:
        return "—"
    if isinstance(value, datetime.datetime):
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return jdatetime.datetime.fromgregorian(datetime=value).strftime(fmt)
    if isinstance(value, datetime.date):
        return jdatetime.date.fromgregorian(date=value).strftime("%Y/%m/%d")
    return str(value)


@register.filter(name="toman_num")
def toman_num(rial_val) -> str:
    """تبدیل ریال به عدد تومانی فرمت‌شده با کاما (بدون واژه تومان)."""
    if rial_val is None or rial_val == "":
        return "0"
    try:
        toman_val = int(round(int(rial_val) / 10))
    except (ValueError, TypeError):
        return str(rial_val)
    return f"{toman_val:,}"


@register.filter(name="toman")
def toman(rial_val) -> str:
    """تبدیل ریال به نمایش خوانای تومان با پشتیبانی از عدد منفی."""
    if rial_val is None or rial_val == "":
        return "0 تومان"
    try:
        toman_val = int(round(int(rial_val) / 10))
    except (ValueError, TypeError):
        return str(rial_val)
    if toman_val < 0:
        return f"−{abs(toman_val):,} تومان"
    return f"{toman_val:,} تومان"


@register.filter(name="weather_meta")
def weather_meta(state: str) -> dict:
    """عنوان فارسی، کلاس رنگ بوت‌استرپ، آیکون و توضیح وضعیت هواشناسی مالی."""
    mapping = {
        WeatherState.SUNNY: {
            "label": "آفتابی",
            "badge_class": "bg-success-subtle text-success border border-success-subtle",
            "text_class": "text-success",
            "icon": "bi-sun-fill",
            "desc": "جریان نقدی ۳۰ روز آینده پایدار و بدون تنش است.",
        },
        WeatherState.CLOUDY: {
            "label": "ابری",
            "badge_class": "bg-warning-subtle text-warning border border-warning-subtle",
            "text_class": "text-warning",
            "icon": "bi-cloud-sun-fill",
            "desc": "حاشیهٔ امن موجودی کم می‌شود؛ هزینه‌های غیرضروری را کنترل کنید.",
        },
        WeatherState.STORMY: {
            "label": "طوفانی",
            "badge_class": "bg-danger-subtle text-danger border border-danger-subtle",
            "text_class": "text-danger",
            "icon": "bi-cloud-lightning-rain-fill",
            "desc": "احتمال کسری نقدینگی یا برخورد سررسیدها در ۳۰ روز آینده وجود دارد.",
        },
    }
    return mapping.get(state, mapping[WeatherState.SUNNY])


@register.filter(name="calm_color")
def calm_color(score) -> str:
    """کلاس رنگی بوت‌استرپ برای امتیاز آرامش (۰ تا ۱۰۰)."""
    try:
        val = int(score)
    except (ValueError, TypeError):
        return "secondary"
    if val >= 70:
        return "success"
    if val >= 40:
        return "warning"
    return "danger"


@register.simple_tag(takes_context=True)
def nav_url(context, url_name: str) -> str:
    """برگرداندن آدرس امن؛ اگر آدرس گام‌های بعدی هنوز ساخته نشده باشد '#' برمی‌گرداند."""
    try:
        return reverse(url_name)
    except NoReverseMatch:
        return "#"


@register.simple_tag(takes_context=True)
def nav_active(context, *url_names: str) -> str:
    """برگرداندن کلاس 'active' در صورت تطابق آدرس فعلی با یکی از نام‌های داده‌شده."""
    request = context.get("request")
    if not request or not getattr(request, "resolver_match", None):
        return ""
    match = request.resolver_match
    full_name = f"{match.namespace}:{match.url_name}" if match.namespace else match.url_name
    return "active" if full_name in url_names or match.url_name in url_names else ""