from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import User


@admin.register(User)
class AccountAdmin(UserAdmin):
    ordering = ["phone"]
    list_display = ["phone", "first_name", "last_name", "is_staff"]
    search_fields = ["phone", "first_name", "last_name"]
    fieldsets = [
        (None, {"fields": ["phone", "password"]}),
        ("مشخصات", {"fields": ["first_name", "last_name", "email", "national_code", "birth_date", "gender",
                              "education", "field_of_study", "job", "province", "city", "postal_code", "address"]}),
        ("دسترسی", {"fields": ["is_active", "is_staff", "is_superuser", "groups", "user_permissions"]}),
    ]
    add_fieldsets = [(None, {"fields": ["phone", "first_name", "last_name", "password1", "password2"]})]
