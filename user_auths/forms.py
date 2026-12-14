from django import forms
from django.contrib.auth.forms import BaseUserCreationForm

from user_auths.models import CustomUser


class CustomUserRegistrationForm(BaseUserCreationForm):
    # UserCreationForm also refuses a name that is already used. Here the name is
    # not an identifier: two customers may have the same one.

    class Meta:
        model = CustomUser
        fields = ["username", "email", "password1", "password2"]
        labels = {"username": "Your name"}
        widgets = {
            "username": forms.TextInput(attrs={"placeholder": "Amira Ben Salah", "autocomplete": "name"}),
            "email": forms.EmailInput(attrs={"placeholder": "amira@example.com", "autocomplete": "email"}),
        }

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if CustomUser.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An account already uses this email address.")
        return email


class SignInForm(forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={"autocomplete": "username", "autofocus": True}))
    password = forms.CharField(
        strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"})
    )
    remember = forms.BooleanField(required=False, label="Stay signed in on this device")
