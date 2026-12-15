"""Mise à jour automatique du logiciel hors-ligne — côté serveur (manifeste,
adresse publique, page d'accueil) et côté poste (bandeau, bouton Redémarrer).
Voir apps/sync/app_update.py ; le téléchargement et l'installation sont testés
dans test_desktop_updater.py."""

import json
from unittest import mock

import pytest
import requests
from django.urls import reverse

from apps.accounts.models import User
from apps.sync import app_update
from apps.sync.models import DeviceActivation
from apps.sync.tests.factories import BoutiqueFactory
from apps.tenants.models import Membership

pytestmark = pytest.mark.django_db

REPO_PREFIX = "https://github.com/alowizdigital-create/stocketfacturations/releases/download/"
GOOD = {
    "version": "1.130",
    "url": REPO_PREFIX + "offline-v1.130/Zweey-Windows.zip",
    "sha256": "a" * 64,
    "size": 1234,
    "commit": "abc1234",
    "notes": "nouvelle version",
    "published_at": "2026-12-14T10:00:00Z",
}


def _response(status=200, payload=None):
    response = mock.Mock(status_code=status)
    response.json.return_value = payload if payload is not None else {}
    return response


@pytest.fixture
def updates_on(settings):
    settings.OFFLINE_UPDATES_ENABLED = True
    return settings


# --- versions ------------------------------------------------------------------------------

@pytest.mark.parametrize("candidate,current,expected", [
    ("1.130", "1.121", True),
    ("1.121", "1.121", False),
    ("1.99", "1.100", False),          # comparaison numérique, pas alphabétique
    ("2.1", "1.999", True),
    ("1.130", "0", True),              # exe sans version (dev) : tout est plus récent
    ("abc", "1.0", False),
    ("", "1.0", False),
])
def test_is_newer(candidate, current, expected):
    assert app_update.is_newer(candidate, current) is expected


def test_current_version_without_build_info_is_zero(monkeypatch):
    # build_info.py existe après un build local de l'exe : on le masque.
    import sys
    import desktop
    monkeypatch.setitem(sys.modules, "desktop.build_info", None)
    monkeypatch.delattr(desktop, "build_info", raising=False)
    assert app_update.current_version() == "0"


# --- manifeste (serveur) ---------------------------------------------------------------------

def test_disabled_updates_never_touch_the_network(settings):
    settings.OFFLINE_UPDATES_ENABLED = False
    with mock.patch("apps.sync.app_update.requests.get") as get:
        assert app_update.latest_manifest() is None
    get.assert_not_called()


def test_manifest_read_cleaned_and_cached(updates_on):
    with mock.patch("apps.sync.app_update.requests.get", return_value=_response(200, GOOD)) as get:
        first = app_update.latest_manifest()
        second = app_update.latest_manifest()
    assert get.call_count == 1                      # mis en cache
    assert first == second
    assert first["version"] == "1.130" and first["sha256"] == "a" * 64 and first["size"] == 1234
    assert "commit" not in first                    # seuls les champs utiles sont relayés


@pytest.mark.parametrize("bad", [
    {**GOOD, "url": "https://evil.example.com/Zweey-Windows.zip"},
    {**GOOD, "url": "http://github.com/alowizdigital-create/stocketfacturations/releases/download/x.zip"},
    {**GOOD, "sha256": "pas-une-empreinte"},
    {**GOOD, "size": 0},
    {**GOOD, "version": "nouvelle"},
    ["pas", "un", "objet"],
])
def test_suspicious_manifest_is_refused(updates_on, bad):
    with mock.patch("apps.sync.app_update.requests.get", return_value=_response(200, bad)):
        assert app_update.latest_manifest() is None


def test_no_release_yet_gives_none(updates_on):
    with mock.patch("apps.sync.app_update.requests.get", return_value=_response(404)):
        assert app_update.latest_manifest() is None


def test_github_unreachable_gives_none_and_retries_later(updates_on):
    with mock.patch("apps.sync.app_update.requests.get", side_effect=requests.ConnectionError("hors ligne")) as get:
        assert app_update.latest_manifest() is None
        assert app_update.latest_manifest() is None
    assert get.call_count == 1                      # échec mis en cache (court) : pas de rafale


def test_public_endpoint_returns_manifest(client, updates_on):
    with mock.patch("apps.sync.app_update.requests.get", return_value=_response(200, GOOD)):
        response = client.get(reverse("sync:app_latest"))
    assert response.status_code == 200
    assert response.json()["version"] == "1.130"


def test_public_endpoint_without_release(client):
    response = client.get(reverse("sync:app_latest"))
    assert response.status_code == 200 and response.json() == {"version": None}


def test_public_endpoint_is_read_only(client):
    assert client.post(reverse("sync:app_latest")).status_code == 405


def test_landing_download_button_points_to_latest_release(client, updates_on):
    with mock.patch("apps.sync.app_update.requests.get", return_value=_response(200, GOOD)):
        html = client.get("/").content.decode()
    assert "Télécharger pour Windows" in html and GOOD["url"] in html


# --- bandeau et bouton « Redémarrer maintenant » (poste hors-ligne) ------------------------------

@pytest.fixture
def offline_user(client, settings, tmp_path):
    settings.IS_OFFLINE = True
    settings.DATA_DIR = tmp_path
    boutique = BoutiqueFactory()
    DeviceActivation.objects.create(
        boutique_id=boutique.id, boutique_name=boutique.name,
        compte_id=boutique.compte_id, compte_name=boutique.compte.name, token="x",
    )
    user = User.objects.create_user(email="poste@test.com", password="x")
    Membership.objects.create(user=user, boutique=boutique, role=Membership.ADMIN_COMPTE, is_active=True)
    client.force_login(user)
    return client


def _stage(tmp_path, version="1.130"):
    folder = tmp_path / "updates"
    folder.mkdir(exist_ok=True)
    (folder / "pending.json").write_text(json.dumps({"version": version, "app_dir": "x"}), encoding="utf-8")


def test_banner_shown_when_an_update_is_ready(offline_user, tmp_path):
    _stage(tmp_path)
    html = offline_user.get("/").content.decode()
    assert "Une nouvelle version de Zweey (1.130) est prête" in html
    assert reverse("sync:app_restart") in html


def test_no_banner_without_update(offline_user):
    assert "Une nouvelle version de Zweey" not in offline_user.get("/").content.decode()


def test_no_banner_when_staged_version_is_not_newer(offline_user, tmp_path):
    _stage(tmp_path)
    with mock.patch("apps.sync.app_update.current_version", return_value="1.130"):
        assert "Une nouvelle version de Zweey" not in offline_user.get("/").content.decode()


def test_never_a_banner_online(client, tmp_path, settings):
    settings.DATA_DIR = tmp_path
    _stage(tmp_path)
    boutique = BoutiqueFactory()
    user = User.objects.create_user(email="web@test.com", password="x")
    Membership.objects.create(user=user, boutique=boutique, role=Membership.ADMIN_COMPTE, is_active=True)
    client.force_login(user)
    assert "Une nouvelle version de Zweey" not in client.get("/").content.decode()


def test_restart_button_closes_the_window(offline_user, tmp_path):
    _stage(tmp_path)
    handler = mock.Mock()
    app_update.set_restart_handler(handler)
    try:
        response = offline_user.post(reverse("sync:app_restart"))
    finally:
        app_update.set_restart_handler(None)
    handler.assert_called_once()
    assert "Installation de la nouvelle version" in response.content.decode()


def test_restart_without_launcher_explains_it_installs_on_close(offline_user, tmp_path):
    _stage(tmp_path)
    response = offline_user.post(reverse("sync:app_restart"), follow=True)
    assert "à la fermeture de Zweey" in " ".join(str(m) for m in response.context["messages"])


def test_restart_requires_post(offline_user, tmp_path):
    _stage(tmp_path)
    assert offline_user.get(reverse("sync:app_restart")).status_code == 405
