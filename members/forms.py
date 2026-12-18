from django import forms
from django.core.validators import RegexValidator
from django.utils import timezone
from .models import Member, MembershipApplication
from crispy_forms.helper import FormHelper
from crispy_forms.layout import Layout, Row, Column

phone_validator = RegexValidator(
    regex=r'^\+?[0-9\s\-()]{7,20}$',
    message="Enter a valid phone number."
)


def validate_phone_digits(value):
    if not 7 <= sum(character.isdigit() for character in value) <= 15:
        raise forms.ValidationError('Enter a phone number with 7 to 15 digits.')


class MemberForm(forms.ModelForm):
    class Meta:
        model = Member
        fields = ['is_active', 'blacklisted', 'blacklist_reason']
        widgets = {
            'blacklist_reason': forms.Textarea(attrs={'rows': 3}),
        }

class MembershipApplicationForm(forms.ModelForm):
    phone_number = forms.CharField(max_length=20, validators=[phone_validator, validate_phone_digits])
    next_of_kin_phone = forms.CharField(max_length=20, validators=[phone_validator, validate_phone_digits])
    date_of_birth = forms.DateField(
        widget=forms.DateInput(attrs={'type': 'date'}),
        help_text='Must be at least 18 years old'
    )
    profile_picture = forms.ImageField(
        help_text='Upload a clear photo for your membership card',
        widget=forms.ClearableFileInput(attrs={'accept': 'image/*'}),
    )
    account_number = forms.CharField(
        max_length=10,
        min_length=10,
        help_text="Enter your 10-digit account number",
        widget=forms.TextInput(attrs={'class': 'form-control', 'inputmode': 'numeric', 'pattern': '[0-9]{10}'}),
    )

    class Meta:
        model = MembershipApplication
        fields = [
            'full_name', 'email', 'date_of_birth', 'phone_number', 'state_of_origin',
            'state_of_residence', 'profession', 'profile_picture', 'bank_code',
            'account_number', 'savings_type', 'next_of_kin_name',
            'next_of_kin_relationship', 'next_of_kin_phone', 'how_did_you_hear',
            'referrer_name', 'referrer_is_member',
        ]
        labels = {
            'savings_type': 'Savings preference',
            'referrer_is_member': 'My referrer is a member',
        }
        help_texts = {
            'referrer_name': 'Optional unless your referrer is a member.',
        }
        widgets = {
            'how_did_you_hear': forms.Textarea(attrs={'rows': 3}),
            'savings_type': forms.Select(attrs={'class': 'form-select'}),
            'bank_code': forms.HiddenInput(),
            'full_name': forms.TextInput(attrs={'class': 'form-control'}),
            'state_of_origin': forms.TextInput(attrs={'class': 'form-control'}),
            'state_of_residence': forms.TextInput(attrs={'class': 'form-control'}),
            'profession': forms.TextInput(attrs={'class': 'form-control'}),
            'email': forms.EmailInput(attrs={'class': 'form-control'}),
            'next_of_kin_name': forms.TextInput(attrs={'class': 'form-control'}),
            'next_of_kin_relationship': forms.TextInput(attrs={'class': 'form-control'}),
            'next_of_kin_phone': forms.TextInput(attrs={'class': 'form-control'}),
            'referrer_name': forms.TextInput(attrs={'class': 'form-control'}),
        }

    def __init__(self, *args, user=None, draft=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None:
            self.initial['full_name'] = user.get_full_name()
            self.initial['email'] = user.email
            for field_name in ('full_name', 'email'):
                self.fields[field_name].disabled = True
                self.fields[field_name].help_text = 'Taken from your registered account.'
        self.fields['bank_code'].required = True
        self.fields['account_number'].required = True
        if draft and draft.profile_picture:
            self.fields['profile_picture'].required = False
            self.fields['profile_picture'].help_text = 'A photo is saved in your draft. Upload a new one only to replace it.'

    def clean_date_of_birth(self):
        birth_date = self.cleaned_data['date_of_birth']
        today = timezone.localdate()
        age = today.year - birth_date.year - (
            (today.month, today.day) < (birth_date.month, birth_date.day)
        )
        if age < 18:
            raise forms.ValidationError('You must be at least 18 years old to apply.')
        return birth_date

    def clean_account_number(self):
        account_number = self.cleaned_data.get('account_number')
        if not account_number.isascii() or not account_number.isdigit():
            raise forms.ValidationError("Account number must contain only digits")
        if len(account_number) != 10:
            raise forms.ValidationError("Account number must be exactly 10 digits")
        return account_number

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get('referrer_is_member') and not cleaned_data.get('referrer_name'):
            self.add_error('referrer_name', 'Enter the name of your member referrer.')
        return cleaned_data

class MemberProfileForm(forms.ModelForm):
    # Fields from MembershipApplication
    full_name = forms.CharField(max_length=100, required=False)
    phone_number = forms.CharField(max_length=20, required=False)
    state_of_residence = forms.CharField(max_length=50, required=False)
    profile_picture = forms.ImageField(required=False)
    profession = forms.CharField(max_length=100, required=False)

    class Meta:
        model = MembershipApplication
        exclude = ['user', 'status', 'application_number', 'payment_completed', 'payment_reference',
                  'payment_date', 'application_date', 'approval_date', 'rejection_reason', 'admin_notes',
                  'bank_code', 'bank_verification_status', 'bank_verified_at', 'bank_reviewed_at', 'bank_reviewed_by']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.layout = Layout(
            Row(
                Column('full_name', css_class='col-md-6'),
                Column('phone_number', css_class='col-md-6'),
                css_class='mb-3'
            ),
            Row(
                Column('state_of_residence', css_class='col-md-6'),
                Column('profession', css_class='col-md-6'),
                css_class='mb-3'
            ),
            Row(
                Column('profile_picture', css_class='col-12'),
                css_class='mb-3'
            )
        )

        # Pre-populate fields from MembershipApplication if available
        if self.instance and hasattr(self.instance, 'application'):
            app = self.instance.application
            self.fields['full_name'].initial = app.full_name
            self.fields['phone_number'].initial = app.phone_number
            self.fields['state_of_residence'].initial = app.state_of_residence
            self.fields['profession'].initial = app.profession

    def save(self, commit=True):
        member = super().save(commit=False)

        if member.application:
            member.application.full_name = self.cleaned_data['full_name']
            member.application.phone_number = self.cleaned_data['phone_number']
            member.application.state_of_residence = self.cleaned_data['state_of_residence']
            member.application.profession = self.cleaned_data['profession']

            if self.cleaned_data.get('profile_picture'):
                member.application.profile_picture = self.cleaned_data['profile_picture']

            if commit:
                member.application.save()
                member.save()

        return member

class AdminMembershipApplicationForm(forms.ModelForm):
    class Meta:
        model = MembershipApplication
        fields = ('admin_notes',)
        widgets = {
            'admin_notes': forms.Textarea(attrs={'rows': 3, 'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_tag = True
        self.helper.form_method = 'POST'
        self.helper.form_class = 'form-horizontal'
        self.helper.label_class = 'col-lg-3'
        self.helper.field_class = 'col-lg-9'

class AdminMemberForm(forms.ModelForm):
    class Meta:
        model = Member
        fields = '__all__'
        widgets = {
            'blacklist_reason': forms.Textarea(attrs={'rows': 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_tag = True
        self.helper.form_method = 'POST'
        self.helper.form_class = 'form-horizontal'
        self.helper.label_class = 'col-lg-3'
        self.helper.field_class = 'col-lg-9'
