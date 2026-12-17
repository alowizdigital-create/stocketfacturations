from decimal import Decimal

from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.utils.translation import gettext_lazy as _

from apps.core.country_profiles import COUNTRY_CHOICES, DEFAULT_COUNTRY
from apps.core.currencies import CURRENCY_CHOICES
from apps.accounts.pin import pin_field
from apps.accounts.username import username_field, validate_username
from apps.core.forms import BootstrapFormMixin

from .countries import AFRICAN_COUNTRIES
from .models import Boutique, Compte, DeliveryZone, ExchangeRate, Membership, Plan, Subscription

User = get_user_model()


class SignupForm(BootstrapFormMixin, forms.Form):
    entreprise_name = forms.CharField(label=_("Nom de l'entreprise"), max_length=255)
    boutique_name = forms.CharField(label=_("Nom de la première boutique"), max_length=255)
    # boutique_code = forms.CharField(
    #     label="Code de la boutique",
    #     max_length=10,
    #     help_text="Ex: BTQ-001. Sert à numéroter les factures.",
    # )
    country = forms.ChoiceField(
        label=_("Pays"), choices=COUNTRY_CHOICES, initial=DEFAULT_COUNTRY, required=False,
        help_text=_("Applique la devise et l'indicatif du pays. La TVA démarre à 0 : vous la réglez ensuite dans les paramètres si vous en facturez."),
    )
    devise = forms.ChoiceField(
        label=_("Devise de la boutique"),
        choices=CURRENCY_CHOICES,
        initial="XAF",
        help_text=_("Toutes les ventes et devis de cette boutique utiliseront cette devise par défaut."),
    )
    email = forms.EmailField(label=_("Votre email"), help_text=_("Sert à retrouver votre code PIN si vous l'oubliez."))
    username = username_field()
    # first_name = forms.CharField(label="Prénom", max_length=150, required=False)
    # last_name = forms.CharField(label="Nom", max_length=150, required=False)
    password = pin_field(_("Code PIN (4 à 6 chiffres)"), _("Il remplace le mot de passe pour vous connecter."))
    password_confirm = pin_field(_("Confirmer le code PIN"))

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email=email).exists():
            raise forms.ValidationError(_("Un compte existe déjà avec cet email."))
        return email

    def clean_username(self):
        return validate_username(self.cleaned_data["username"])

    def clean_password(self):
        password = self.cleaned_data["password"]
        validate_password(password)
        return password

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("password") and cleaned.get("password_confirm"):
            if cleaned["password"] != cleaned["password_confirm"]:
                self.add_error("password_confirm", _("Les deux codes PIN ne correspondent pas."))
        return cleaned


class StaffCreateForm(BootstrapFormMixin, forms.Form):
    """Créée par un administrateur d'entreprise pour donner accès à un
    nouvel employé : crée le compte utilisateur et l'affecte directement à
    une boutique avec un rôle."""

    first_name = forms.CharField(label=_("Prénom"), max_length=150)
    last_name = forms.CharField(label=_("Nom"), max_length=150, required=False)
    username = username_field(label=_("Nom d'utilisateur de l'employé"))
    email = forms.EmailField(
        label=_("Email de l'employé (facultatif)"), required=False,
        help_text=_("Sans e-mail, il ne pourra pas utiliser « code PIN oublié » : c'est vous qui changerez son code."),
    )
    boutique = forms.ModelChoiceField(queryset=Boutique.objects.none(), label=_("Boutique"))
    role = forms.ChoiceField(choices=Membership.ROLE_CHOICES, label=_("Rôle"))
    password = pin_field(_("Code PIN initial (4 à 6 chiffres)"), _("À communiquer à l'employé : il s'en servira pour se connecter."))
    password_confirm = pin_field(_("Confirmer le code PIN"))

    def __init__(self, *args, compte=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.compte = compte
        if compte is not None:
            self.fields["boutique"].queryset = Boutique.objects.filter(compte=compte, is_active=True)

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").lower()
        if not email:
            return None
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError(_("Un compte existe déjà avec cet email."))
        return email

    def clean_username(self):
        return validate_username(self.cleaned_data["username"])

    def clean_password(self):
        password = self.cleaned_data["password"]
        validate_password(password)
        return password

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("password") and cleaned.get("password_confirm"):
            if cleaned["password"] != cleaned["password_confirm"]:
                self.add_error("password_confirm", _("Les deux codes PIN ne correspondent pas."))
        return cleaned


class BoutiqueCreateForm(BootstrapFormMixin, forms.ModelForm):
    """Ouvre une boutique supplémentaire pour l'entreprise — la première
    est créée automatiquement à l'inscription (voir SignupForm/signup()),
    ce formulaire sert à en ouvrir d'autres ensuite (voir
    apps.tenants.views.boutique_create)."""

    devise = forms.ChoiceField(label=_("Devise"), choices=CURRENCY_CHOICES)
    country_calling_code = forms.ChoiceField(
        label=_("Pays (indicatif téléphonique)"),
        choices=[("", _("Non défini — numéros saisis tels quels"))] + AFRICAN_COUNTRIES,
        required=False,
    )

    class Meta:
        model = Boutique
        fields = ["name", "code", "address", "phone", "devise", "country_calling_code", "tva_rate"]
        labels = {
            "name": _("Nom de la boutique"),
            "code": _("Code court"),
            "address": _("Adresse"),
            "phone": _("Téléphone"),
        }
        help_texts = {
            "code": _("Préfixe utilisé pour numéroter les factures hors-ligne (ex: BTQ-001) — unique dans l'entreprise."),
        }

    def __init__(self, *args, compte=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.compte = compte
        self.fields["tva_rate"].required = False

    def clean_tva_rate(self):
        value = self.cleaned_data.get("tva_rate")
        return value if value is not None else Decimal("0")

    def clean_code(self):
        code = self.cleaned_data["code"].strip().upper()
        if self.compte is not None and Boutique.objects.filter(compte=self.compte, code=code).exists():
            raise forms.ValidationError(_("Une boutique de cette entreprise utilise déjà ce code."))
        return code


class StaffAttachForm(BootstrapFormMixin, forms.Form):
    """Donne à un employé qui a déjà accès à une boutique de l'entreprise
    un accès à une boutique supplémentaire — pas de nouveau compte
    utilisateur (contrairement à StaffCreateForm) : juste une Membership
    de plus (voir Membership, unique par (user, boutique)), avec son
    propre rôle indépendant de celui qu'il a ailleurs."""

    user = forms.ModelChoiceField(queryset=User.objects.none(), label=_("Employé"))
    boutique = forms.ModelChoiceField(queryset=Boutique.objects.none(), label=_("Boutique"))
    role = forms.ChoiceField(choices=Membership.ROLE_CHOICES, label=_("Rôle"))

    def __init__(self, *args, compte=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.compte = compte
        if compte is not None:
            self.fields["user"].queryset = (
                User.objects.filter(memberships__boutique__compte=compte, memberships__is_active=True)
                .distinct().order_by("email")
            )
            self.fields["boutique"].queryset = Boutique.objects.filter(compte=compte, is_active=True)

    def clean(self):
        cleaned = super().clean()
        user = cleaned.get("user")
        boutique = cleaned.get("boutique")
        if user and boutique and Membership.objects.filter(user=user, boutique=boutique).exists():
            raise forms.ValidationError(
                _("Cet employé a déjà un accès (actif ou désactivé) à cette boutique — "
                  "modifiez-le plutôt depuis l'équipe.")
            )
        return cleaned


class StaffUpdateForm(BootstrapFormMixin, forms.ModelForm):
    username = username_field(required=False)
    new_pin = pin_field(
        _("Nouveau code PIN (facultatif)"),
        _("Laissez vide pour garder son code actuel. S'il est changé, l'employé est déconnecté partout."),
    )
    new_pin_confirm = pin_field(_("Confirmer le nouveau code PIN"))

    class Meta:
        model = Membership
        fields = ["username", "boutique", "role", "is_active"]
        labels = {"boutique": _("Boutique"), "role": _("Rôle"), "is_active": _("Actif")}

    def __init__(self, *args, compte=None, **kwargs):
        super().__init__(*args, **kwargs)
        if compte is not None:
            self.fields["boutique"].queryset = Boutique.objects.filter(compte=compte, is_active=True)
        if self.instance.pk:
            self.fields["username"].initial = self.instance.user.username
        self.fields["new_pin"].required = False
        self.fields["new_pin_confirm"].required = False
        if settings.IS_OFFLINE:
            # Un code changé sur le poste hors-ligne ne remonterait jamais au
            # serveur (les comptes ne sont synchronisés que dans l'autre sens).
            del self.fields["new_pin"]
            del self.fields["new_pin_confirm"]

    def clean(self):
        cleaned = super().clean()
        pin, confirm = cleaned.get("new_pin"), cleaned.get("new_pin_confirm")
        if pin or confirm:
            if pin != confirm:
                self.add_error("new_pin_confirm", _("Les deux codes PIN ne correspondent pas."))
            else:
                try:
                    validate_password(pin, user=self.instance.user)
                except forms.ValidationError as exc:
                    self.add_error("new_pin", exc)
        return cleaned

    def clean_username(self):
        value = self.cleaned_data.get("username")
        if not value:
            return None
        return validate_username(value, exclude_user=self.instance.user)

    def save(self, commit=True):
        membership = super().save(commit=commit)
        user = membership.user
        if commit:
            changed = []
            if user.username != self.cleaned_data.get("username"):
                user.username = self.cleaned_data.get("username")
                changed.append("username")
            if self.cleaned_data.get("new_pin"):
                user.set_password(self.cleaned_data["new_pin"])
                changed.append("password")
            if changed:
                user.save(update_fields=[*changed, "updated_at"])
        return membership


class CompteSettingsForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Compte
        fields = ["name", "email", "phone", "niu", "rccm", "logo"]
        labels = {
            "name": _("Nom de l'entreprise"),
            "email": "Email",
            "phone": _("Téléphone"),
            "logo": _("Logo"),
        }


class BoutiqueRegionalForm(BootstrapFormMixin, forms.ModelForm):
    """Devise et pays de la boutique courante — permet à chaque boutique
    de fonctionner correctement quel que soit le pays d'Afrique où
    l'entreprise opère (montants affichés dans la bonne devise, numéros
    WhatsApp complétés avec le bon indicatif)."""

    devise = forms.ChoiceField(label=_("Devise"), choices=CURRENCY_CHOICES)
    country_calling_code = forms.ChoiceField(
        label=_("Pays (indicatif téléphonique)"),
        choices=[("", _("Non défini — numéros saisis tels quels"))] + AFRICAN_COUNTRIES,
        required=False,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Taux avant modification : sert à répercuter un changement sur les
        # produits qui suivaient ce taux (voir save).
        self._previous_tva = self.instance.tva_rate if self.instance.pk else None
        self.products_updated = 0

    def save(self, commit=True):
        """Quand l'utilisateur change la TVA par défaut de la boutique, les
        produits de l'entreprise qui portaient l'ancien taux passent au
        nouveau — sinon une TVA corrigée (ex: remise à 0) resterait appliquée
        aux produits déjà créés. Un produit à un taux différent n'est pas touché."""
        previous = self._previous_tva
        boutique = super().save(commit=commit)
        if commit and previous is not None and boutique.tva_rate != previous:
            from apps.catalog.models import Product

            self.products_updated = Product.objects.filter(
                compte=boutique.compte, tva_rate=previous,
            ).update(tva_rate=boutique.tva_rate)
        return boutique

    class Meta:
        model = Boutique
        help_texts = {
            "tva_rate": _(
                "0 par défaut. Proposée sur les nouvelles lignes de facture et les nouveaux produits ; "
                "si vous la modifiez, les produits qui avaient l'ancien taux passent au nouveau."
            ),
        }
        fields = [
            "devise",
            "country_calling_code",
            "tva_rate",
            "delivery_price",
            "om_account_name",
            "om_number",
            "momo_account_name",
            "momo_number",
        ]
        labels = {
            "devise": _("Devise"),
            "delivery_price": _("Prix de livraison"),
            "om_account_name": _("Orange Money — nom du compte"),
            "om_number": _("Orange Money — numéro"),
            "momo_account_name": _("MTN MoMo — nom du compte"),
            "momo_number": _("MTN MoMo — numéro"),
        }

    def clean_devise(self):
        return self.cleaned_data["devise"].strip().upper()


class BoutiqueShopForm(BootstrapFormMixin, forms.ModelForm):
    """Réglages de la boutique en ligne (vitrine publique) de la boutique
    courante — voir apps.storefront."""

    class Meta:
        model = Boutique
        fields = [
            "shop_enabled", "shop_slug", "shop_description", "shop_order_notice",
            "shop_checkout_notice", "shop_order_footer", "shop_delivery_fee", "shop_delivery_info",
            "fb_pixel_id", "tiktok_pixel_id",
        ]
        widgets = {
            "shop_order_notice": forms.Textarea(attrs={"rows": 3}),
            "shop_checkout_notice": forms.Textarea(attrs={"rows": 3}),
        }

    def clean_shop_slug(self):
        slug = (self.cleaned_data.get("shop_slug") or "").strip().lower() or None
        if slug and Boutique.objects.filter(shop_slug=slug).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(_("Cette adresse est déjà utilisée — choisissez-en une autre."))
        return slug

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("shop_enabled") and not cleaned.get("shop_slug"):
            self.add_error("shop_slug", _("Choisissez l'adresse de votre boutique pour l'activer."))
        return cleaned


class DeliveryZoneForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = DeliveryZone
        fields = ["city", "fee"]
        labels = {"city": _("Ville ou zone"), "fee": _("Frais (0 = gratuit)")}

    def __init__(self, *args, boutique=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.boutique = boutique

    def clean_city(self):
        city = " ".join(self.cleaned_data["city"].split())
        if self.boutique is not None and DeliveryZone.objects.filter(boutique=self.boutique, city__iexact=city).exists():
            raise forms.ValidationError(_("Cette ville est déjà dans la liste."))
        return city


class ExchangeRateForm(BootstrapFormMixin, forms.ModelForm):
    """Ajout d'un taux de change pour la boutique courante — voir
    Boutique.exchange_rate_map, utilisé pour convertir les montants d'une
    vente/d'un devis créé dans une devise différente de celle de la
    boutique."""

    currency = forms.ChoiceField(label=_("Devise"))

    class Meta:
        model = ExchangeRate
        fields = ["currency", "rate"]
        labels = {"rate": _("1 unité de cette devise = ? dans la devise de la boutique")}

    def __init__(self, *args, boutique=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.boutique = boutique
        if boutique is not None:
            already_configured = set(boutique.exchange_rates.values_list("currency", flat=True))
            excluded = already_configured | {boutique.devise}
            self.fields["currency"].choices = [
                (code, label) for code, label in CURRENCY_CHOICES if code not in excluded
            ]

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.boutique = self.boutique
        if commit:
            instance.save()
        return instance


class SubscriptionForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Subscription
        fields = ["plan", "expires_at", "payment_reference", "notes"]
        widgets = {"expires_at": forms.DateInput(attrs={"type": "date"})}
        labels = {
            "plan": _("Offre"),
            "expires_at": _("Abonnement payé jusqu'au"),
            "payment_reference": _("Référence de paiement"),
            "notes": _("Notes"),
        }
        help_texts = {
            "expires_at": _("Laisser vide pour l'offre Gratuite. À mettre à jour vous-même après chaque paiement (Mobile Money, virement...)."),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["plan"].queryset = Plan.objects.filter(is_active=True)
