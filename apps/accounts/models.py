import uuid

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.db import models
from django.utils.translation import gettext_lazy as _


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        # E-mail facultatif pour un employé, mais il faut au moins un moyen
        # de s'identifier : e-mail ou nom d'utilisateur.
        if not email and not extra_fields.get("username"):
            raise ValueError("L'email ou le nom d'utilisateur est obligatoire.")
        email = self.normalize_email(email) if email else None
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        return self._create_user(email, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    """Utilisateur applicatif. Clé UUID : un compte créé hors-ligne (ex: un
    gérant qui provisionne un caissier) doit pouvoir se synchroniser sans
    collision d'identifiant avec le serveur central."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # Facultatif : un employé peut n'avoir qu'un nom d'utilisateur (sans
    # e-mail, il ne peut pas utiliser « code PIN oublié » : l'admin le change).
    # NULL et pas "" : plusieurs comptes sans e-mail doivent rester uniques.
    email = models.EmailField(unique=True, null=True, blank=True)
    # Identifiant de connexion court (avec le code PIN), unique sur toute la
    # plateforme, toujours en minuscules — voir apps.accounts.username.
    # Facultatif : les comptes qui n'en ont pas se connectent avec l'e-mail.
    username = models.CharField(_("nom d'utilisateur"), max_length=30, unique=True, null=True, blank=True)
    first_name = models.CharField(max_length=150, blank=True)
    last_name = models.CharField(max_length=150, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    date_joined = models.DateTimeField(auto_now_add=True)
    # Nécessaire pour le pull incrémental (`?since=`) de la synchro
    # offline — voir apps.sync.views.PullUsersView.
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    class Meta:
        verbose_name = _("utilisateur")
        verbose_name_plural = _("utilisateurs")

    def __str__(self):
        return self.get_display_name()

    def get_display_name(self):
        """Nom à afficher : nom complet, sinon nom d'utilisateur, sinon e-mail."""
        return self.get_full_name() or self.username or self.email or ""

    def get_full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    def get_short_name(self):
        return self.first_name or self.username or self.email or ""


class LoginAttempt(models.Model):
    """Connexion ratée (code PIN faux) — sert au blocage temporaire,
    voir apps.accounts.throttle. Effacé après une connexion réussie."""

    email = models.CharField(max_length=254, blank=True, db_index=True)
    ip = models.CharField(max_length=45, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _("connexion ratée")
        verbose_name_plural = _("connexions ratées")
