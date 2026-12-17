from django.contrib.auth.backends import ModelBackend
from django.db.models import Q

from .models import User


class UsernameOrEmailBackend(ModelBackend):
    """Connexion avec le nom d'utilisateur ou l'e-mail + code PIN.
    Nécessaire car un employé peut ne pas avoir d'e-mail (USERNAME_FIELD)."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        identifier = (username or kwargs.get(User.USERNAME_FIELD) or "").strip()
        if not identifier or password is None:
            return None
        field = Q(email__iexact=identifier) if "@" in identifier else Q(username__iexact=identifier)
        user = User.objects.filter(field).first()
        if user is None:
            User().set_password(password)  # même durée qu'un vrai contrôle
            return None
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
