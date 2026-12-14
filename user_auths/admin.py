from django.contrib import admin
from user_auths.models import CustomUser
from .forms import CustomUserRegistrationForm
from django.contrib.auth.admin import UserAdmin

class CustomUserAdmin(UserAdmin):
    model = CustomUser
    add_form = CustomUserRegistrationForm
    add_fieldsets = ((None, {"fields": ("username", "email", "password1", "password2")}),)
    ordering = ("email",)

admin.site.register(CustomUser, CustomUserAdmin)
