from django import forms
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.forms import AuthenticationForm, PasswordResetForm, UserCreationForm
from django.core.exceptions import ValidationError

from . import ratelimit as rl
from .models import User


class RateLimitedLoginMixin:
    """Blocks sign-in after too many failures, before the password is even checked."""

    rate_limited = False

    def clean(self):
        ip = rl.client_ip(self.request) if self.request else None
        account = (self.data.get("username") or "").strip().lower()
        if rl.is_blocked(rl.LOGIN_PER_ACCOUNT, account) or rl.is_blocked(rl.LOGIN_PER_IP, ip):
            self.rate_limited = True
            raise ValidationError(
                "Too many failed sign-in attempts. For your security, please wait %(minutes)s minutes "
                "and try again, or reset your password.",
                code="rate_limited", params={"minutes": rl.LOGIN_PER_ACCOUNT.minutes},
            )
        try:
            cleaned = super().clean()
        except ValidationError:
            rl.hit(rl.LOGIN_PER_ACCOUNT, account)
            rl.hit(rl.LOGIN_PER_IP, ip)
            raise
        rl.clear(rl.LOGIN_PER_ACCOUNT, account)
        return cleaned


class AdminLoginForm(RateLimitedLoginMixin, AdminAuthenticationForm):
    pass


class ResetForm(PasswordResetForm):
    """Built-in reset form (Django logs send failures to 'django.contrib.auth' instead of erroring)."""

    email = forms.EmailField(label="Email", max_length=254,
                             widget=forms.EmailInput(attrs={"autocomplete": "email", "autofocus": True}))

    def get_users(self, email):
        # Django skips accounts with no password, which leaves people who signed up with
        # Google unable to get one by email. Owning the inbox is proof enough, so include them.
        email = email.strip()
        return (u for u in User._default_manager.filter(email__iexact=email, is_active=True)
                if u.email.casefold() == email.casefold())


class SignUpForm(UserCreationForm):
    class Meta:
        model = User
        fields = ["first_name", "last_name", "email", "phone"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["first_name"].required = True
        self.fields["email"].widget.attrs["autocomplete"] = "email"


class LoginForm(RateLimitedLoginMixin, AuthenticationForm):
    username = forms.EmailField(label="Email", widget=forms.EmailInput(attrs={"autofocus": True, "autocomplete": "email"}))


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["first_name", "last_name", "phone"]
