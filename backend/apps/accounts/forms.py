import re

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm, SetPasswordForm, UserCreationForm

from apps.core.models import PortalAuditLog

User = get_user_model()


class PortalAuthenticationForm(AuthenticationForm):
    """Enterprise-styled authentication form for EDL staff."""

    error_messages = {
        'invalid_login': 'Invalid username or password. Please verify your credentials and try again.',
        'inactive': 'This account is inactive. Please contact a portal administrator.',
    }

    username = forms.CharField(
        label='Username',
        widget=forms.TextInput(
            attrs={
                'class': 'form-control form-control-lg',
                'placeholder': 'Enter your username',
                'autocomplete': 'username',
                'autofocus': True,
                'required': True,
            }
        ),
    )
    password = forms.CharField(
        label='Password',
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                'class': 'form-control form-control-lg',
                'placeholder': 'Enter your password',
                'autocomplete': 'current-password',
                'required': True,
            }
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.is_bound:
            for field_name in ('username', 'password'):
                if self.errors.get(field_name) or self.non_field_errors():
                    css_class = self.fields[field_name].widget.attrs.get('class', '')
                    if 'is-invalid' not in css_class:
                        self.fields[field_name].widget.attrs['class'] = f'{css_class} is-invalid'.strip()


class PortalUserCreateForm(UserCreationForm):
    """Admin-only form to create portal staff accounts with explicit RBAC role assignment."""

    username = forms.CharField(
        label='Username',
        required=True,
        strip=False,
        help_text='Maximum 10 characters. English letters (A-Z, a-z) and digits (0-9) only.',
        error_messages={'required': 'Username is required.'},
        widget=forms.TextInput(
            attrs={
                'class': 'form-control',
                'maxlength': '10',
                'pattern': '[A-Za-z0-9]{1,10}',
                'autocomplete': 'off',
                'placeholder': 'e.g. kasun or opsuser01',
                'title': 'Maximum 10 characters using English letters (A-Z, a-z) and numbers (0-9) only.',
            }
        ),
    )

    class Meta:
        model = User
        fields = ('username', 'first_name', 'last_name', 'email', 'department', 'role', 'is_active')
        widgets = {
            'first_name': forms.TextInput(attrs={'class': 'form-control'}),
            'last_name': forms.TextInput(attrs={'class': 'form-control'}),
            'email': forms.EmailInput(attrs={'class': 'form-control'}),
            'department': forms.TextInput(attrs={'class': 'form-control'}),
            'role': forms.Select(attrs={'class': 'form-select'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['password1'].help_text = 'Enter any password (simple passwords such as the username are allowed).'
        self.fields['password2'].help_text = 'Re-enter the same password to confirm.'
        self.fields['password1'].widget.attrs.update(
            {'class': 'form-control', 'autocomplete': 'new-password', 'placeholder': 'Enter password'}
        )
        self.fields['password2'].widget.attrs.update(
            {'class': 'form-control', 'autocomplete': 'new-password', 'placeholder': 'Confirm password'}
        )

    def clean_username(self):
        username = self.cleaned_data.get('username') or ''
        if not username.strip():
            raise forms.ValidationError('Username is required.')
        if len(username) > 10:
            raise forms.ValidationError('Username must not exceed 10 characters.')
        if not re.fullmatch(r'[A-Za-z0-9]+', username):
            raise forms.ValidationError('Username can contain English letters and numbers only.')
        if User.objects.filter(username=username).exists():
            raise forms.ValidationError('This username is already in use.')
        return username


class PortalUserEditForm(forms.ModelForm):
    """Admin-only form to edit user profile, role, and active status."""

    class Meta:
        model = User
        fields = ('first_name', 'last_name', 'email', 'department', 'role', 'is_active')
        widgets = {
            'first_name': forms.TextInput(attrs={'class': 'form-control'}),
            'last_name': forms.TextInput(attrs={'class': 'form-control'}),
            'email': forms.EmailInput(attrs={'class': 'form-control'}),
            'department': forms.TextInput(attrs={'class': 'form-control'}),
            'role': forms.Select(attrs={'class': 'form-select'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }


class PortalAdminSetPasswordForm(SetPasswordForm):
    """Admin-only password reset form allowing simple internal passwords while preserving secure Django hashing."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['new_password1'].help_text = 'Enter any new password (simple passwords are allowed).'
        self.fields['new_password2'].help_text = 'Re-enter the new password to confirm.'
        self.fields['new_password1'].widget.attrs.update(
            {'class': 'form-control', 'autocomplete': 'new-password', 'placeholder': 'Enter new password'}
        )
        self.fields['new_password2'].widget.attrs.update(
            {'class': 'form-control', 'autocomplete': 'new-password', 'placeholder': 'Confirm new password'}
        )


class PortalAuditLogFilterForm(forms.Form):
    """Filter form for the Admin-only Portal Audit Logs view."""

    q = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Search username, target, or details...'}),
    )
    action = forms.ChoiceField(
        required=False,
        choices=[('', 'All Actions')] + list(PortalAuditLog.Action.choices),
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    date_from = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
    )
    date_to = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
    )
