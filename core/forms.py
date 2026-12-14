from django import forms
from django.db.models import Q

from account.models import Account
from core.merchants import CATEGORIES
from core.models import Budget, ContactMessage, CreditCard, SavedContact

LIMIT_HINT = "The card refuses payments above this total each month. Leave empty for no limit."


class CardSettingsForm(forms.ModelForm):
    nickname = forms.CharField(
        label="Name of this card",
        max_length=40,
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Courses, vacances, abonnements…"}),
    )
    name = forms.CharField(
        label="Holder printed on the card",
        max_length=26,
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    monthly_limit = forms.DecimalField(
        label="Monthly limit (DT)",
        min_value=1,
        max_digits=13,
        decimal_places=3,
        required=False,
        help_text=LIMIT_HINT,
        widget=forms.NumberInput(attrs={"placeholder": "500", "step": "any", "inputmode": "decimal"}),
    )

    class Meta:
        model = CreditCard
        fields = ["nickname", "name", "design", "monthly_limit"]
        widgets = {"design": forms.RadioSelect}

    def clean_name(self):
        return " ".join(self.cleaned_data["name"].split()).upper()


class NewCardForm(CardSettingsForm):
    class Meta(CardSettingsForm.Meta):
        fields = ["card_type", "design", "nickname", "name", "monthly_limit"]
        widgets = {"card_type": forms.RadioSelect, "design": forms.RadioSelect}


class ActivitySearchForm(forms.Form):
    q = forms.CharField(
        label="Search",
        required=False,
        max_length=100,
        widget=forms.TextInput(attrs={"type": "search", "placeholder": "Name, shop, description or reference"}),
    )
    start = forms.DateField(label="From", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    end = forms.DateField(label="To", required=False, widget=forms.DateInput(attrs={"type": "date"}))

    def clean(self):
        data = super().clean()
        if data.get("start") and data.get("end") and data["start"] > data["end"]:
            self.add_error("end", "The end date is before the start date.")
        return data


class ContactForm(forms.ModelForm):
    class Meta:
        model = ContactMessage
        fields = ["name", "email", "message"]
        labels = {"name": "Your name", "email": "Your email"}
        widgets = {
            "name": forms.TextInput(attrs={"autocomplete": "name"}),
            "email": forms.EmailInput(attrs={"autocomplete": "email"}),
            "message": forms.Textarea(attrs={"rows": 6, "placeholder": "Tell us what happened. Never send your PIN or password."}),
        }


class SupportMessageForm(forms.ModelForm):
    """For a signed-in customer: the name and the email come from the account."""

    class Meta:
        model = ContactMessage
        fields = ["message"]
        labels = {"message": "Your message"}
        widgets = {"message": ContactForm.Meta.widgets["message"]}


class ContactSettingsForm(forms.ModelForm):
    class Meta:
        model = SavedContact
        fields = ["nickname", "note"]
        labels = {"nickname": "Name in my contacts", "note": "Note"}
        help_texts = {"nickname": "Leave empty to use their own name."}
        widgets = {
            "nickname": forms.TextInput(attrs={"placeholder": "Propriétaire, maman, coloc…", "autocomplete": "off"}),
            "note": forms.TextInput(attrs={"placeholder": "Loyer, le 5 du mois", "autocomplete": "off"}),
        }


class NewContactForm(ContactSettingsForm):
    account_number = forms.CharField(
        label="Account number",
        max_length=40,
        help_text="They can copy it from their home page.",
        widget=forms.TextInput(attrs={"placeholder": "217 0000 000 000", "autocomplete": "off"}),
    )
    field_order = ["account_number", "nickname", "note"]

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean_account_number(self):
        number = "".join(self.cleaned_data["account_number"].split())
        account = Account.objects.filter(Q(account_number=number) | Q(account_id=number)).first()
        if account is None:
            raise forms.ValidationError("No account matches this number. Check it with the person.")
        if account.user_id == self.user.pk:
            raise forms.ValidationError("This is your own account.")
        if SavedContact.objects.filter(user=self.user, account=account).exists():
            raise forms.ValidationError("This person is already in your contacts.")
        self.instance.user = self.user
        self.instance.account = account
        return number


class BudgetForm(forms.ModelForm):
    amount = forms.DecimalField(
        label="Amount for each month (DT)",
        min_value=1,
        max_digits=13,
        decimal_places=3,
        widget=forms.NumberInput(attrs={"placeholder": "300", "step": "any", "inputmode": "decimal"}),
    )

    class Meta:
        model = Budget
        fields = ["amount"]


class NewBudgetForm(BudgetForm):
    """Offers only the categories that have no budget yet."""

    class Meta(BudgetForm.Meta):
        fields = ["category", "amount"]

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.user = user
        used = set(Budget.objects.filter(user=user).values_list("category", flat=True))
        self.fields["category"].choices = [
            (key, label) for key, label in CATEGORIES.items() if key not in used
        ]
