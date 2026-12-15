from django import forms
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.forms import AuthenticationForm, SetPasswordForm
from django.utils.translation import gettext, gettext_lazy as _

from . import throttle
from .pin import pin_widget


class ThrottledLoginMixin:
    """Refuse la connexion pendant 15 min après 5 codes faux pour un même
    e-mail (ou 30 depuis une même adresse IP)."""

    def clean(self):
        email = self.cleaned_data.get("username", "")
        ip = throttle.client_ip(self.request)
        wait = throttle.minutes_locked(email, ip)
        if wait:
            raise forms.ValidationError(
                gettext("Trop d'essais ratés. Réessayez dans %(n)d minute(s).") % {"n": wait},
                code="locked",
            )
        try:
            cleaned = super().clean()
        except forms.ValidationError:
            if email:
                throttle.record_failure(email, ip)
            raise
        throttle.clear_failures(email)
        return cleaned


class PinAuthenticationForm(ThrottledLoginMixin, AuthenticationForm):
    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": _("E-mail ou code PIN incorrect."),
    }


class AdminPinAuthenticationForm(ThrottledLoginMixin, AdminAuthenticationForm):
    pass


class PinSetForm(SetPasswordForm):
    """Réinitialisation (lien reçu par e-mail) : choix d'un code PIN."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["new_password1"].label = _("Nouveau code PIN")
        self.fields["new_password1"].widget = pin_widget(autofocus=True)
        self.fields["new_password2"].label = _("Confirmer le code PIN")
        self.fields["new_password2"].widget = pin_widget()
        self.error_messages = {**self.error_messages, "password_mismatch": _("Les deux codes PIN ne correspondent pas.")}
