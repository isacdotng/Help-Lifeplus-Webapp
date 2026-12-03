from django import forms

from apps.hlp_core.conf import contribution_amount
from apps.hlp_core.exceptions import ConfigurationError
from apps.hlp_core.services import get_member_model, is_member_eligible
from .models import Ledger, Stage


class LedgerAdminForm(forms.ModelForm):
    class Meta:
        model = Ledger
        fields = ('member',)

    def clean(self):
        data = super().clean()
        if not self.instance.pk and data.get('member'):
            if not is_member_eligible(data['member']):
                raise forms.ValidationError('This member is not eligible for HELP-LIFEPLUS.')
            try:
                contribution_amount()
            except ConfigurationError as exc:
                raise forms.ValidationError(str(exc)) from exc
            if not Stage.objects.filter(is_active=True, required_contributions__gt=0).exists():
                raise forms.ValidationError('Configure an active contributory stage first.')
        return data


class CreateLedgerForm(forms.Form):
    member = forms.ModelChoiceField(queryset=get_member_model().objects.all(), widget=forms.Select(attrs={"class": "form-select"}))


class RecordContributionForm(forms.Form):
    source_ledger = forms.ModelChoiceField(
        queryset=Ledger.objects.all(),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    payment_reference = forms.CharField(
        max_length=100,
        widget=forms.TextInput(attrs={"class": "form-control", "autocomplete": "off"}),
        help_text="Use the confirmed payment reference. Re-entering it retries the same transaction safely.",
    )

    def clean_payment_reference(self):
        value = self.cleaned_data["payment_reference"].strip()
        if not value:
            raise forms.ValidationError("Enter a payment reference.")
        return value
