"""Code PIN : le « mot de passe » de Zweey est un code de 4 à 6 chiffres.

- `PinValidator` remplace les validateurs Django (AUTH_PASSWORD_VALIDATORS) :
  tous les formulaires qui appellent `validate_password` (inscription,
  employé, réinitialisation, super-admin, createsuperuser) exigent un PIN.
- `pin_widget()` : champ masqué avec clavier numérique sur téléphone.
- Blocage après plusieurs essais ratés : voir `LoginAttempt` et
  `PinAuthenticationForm` — indispensable, un PIN de 4 chiffres n'a que
  10 000 combinaisons.

Les anciens mots de passe restent acceptés à la connexion jusqu'à ce que
l'utilisateur choisisse un PIN (on ne connaît que leur hachage).
"""
import re

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

PIN_MIN_LENGTH = 4
PIN_MAX_LENGTH = 6
_PIN_RE = re.compile(r"^\d+$")


def _is_trivial(pin):
    """0000, 111111, 1234, 98765… : les premiers essayés par un intrus."""
    if len(set(pin)) == 1:
        return True
    steps = {int(b) - int(a) for a, b in zip(pin, pin[1:])}
    return steps in ({1}, {-1})


class PinValidator:
    def __init__(self, min_length=PIN_MIN_LENGTH, max_length=PIN_MAX_LENGTH):
        self.min_length = min_length
        self.max_length = max_length

    def validate(self, password, user=None):
        if not _PIN_RE.match(password or ""):
            raise ValidationError(
                _("Le code PIN ne doit contenir que des chiffres."), code="pin_not_digits",
            )
        if not self.min_length <= len(password) <= self.max_length:
            raise ValidationError(
                _("Le code PIN doit faire entre %(min)d et %(max)d chiffres.")
                % {"min": self.min_length, "max": self.max_length},
                code="pin_length",
            )
        if _is_trivial(password):
            raise ValidationError(
                _("Ce code PIN est trop facile à deviner (chiffres identiques ou qui se suivent)."),
                code="pin_trivial",
            )

    def get_help_text(self):
        return _("%(min)d à %(max)d chiffres. Évitez 0000, 1234 et votre date de naissance.") % {
            "min": self.min_length, "max": self.max_length,
        }


def pin_widget(autocomplete="new-password", autofocus=False):
    attrs = {
        "inputmode": "numeric",
        "pattern": r"[0-9]*",
        "maxlength": str(PIN_MAX_LENGTH),
        "autocomplete": autocomplete,
        "class": "form-control pin-input",
    }
    if autofocus:
        attrs["autofocus"] = True
    return forms.PasswordInput(attrs=attrs)


def pin_field(label, help_text=""):
    return forms.CharField(label=label, widget=pin_widget(), help_text=help_text, strip=True)
