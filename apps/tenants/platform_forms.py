from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.utils.translation import gettext_lazy as _

from apps.accounts.pin import pin_field
from apps.accounts.username import HELP as USERNAME_HELP, validate_username
from apps.core.forms import BootstrapFormMixin

User = get_user_model()


class PlatformUserForm(BootstrapFormMixin, forms.ModelForm):
    """Informations d'un utilisateur, modifiables par le super-admin de la
    plateforme. Volontairement absent : is_superuser/is_staff/permissions
    (donner le contrôle de la plateforme reste une opération de l'admin
    Django, pas de cet écran) et le mot de passe (voir PlatformPasswordForm)."""

    class Meta:
        model = User
        fields = ["username", "email", "first_name", "last_name", "phone", "is_active"]
        help_texts = {"username": USERNAME_HELP}
        labels = {
            "username": _("Nom d'utilisateur (connexion avec le code PIN)"),
            "email": _("Adresse e-mail (connexion et code PIN oublié)"),
            "first_name": _("Prénom"),
            "last_name": _("Nom"),
            "phone": _("Téléphone"),
            "is_active": _("Compte actif (peut se connecter)"),
        }

    def clean_username(self):
        value = self.cleaned_data.get("username")
        if not value:
            return None
        return validate_username(value, exclude_user=self.instance)

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip().lower()
        if not email:
            if not self.cleaned_data.get("username"):
                raise forms.ValidationError(_("Il faut au moins un e-mail ou un nom d'utilisateur."))
            return None
        if User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(_("Un autre compte utilise déjà cet e-mail."))
        return email


class PlatformPasswordForm(BootstrapFormMixin, forms.Form):
    """Nouveau mot de passe défini par le super-admin (l'ancien n'est
    jamais lisible : seul un hash est stocké). Soumis aux mêmes règles de
    robustesse que partout ailleurs dans l'application."""

    new_password1 = pin_field(_("Nouveau code PIN (4 à 6 chiffres)"))
    new_password2 = pin_field(_("Confirmer le code PIN"))

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean(self):
        cleaned = super().clean()
        password1 = cleaned.get("new_password1")
        password2 = cleaned.get("new_password2")
        if password1 and password2:
            if password1 != password2:
                self.add_error("new_password2", _("Les deux codes PIN ne correspondent pas."))
            else:
                try:
                    validate_password(password1, user=self.user)
                except forms.ValidationError as exc:
                    self.add_error("new_password1", exc)
        return cleaned
