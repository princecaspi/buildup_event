from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.core.validators import RegexValidator
from django.db import models
from django.utils import timezone


class UserManager(BaseUserManager):
    def create_user(self, phone, password=None, **extra):
        user = self.model(phone=phone, **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, phone, password=None, **extra):
        extra.update(is_staff=True, is_superuser=True)
        return self.create_user(phone, password, **extra)


def digits10(label):
    return RegexValidator(r"^\d{10}$", f"{label} باید ۱۰ رقم باشد.")


class User(AbstractBaseUser, PermissionsMixin):
    GENDERS = [("m", "مرد"), ("f", "زن")]


    phone = models.CharField("شماره موبایل", max_length=11, unique=True)
    first_name = models.CharField("نام", max_length=50)
    last_name = models.CharField("نام خانوادگی", max_length=50)
    email = models.EmailField("ایمیل", blank=True)
    national_code = models.CharField("کد ملی", max_length=10, blank=True, validators=[digits10("کد ملی")])
    birth_date = models.DateField("تاریخ تولد", null=True, blank=True)
    gender = models.CharField("جنسیت", max_length=1, choices=GENDERS, blank=True)
    education = models.CharField("تحصیلات", max_length=100, blank=True)
    field_of_study = models.CharField("رشته تحصیلی", max_length=100, blank=True)
    job = models.CharField("شغل", max_length=100, blank=True)
    province = models.CharField("استان", max_length=50, blank=True)
    city = models.CharField("شهر", max_length=50, blank=True)
    postal_code = models.CharField("کد پستی", max_length=10, blank=True, validators=[digits10("کد پستی")])
    address = models.TextField("آدرس", blank=True)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    date_joined = models.DateTimeField(default=timezone.now)

    objects = UserManager()
    USERNAME_FIELD = "phone"
    REQUIRED_FIELDS = ["first_name", "last_name"]

    def __str__(self):
        return self.phone


class OTP(models.Model):
    phone = models.CharField(max_length=11, db_index=True)
    purpose = models.CharField(max_length=10)
    code_hash = models.CharField(max_length=128)
    attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
