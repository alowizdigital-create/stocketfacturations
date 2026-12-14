"""Mise à jour automatique du logiciel hors-ligne (l'exe Windows).

Chaîne complète :
1. Chaque push sur `main` fait construire l'exe par GitHub Actions
   (.github/workflows/offline-exe.yml), qui le publie dans une release GitHub
   avec un petit manifeste `latest.json` (version, adresse du zip, empreinte
   SHA-256, taille).
2. Le serveur (zweey.com) relit ce manifeste — `latest_manifest()`, mis en
   cache — et le sert aux postes hors-ligne sur /api/v1/sync/app/latest/.
3. Le poste hors-ligne (desktop/updater.py) interroge cette adresse dès qu'il
   a la connexion, télécharge et vérifie la nouvelle version, puis l'installe
   à la fermeture de l'application (ou tout de suite si l'utilisateur clique
   sur « Redémarrer »). Les données du poste vivent hors du dossier du
   programme (voir config/settings/offline.py) : la mise à jour n'y touche pas.

Ce module ne contient que ce que Django doit connaître des deux côtés ; tout
ce qui touche aux fichiers du programme reste dans desktop/updater.py."""

import json
import logging
import re
from pathlib import Path

import requests
from django.conf import settings
from django.core.cache import cache

log = logging.getLogger("apps.sync.app_update")

MANIFEST_CACHE_KEY = "offline_app_manifest"
MANIFEST_CACHE_SECONDS = 600            # manifeste trouvé : relu toutes les 10 min
MANIFEST_RETRY_SECONDS = 60             # GitHub injoignable : on réessaie vite
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


# --- versions -------------------------------------------------------------------------

def parse_version(value):
    """« 1.215 » -> (1, 215). Une valeur illisible donne () : jamais
    considérée comme plus récente qu'une autre."""
    if not isinstance(value, str) or not re.fullmatch(r"\d+(\.\d+)*", value.strip()):
        return ()
    return tuple(int(part) for part in value.strip().split("."))


def is_newer(candidate, current):
    candidate_t = parse_version(candidate)
    return bool(candidate_t) and candidate_t > parse_version(current)


def current_version():
    """Version de l'exe en cours d'exécution, écrite au moment du build
    (scripts/write_build_info.py -> desktop/build_info.py). Hors exe
    (développement, serveur), le fichier n'existe pas : « 0 »."""
    try:
        from desktop import build_info  # noqa: PLC0415 — fichier généré au build

        return str(build_info.VERSION)
    except Exception:  # noqa: BLE001
        return "0"


# --- côté serveur : manifeste de la dernière version ------------------------------------

def _clean_manifest(data):
    """Ne garde qu'un manifeste complet et sûr : version lisible, zip servi
    en HTTPS depuis les releases du dépôt attendu, empreinte SHA-256 et
    taille présentes. Sinon None — mieux vaut aucune mise à jour qu'une
    mise à jour douteuse."""
    if not isinstance(data, dict):
        return None
    version = str(data.get("version", "")).strip()
    url = str(data.get("url", "")).strip()
    sha256 = str(data.get("sha256", "")).strip().lower()
    try:
        size = int(data.get("size", 0))
    except (TypeError, ValueError):
        return None
    if not parse_version(version) or not SHA256_RE.match(sha256) or size <= 0:
        return None
    if not url.startswith(settings.OFFLINE_UPDATE_DOWNLOAD_PREFIX):
        log.warning("Manifeste de mise à jour ignoré : adresse de téléchargement inattendue (%s).", url)
        return None
    return {
        "version": version,
        "url": url,
        "sha256": sha256,
        "size": size,
        "notes": str(data.get("notes", ""))[:500],
        "published_at": str(data.get("published_at", ""))[:40],
    }


def latest_manifest():
    """Dernière version publiée de l'exe hors-ligne, ou None (mises à jour
    désactivées, aucune release encore publiée, GitHub injoignable)."""
    if not settings.OFFLINE_UPDATES_ENABLED:
        return None
    cached = cache.get(MANIFEST_CACHE_KEY)
    if cached is not None:
        return cached or None
    manifest = None
    try:
        response = requests.get(settings.OFFLINE_UPDATE_MANIFEST_URL, timeout=5)
        if response.status_code == 200:
            manifest = _clean_manifest(response.json())
        elif response.status_code != 404:          # 404 = aucune release publiée : normal
            log.warning("Manifeste de mise à jour : réponse %s.", response.status_code)
    except (requests.RequestException, ValueError) as exc:
        log.warning("Manifeste de mise à jour illisible : %s", exc)
    cache.set(MANIFEST_CACHE_KEY, manifest or {}, MANIFEST_CACHE_SECONDS if manifest else MANIFEST_RETRY_SECONDS)
    return manifest


# --- côté poste hors-ligne : état de la mise à jour en attente ------------------------------

def updates_dir(data_dir=None):
    data_dir = data_dir or getattr(settings, "DATA_DIR", None)
    return Path(data_dir) / "updates" if data_dir else None


def pending_update(data_dir=None):
    """Mise à jour téléchargée, vérifiée et prête à s'installer
    ({version, ...}), ou None. Lue à chaque page du poste hors-ligne pour
    afficher le bandeau « nouvelle version prête »."""
    directory = updates_dir(data_dir)
    if directory is None:
        return None
    try:
        data = json.loads((directory / "pending.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not is_newer(data.get("version"), current_version()):
        return None
    return data


_restart_handler = None


def set_restart_handler(handler):
    """Le lanceur (desktop/launcher.py) enregistre ici de quoi fermer la
    fenêtre : la mise à jour s'installe alors et l'application se relance."""
    global _restart_handler
    _restart_handler = handler


def request_restart():
    """Appelé par le bouton « Redémarrer maintenant ». False si aucun
    lanceur n'est là pour le faire (ex: poste lancé hors exe)."""
    if _restart_handler is None:
        return False
    _restart_handler()
    return True
