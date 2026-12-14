import re

from django import forms
from django.utils import timezone

from account.models import KYC

MAX_IMAGE_SIZE = 5 * 1024 * 1024
MINIMUM_AGE = 18


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, attrs=None):
        # The only format that browsers accept as the value of a date input.
        super().__init__(attrs, format="%Y-%m-%d")


class PhotoField(forms.ImageField):
    widget = forms.FileInput(attrs={"accept": "image/jpeg,image/png,image/webp", "data-preview": ""})

    def clean(self, data, initial=None):
        image = super().clean(data, initial)
        if data:
            if data.size > MAX_IMAGE_SIZE:
                raise forms.ValidationError("This image is larger than 5 MB. Choose a smaller one.")
            if data.image.format not in ("JPEG", "PNG", "WEBP"):
                raise forms.ValidationError("Choose a JPEG, PNG or WebP image.")
        return image


class KYCForm(forms.ModelForm):
    identity_image = PhotoField(label="Photo of the document")
    image = PhotoField(label="Profile photo", required=False)
    signature = PhotoField()
    fax = forms.CharField(max_length=1000, required=False)

    class Meta:
        model = KYC
        fields = ["full_name", "image", "nationality", "marital_status", "gender", "identity_type", "identity_image", "date_of_birth", "signature", "country", "state", "city", "mobile", "fax"]
        widgets = {
            "full_name": forms.TextInput(attrs={"placeholder": "Amira Ben Salah", "autocomplete": "name"}),
            "nationality": forms.TextInput(attrs={"placeholder": "Tunisian"}),
            "mobile": forms.TextInput(attrs={"placeholder": "+216 20 123 456", "type": "tel", "autocomplete": "tel"}),
            "country": forms.TextInput(attrs={"placeholder": "Tunisia", "autocomplete": "country-name"}),
            "state": forms.TextInput(attrs={"placeholder": "Tunis", "autocomplete": "address-level1"}),
            "city": forms.TextInput(attrs={"placeholder": "La Marsa", "autocomplete": "address-level2"}),
            "date_of_birth": DateInput(attrs={"autocomplete": "bday"}),
        }
        labels = {
            "state": "Governorate",
            "mobile": "Mobile number",
            "identity_type": "Type of document",
        }

    def clean_full_name(self):
        name = " ".join(self.cleaned_data["full_name"].split())
        if len(name) < 3 or any(character.isdigit() for character in name):
            raise forms.ValidationError("Enter your first and last name, as on your ID.")
        return name

    def clean_mobile(self):
        mobile = " ".join(self.cleaned_data["mobile"].split())
        digits = re.sub(r"[ .()-]", "", mobile)
        if not re.fullmatch(r"\+?\d{8,15}", digits):
            raise forms.ValidationError("Enter a phone number of 8 to 15 digits, for example +216 20 123 456.")
        return mobile

    def clean_date_of_birth(self):
        born = self.cleaned_data["date_of_birth"]
        birthday = timezone.localtime(born).date()
        today = timezone.localdate()
        age = today.year - birthday.year - ((today.month, today.day) < (birthday.month, birthday.day))
        if age < MINIMUM_AGE:
            raise forms.ValidationError(f"You must be at least {MINIMUM_AGE} to open an account.")
        if age > 120:
            raise forms.ValidationError("Check the year of birth.")
        return born
