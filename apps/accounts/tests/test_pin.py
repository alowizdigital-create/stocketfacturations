"""Code PIN (4 à 6 chiffres) à la place du mot de passe + blocage après
plusieurs essais ratés."""
from datetime import timedelta

import pytest
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from apps.accounts import throttle
from apps.accounts.models import LoginAttempt, User
from apps.sync.tests.factories import BoutiqueFactory
from apps.tenants.models import Membership

def _login_url():
    return reverse("accounts:login")


@pytest.mark.parametrize("pin", ["4829", "48291", "482915", "0472"])
def test_valid_pins(pin):
    validate_password(pin)


@pytest.mark.parametrize("pin", [
    "123", "1234567", "12a4", "abcd", "48 29", "",
    "0000", "111111", "1234", "123456", "9876", "654321",
])
def test_invalid_pins(pin):
    with pytest.raises(ValidationError):
        validate_password(pin)


def _user(email="pin@test.com", pin="4829"):
    return User.objects.create_user(email=email, password=pin)


@pytest.mark.django_db
def test_login_with_pin(client):
    _user()
    r = client.post(_login_url(), {"username": "pin@test.com", "password": "4829"})
    assert r.status_code == 302
    assert "_auth_user_id" in client.session


@pytest.mark.django_db
def test_old_password_still_accepted(client):
    """Les comptes existants gardent leur ancien mot de passe jusqu'au changement."""
    User.objects.create_user(email="ancien@test.com", password="ancien-mot-de-passe-42")
    r = client.post(_login_url(), {"username": "ancien@test.com", "password": "ancien-mot-de-passe-42"})
    assert r.status_code == 302


@pytest.mark.django_db
def test_login_page_mentions_pin(client):
    html = client.get(_login_url()).content.decode()
    assert "Code PIN" in html and "Code PIN oublié" in html


@pytest.mark.django_db
def test_lockout_after_five_failures(client):
    _user()
    for _ in range(5):
        r = client.post(_login_url(), {"username": "pin@test.com", "password": "0001"})
        assert r.status_code == 200
    # Même le bon PIN est refusé pendant le blocage.
    r = client.post(_login_url(), {"username": "PIN@test.com", "password": "4829"})
    assert r.status_code == 200
    assert "Trop d&#x27;essais" in r.content.decode() or "Trop d'essais" in r.content.decode()
    assert "_auth_user_id" not in client.session


@pytest.mark.django_db
def test_lockout_expires(client):
    _user()
    for _ in range(5):
        client.post(_login_url(), {"username": "pin@test.com", "password": "0001"})
    LoginAttempt.objects.update(created_at=timezone.now() - timedelta(minutes=16))
    r = client.post(_login_url(), {"username": "pin@test.com", "password": "4829"})
    assert r.status_code == 302


@pytest.mark.django_db
def test_success_clears_failures(client):
    _user()
    for _ in range(4):
        client.post(_login_url(), {"username": "pin@test.com", "password": "0001"})
    assert client.post(_login_url(), {"username": "pin@test.com", "password": "4829"}).status_code == 302
    assert not LoginAttempt.objects.filter(email="pin@test.com").exists()


@pytest.mark.django_db
def test_lockout_by_ip():
    for i in range(throttle.MAX_FAILURES_PER_IP):
        throttle.record_failure(f"u{i}@test.com", "203.0.113.9")
    assert throttle.minutes_locked("autre@test.com", "203.0.113.9") > 0
    assert throttle.minutes_locked("autre@test.com", "198.51.100.1") == 0


def test_client_ip_uses_last_forwarded_entry(rf):
    request = rf.get("/", HTTP_X_FORWARDED_FOR="1.2.3.4, 203.0.113.9", REMOTE_ADDR="10.0.0.2")
    assert throttle.client_ip(request) == "203.0.113.9"
    assert throttle.client_ip(rf.get("/", REMOTE_ADDR="10.0.0.2")) == "10.0.0.2"


@pytest.mark.django_db
def test_admin_login_is_throttled(client):
    User.objects.create_superuser(email="root@test.com", password="4829")
    for _ in range(5):
        client.post("/admin/login/", {"username": "root@test.com", "password": "0001"})
    r = client.post("/admin/login/", {"username": "root@test.com", "password": "4829"})
    assert r.status_code == 200 and "_auth_user_id" not in client.session


@pytest.mark.django_db
def test_signup_requires_pin(client):
    data = {
        "entreprise_name": "E", "boutique_name": "B", "devise": "XAF", "country": "",
        "email": "new@test.com", "username": "Nouveau.Gerant", "password": "motdepasse123", "password_confirm": "motdepasse123",
    }
    r = client.post(reverse("tenants:signup"), data)
    assert r.status_code == 200 and not User.objects.filter(email="new@test.com").exists()
    assert "chiffres" in r.content.decode()
    data.update(password="482915", password_confirm="482915")
    r = client.post(reverse("tenants:signup"), data)
    assert User.objects.filter(email="new@test.com").exists()
    created = User.objects.get(email="new@test.com")
    assert created.check_password("482915") and created.username == "nouveau.gerant"


@pytest.mark.django_db
def test_signup_pin_field_uses_numeric_keyboard(client):
    html = client.get(reverse("tenants:signup")).content.decode()
    assert 'inputmode="numeric"' in html and 'maxlength="6"' in html


@pytest.mark.django_db
def test_staff_create_requires_pin(client):
    boutique = BoutiqueFactory()
    admin = User.objects.create_user(email="adm@test.com", password="4829")
    Membership.objects.create(user=admin, boutique=boutique, role=Membership.ADMIN_COMPTE)
    client.force_login(admin)
    data = {
        "first_name": "Ali", "last_name": "", "email": "emp@test.com", "username": "ali.bta",
        "boutique": str(boutique.id), "role": Membership.CAISSIER,
        "password": "1234", "password_confirm": "1234",
    }
    client.post(reverse("tenants:staff_create"), data)
    assert not User.objects.filter(email="emp@test.com").exists()
    data.update(password="7351", password_confirm="7351")
    client.post(reverse("tenants:staff_create"), data)
    user = User.objects.filter(email="emp@test.com").first()
    assert user is not None and user.check_password("7351") and user.username == "ali.bta"
    client.logout()
    assert client.post(reverse("accounts:login"), {"username": "ALI.bta", "password": "7351"}).status_code == 302


@pytest.mark.django_db
def test_password_reset_sets_pin(client):
    user = _user()
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    url = reverse("accounts:password_reset_confirm", args=[uid, token])
    r = client.get(url, follow=True)
    set_url = r.redirect_chain[-1][0] if r.redirect_chain else url
    html = r.content.decode()
    assert "Nouveau code PIN" in html and 'inputmode="numeric"' in html
    r = client.post(set_url, {"new_password1": "abcdefgh1", "new_password2": "abcdefgh1"})
    user.refresh_from_db()
    assert user.check_password("4829")
    client.post(set_url, {"new_password1": "5173", "new_password2": "5173"})
    user.refresh_from_db()
    assert user.check_password("5173")


# --- nom d'utilisateur + code PIN -----------------------------------------------------

@pytest.mark.django_db
def test_login_with_username_and_pin(client):
    User.objects.create_user(email="ali@test.com", username="ali", password="4829")
    r = client.post(reverse("accounts:login"), {"username": " Ali ", "password": "4829"})
    assert r.status_code == 302 and "_auth_user_id" in client.session


@pytest.mark.django_db
def test_login_with_email_still_works(client):
    User.objects.create_user(email="ali@test.com", username="ali", password="4829")
    assert client.post(reverse("accounts:login"), {"username": "ali@test.com", "password": "4829"}).status_code == 302


@pytest.mark.django_db
def test_login_page_asks_username(client):
    html = client.get(reverse("accounts:login")).content.decode()
    assert "Nom d&#x27;utilisateur" in html or "Nom d'utilisateur" in html
    assert 'type="email"' not in html


@pytest.mark.django_db
def test_unknown_username_is_refused(client):
    r = client.post(reverse("accounts:login"), {"username": "personne", "password": "4829"})
    assert r.status_code == 200 and "_auth_user_id" not in client.session


@pytest.mark.django_db
def test_lockout_shared_between_username_and_email(client):
    User.objects.create_user(email="ali@test.com", username="ali", password="4829")
    for i in range(5):
        ident = "ali" if i % 2 else "ali@test.com"
        client.post(reverse("accounts:login"), {"username": ident, "password": "0001"})
    r = client.post(reverse("accounts:login"), {"username": "ali", "password": "4829"})
    assert r.status_code == 200 and "_auth_user_id" not in client.session


@pytest.mark.parametrize("value", ["ab", "ali bta", "élodie", "-ali", "a" * 31, "ali@x"])
@pytest.mark.django_db
def test_invalid_usernames(value):
    from django import forms
    from apps.accounts.username import validate_username
    with pytest.raises(forms.ValidationError):
        validate_username(value)


@pytest.mark.django_db
def test_username_must_be_unique_across_companies():
    from django import forms
    from apps.accounts.username import validate_username
    User.objects.create_user(email="a@test.com", username="ali", password="4829")
    with pytest.raises(forms.ValidationError):
        validate_username("ALI")


@pytest.mark.django_db
def test_admin_sets_username_of_existing_employee(client):
    boutique = BoutiqueFactory()
    admin = User.objects.create_user(email="adm@test.com", password="4829")
    Membership.objects.create(user=admin, boutique=boutique, role=Membership.ADMIN_COMPTE)
    employe = User.objects.create_user(email="old@test.com", password="ancien-mdp-42")
    m = Membership.objects.create(user=employe, boutique=boutique, role=Membership.CAISSIER)
    client.force_login(admin)
    r = client.post(reverse("tenants:staff_update", args=[m.id]), {
        "username": "Caisse1", "boutique": str(boutique.id), "role": Membership.CAISSIER, "is_active": "on",
    })
    assert r.status_code == 302
    employe.refresh_from_db()
    assert employe.username == "caisse1"


@pytest.mark.django_db
def test_username_is_synced_to_offline_posts():
    from apps.sync.serializers import UserPullSerializer
    user = User.objects.create_user(email="s@test.com", username="sync.user", password="4829")
    assert UserPullSerializer(user).data["username"] == "sync.user"


# --- changement du code PIN d'un employé par l'admin -------------------------------------

def _staff_setup(client):
    boutique = BoutiqueFactory()
    admin = User.objects.create_user(email="adm2@test.com", password="4829")
    Membership.objects.create(user=admin, boutique=boutique, role=Membership.ADMIN_COMPTE)
    employe = User.objects.create_user(email="emp2@test.com", username="emp2", password="ancien-mdp-42")
    m = Membership.objects.create(user=employe, boutique=boutique, role=Membership.CAISSIER)
    client.force_login(admin)
    data = {"username": "emp2", "boutique": str(boutique.id), "role": Membership.CAISSIER, "is_active": "on"}
    return employe, m, data


@pytest.mark.django_db
def test_admin_changes_employee_pin(client):
    employe, m, data = _staff_setup(client)
    html = client.get(reverse("tenants:staff_update", args=[m.id])).content.decode()
    assert "Nouveau code PIN" in html
    r = client.post(reverse("tenants:staff_update", args=[m.id]), {**data, "new_pin": "6284", "new_pin_confirm": "6284"})
    assert r.status_code == 302
    employe.refresh_from_db()
    assert employe.check_password("6284")


@pytest.mark.django_db
def test_empty_pin_keeps_current_password(client):
    employe, m, data = _staff_setup(client)
    assert client.post(reverse("tenants:staff_update", args=[m.id]), data).status_code == 302
    employe.refresh_from_db()
    assert employe.check_password("ancien-mdp-42")


@pytest.mark.parametrize("pin, confirm", [("6284", "6285"), ("1234", "1234"), ("ab12", "ab12")])
@pytest.mark.django_db
def test_invalid_employee_pin_is_refused(client, pin, confirm):
    employe, m, data = _staff_setup(client)
    r = client.post(reverse("tenants:staff_update", args=[m.id]), {**data, "new_pin": pin, "new_pin_confirm": confirm})
    assert r.status_code == 200
    employe.refresh_from_db()
    assert employe.check_password("ancien-mdp-42")


@pytest.mark.django_db
def test_pin_change_hidden_offline(client, settings):
    employe, m, data = _staff_setup(client)
    settings.IS_OFFLINE = True
    from apps.tenants.forms import StaffUpdateForm
    assert "new_pin" not in StaffUpdateForm(instance=m).fields


# --- employé sans adresse e-mail -----------------------------------------------------------

@pytest.mark.django_db
def test_staff_created_without_email_can_log_in(client):
    boutique = BoutiqueFactory()
    admin = User.objects.create_user(email="adm3@test.com", password="4829")
    Membership.objects.create(user=admin, boutique=boutique, role=Membership.ADMIN_COMPTE)
    client.force_login(admin)
    html = client.get(reverse("tenants:staff_create")).content.decode()
    assert "(facultatif)" in html
    for name, pin in (("caisse.un", "7351"), ("caisse.deux", "8462")):
        r = client.post(reverse("tenants:staff_create"), {
            "first_name": "C", "last_name": "", "username": name, "email": "",
            "boutique": str(boutique.id), "role": Membership.CAISSIER,
            "password": pin, "password_confirm": pin,
        })
        assert r.status_code == 302, r.content.decode()[:500]
    assert User.objects.filter(username="caisse.deux", email__isnull=True).exists()
    # liste de l'équipe : jamais « None »
    html = client.get(reverse("tenants:staff_list")).content.decode()
    assert "caisse.un" in html and "None" not in html
    client.logout()
    assert client.post(reverse("accounts:login"), {"username": "caisse.un", "password": "7351"}).status_code == 302


@pytest.mark.django_db
def test_user_without_email_display_name():
    u = User.objects.create_user(email=None, username="sans.mail", password="4829")
    assert str(u) == "sans.mail" and u.get_short_name() == "sans.mail"


def test_user_needs_email_or_username():
    with pytest.raises(ValueError):
        User.objects.create_user(email=None, password="4829")


@pytest.mark.django_db
def test_lockout_for_user_without_email(client):
    User.objects.create_user(email=None, username="sans.mail", password="4829")
    for _ in range(5):
        client.post(reverse("accounts:login"), {"username": "sans.mail", "password": "0001"})
    r = client.post(reverse("accounts:login"), {"username": "sans.mail", "password": "4829"})
    assert r.status_code == 200 and "_auth_user_id" not in client.session


@pytest.mark.django_db
def test_user_without_email_is_synced():
    from apps.sync.serializers import UserPullSerializer
    u = User.objects.create_user(email=None, username="sans.mail", password="4829")
    data = UserPullSerializer(u).data
    assert data["email"] is None and data["username"] == "sans.mail"
