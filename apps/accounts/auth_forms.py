from django import forms
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.forms import AuthenticationForm, SetPasswordForm
from django.utils.translation import gettext, gettext_lazy as _

from . import throttle
from .pin import pin_widget
from .username import normalize, throttle_key


class ThrottledLoginMixin:
    """Refuse la connexion pendant 15 min après 5 codes faux pour un même
    e-mail (ou 30 depuis une même adresse IP)."""

    def clean(self):
        # Nom d'utilisateur ou e-mail -> e-mail du compte : le blocage compte
        # les essais ensemble, quelle que soit la façon de s'identifier.
        identifier = normalize(self.cleaned_data.get("username", ""))
        if "username" in self.cleaned_data:
            self.cleaned_data["username"] = identifier
        email = throttle_key(identifier)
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
        "invalid_login": _("Nom d'utilisateur ou code PIN incorrect."),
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
