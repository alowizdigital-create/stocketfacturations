"""Nom d'utilisateur : identifiant court qui se tape avec le code PIN.

3 à 30 caractères : lettres minuscules sans accent, chiffres, point,
tiret, tiret bas ; commence par une lettre ou un chiffre. Unique sur toute
la plateforme (deux entreprises ne peuvent pas avoir le même « ali »).
"""
import re

from django import forms
from django.contrib.auth import get_user_model
from django.utils.translation import gettext as _, gettext_lazy

USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,29}$")
HELP = gettext_lazy("3 à 30 caractères : lettres sans accent, chiffres, point, tiret. Ex. : ali.bta")


def normalize(value):
    return (value or "").strip().lower()


def validate_username(value, exclude_user=None):
    value = normalize(value)
    if not USERNAME_RE.match(value):
        raise forms.ValidationError(
            _("Nom d'utilisateur invalide : 3 à 30 caractères, lettres sans accent, chiffres, point ou tiret.")
        )
    qs = get_user_model().objects.filter(username__iexact=value)
    if exclude_user is not None and exclude_user.pk:
        qs = qs.exclude(pk=exclude_user.pk)
    if qs.exists():
        raise forms.ValidationError(_("Ce nom d'utilisateur est déjà pris. Ajoutez par exemple le nom de la boutique."))
    return value


def username_field(required=True, label=None):
    return forms.CharField(
        label=label or gettext_lazy("Nom d'utilisateur"), max_length=30, required=required, help_text=HELP,
        widget=forms.TextInput(attrs={"autocapitalize": "none", "autocomplete": "username", "spellcheck": "false"}),
    )


def throttle_key(identifier):
    """Clé du blocage après codes faux : la même pour un compte, qu'on tape
    son nom d'utilisateur ou son e-mail."""
    identifier = normalize(identifier)
    if not identifier:
        return ""
    lookup = {"email__iexact": identifier} if "@" in identifier else {"username__iexact": identifier}
    pk = get_user_model().objects.filter(**lookup).values_list("pk", flat=True).first()
    return f"user:{pk}" if pk else identifier
