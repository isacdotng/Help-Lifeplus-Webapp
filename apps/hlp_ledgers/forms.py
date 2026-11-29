from django import forms

from apps.hlp_core.conf import contribution_amount
from apps.hlp_core.exceptions import ConfigurationError
from apps.hlp_core.services import is_member_eligible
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
