"""Mise à jour automatique du poste hors-ligne (exe Windows) — voir
apps/sync/app_update.py pour la chaîne complète.

Trois temps :
1. `UpdateWorker` (thread) : dès que le poste a la connexion, demande au
   serveur la dernière version ; si elle est plus récente, la télécharge,
   vérifie son empreinte SHA-256 et sa taille, puis la décompresse dans le
   dossier de données (`<données>/updates/<version>/`). Rien n'est encore
   remplacé : le programme en cours d'exécution ne peut pas s'écraser
   lui-même sous Windows.
2. `apply_pending()` : à la fermeture de la fenêtre (ou au lancement suivant
   si l'application a été coupée net), lance un petit script PowerShell
   détaché qui attend la fin du processus, remplace les fichiers du
   programme, garde l'ancienne version de côté le temps de la copie et la
   remet en place en cas d'échec.
3. Au lancement suivant, l'application démarre dans sa nouvelle version ; le
   lanceur fait ses migrations de base comme à chaque démarrage.

Les données (base SQLite, médias, journaux) vivent hors du dossier du
programme (config/settings/offline.py) : la mise à jour n'y touche jamais."""

import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import zipfile
from datetime import datetime
from pathlib import Path

import requests

from apps.sync.app_update import current_version, is_newer

log = logging.getLogger("desktop.updater")

CHECK_INTERVAL = 3600            # version à jour : on revérifie toutes les heures
RETRY_INTERVAL = 120             # pas de connexion : on réessaie dans 2 minutes
FIRST_CHECK_DELAY = 20           # laisser l'application finir de démarrer
MAX_APPLY_ATTEMPTS = 3           # au-delà, on abandonne cette version (journal)
ARCHIVE_NAME = "Zweey-Windows.zip"
BACKUP_SUFFIX = ".ancienne-version"


class UpdateError(Exception):
    pass


# --- emplacements ---------------------------------------------------------------------

def updates_dir(data_dir):
    return Path(data_dir) / "updates"


def pending_path(data_dir):
    return updates_dir(data_dir) / "pending.json"


def install_dir():
    """Dossier du programme (celui qui contient l'exe et _internal/)."""
    return Path(sys.executable).resolve().parent


def exe_name():
    return Path(sys.executable).name


def is_safe_install_dir(path, exe):
    """Garde-fou avant de remplacer quoi que ce soit : le dossier doit
    vraiment être celui du programme (l'exe et son dossier _internal/), et
    jamais un dossier personnel ou la racine d'un disque."""
    path = Path(path)
    if not (path / exe).is_file() or not (path / "_internal").is_dir():
        return False
    forbidden = {Path.home(), Path.home() / "Desktop", Path.home() / "Documents", Path(path.anchor)}
    return path not in forbidden


def _is_writable(path):
    probe = Path(path) / ".zweey-write-test"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


# --- état « mise à jour prête » ------------------------------------------------------------

def read_pending(data_dir):
    try:
        data = json.loads(pending_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("version") else None


def write_pending(data_dir, data):
    path = pending_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def clear_pending(data_dir):
    try:
        pending_path(data_dir).unlink()
    except FileNotFoundError:
        pass


# --- vérification, téléchargement, préparation ------------------------------------------------

def fetch_manifest(base_url, timeout=10):
    """Dernière version annoncée par le serveur, ou None. Lève
    requests.RequestException sans connexion (le worker réessaie plus tard)."""
    response = requests.get(base_url.rstrip("/") + "/api/v1/sync/app/latest/", timeout=timeout)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or not data.get("version"):
        return None
    if not str(data.get("url", "")).startswith("https://") or len(str(data.get("sha256", ""))) != 64:
        log.warning("Manifeste de mise à jour ignoré (incomplet) : %s", data)
        return None
    return data


def download_and_verify(manifest, target):
    """Télécharge l'archive en flux continu, puis vérifie taille et
    SHA-256 avant de la garder. Un fichier incomplet ou altéré n'est jamais
    utilisé."""
    target = Path(target)
    partial = target.with_suffix(target.suffix + ".part")
    digest = hashlib.sha256()
    size = 0
    with requests.get(manifest["url"], stream=True, timeout=(10, 60)) as response:
        response.raise_for_status()
        with open(partial, "wb") as handle:
            for chunk in response.iter_content(chunk_size=256 * 1024):
                if chunk:
                    handle.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
    if size != int(manifest["size"]) or digest.hexdigest() != manifest["sha256"].lower():
        partial.unlink(missing_ok=True)
        raise UpdateError(
            f"Archive {manifest['version']} invalide (taille {size}, empreinte {digest.hexdigest()})."
        )
    os.replace(partial, target)
    return target


def extract_app(archive, destination, exe):
    """Décompresse l'archive (en refusant tout chemin qui sortirait du
    dossier de destination) et renvoie le dossier qui contient l'exe."""
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as zf:
        for member in zf.infolist():
            target = (destination / member.filename).resolve()
            if not target.is_relative_to(destination):
                raise UpdateError(f"Archive refusée : chemin suspect {member.filename!r}.")
        zf.extractall(destination)
    for candidate in [destination, *sorted(p for p in destination.rglob("*") if p.is_dir())]:
        if (candidate / exe).is_file() and (candidate / "_internal").is_dir():
            return candidate
    raise UpdateError(f"Archive sans {exe} ni dossier _internal.")


def _cleanup_old_downloads(data_dir, keep):
    for child in updates_dir(data_dir).iterdir():
        if child.is_dir() and child.name != keep:
            shutil.rmtree(child, ignore_errors=True)


def check_and_stage(base_url, data_dir, current=None, install=None, exe=None):
    """Un tour de vérification. Renvoie « up_to_date », « already_staged »,
    « not_writable » ou « staged ». Lève requests.RequestException sans
    connexion, UpdateError si l'archive est invalide."""
    current = current or current_version()
    install = Path(install or install_dir())
    exe = exe or exe_name()

    manifest = fetch_manifest(base_url)
    if manifest is None or not is_newer(manifest["version"], current):
        pending = read_pending(data_dir)
        if pending and not is_newer(pending["version"], current):
            clear_pending(data_dir)                  # déjà installée entre-temps
        return "up_to_date"

    pending = read_pending(data_dir)
    if (
        pending
        and pending["version"] == manifest["version"]
        and (Path(pending.get("app_dir", "")) / exe).is_file()
    ):
        return "already_staged"

    if not _is_writable(install):
        log.warning(
            "Mise à jour %s disponible mais le dossier du programme (%s) est en lecture seule.",
            manifest["version"], install,
        )
        return "not_writable"

    work = updates_dir(data_dir) / manifest["version"]
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    log.info("Téléchargement de la version %s (%s octets).", manifest["version"], manifest["size"])
    archive = download_and_verify(manifest, work / ARCHIVE_NAME)
    app_dir = extract_app(archive, work / "app", exe)
    archive.unlink(missing_ok=True)
    write_pending(data_dir, {
        "version": manifest["version"],
        "app_dir": str(app_dir),
        "work_dir": str(work),
        "notes": manifest.get("notes", ""),
        "staged_at": datetime.now().isoformat(timespec="seconds"),
        "attempts": 0,
    })
    _cleanup_old_downloads(data_dir, keep=manifest["version"])
    log.info("Version %s prête : elle s'installera à la fermeture de Zweey.", manifest["version"])
    return "staged"


# --- installation -------------------------------------------------------------------------

# Script exécuté APRÈS la fermeture de Zweey (un programme ne peut pas
# remplacer ses propres fichiers pendant qu'il tourne). ASCII uniquement :
# Windows PowerShell 5 lit les scripts sans BOM dans la page de code locale.
APPLY_SCRIPT = r"""param(
    [int]$ParentPid,
    [string]$InstallDir,
    [string]$SourceDir,
    [string]$WorkDir,
    [string]$ExeName,
    [int]$Relaunch = 0,
    [string]$LogFile,
    [string]$PendingFile
)
$ErrorActionPreference = "Stop"
function Write-Log([string]$Message) {
    Add-Content -LiteralPath $LogFile -Value ("{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message)
}
try {
    Write-Log "Attente de la fermeture de Zweey (PID $ParentPid)."
    $proc = Get-Process -Id $ParentPid -ErrorAction SilentlyContinue
    if ($proc) { $proc.WaitForExit(120000) | Out-Null }
    Start-Sleep -Seconds 2
    $parent = Split-Path -Parent $InstallDir
    $leaf = Split-Path -Leaf $InstallDir
    $backupLeaf = $leaf + "__BACKUP__"
    $backup = Join-Path $parent $backupLeaf
    if (Test-Path -LiteralPath $backup) { Remove-Item -LiteralPath $backup -Recurse -Force }
    $renamed = $false
    try {
        Rename-Item -LiteralPath $InstallDir -NewName $backupLeaf
        $renamed = $true
    } catch {
        Write-Log "Dossier du programme non renommable ($($_.Exception.Message)) : copie par-dessus."
    }
    robocopy $SourceDir $InstallDir /E /R:5 /W:2 /NFL /NDL /NJH /NJS /NP | Out-Null
    $code = $LASTEXITCODE
    if ($code -ge 8) {
        if ($renamed) {
            if (Test-Path -LiteralPath $InstallDir) { Remove-Item -LiteralPath $InstallDir -Recurse -Force -ErrorAction SilentlyContinue }
            Rename-Item -LiteralPath $backup -NewName $leaf
        }
        throw "copie impossible (robocopy $code) : ancienne version conservee"
    }
    if ($renamed) { Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue }
    Remove-Item -LiteralPath $PendingFile -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $WorkDir -Recurse -Force -ErrorAction SilentlyContinue
    Write-Log "Mise a jour installee dans $InstallDir."
} catch {
    Write-Log "ECHEC de la mise a jour : $($_.Exception.Message)"
}
if ($Relaunch -eq 1) {
    $exe = Join-Path $InstallDir $ExeName
    if (Test-Path -LiteralPath $exe) { Start-Process -FilePath $exe -WorkingDirectory $InstallDir }
}
""".replace("__BACKUP__", BACKUP_SUFFIX)


def apply_pending(data_dir, relaunch, parent_pid=None, install=None, exe=None, popen=subprocess.Popen):
    """S'il y a une mise à jour prête, lance l'installeur détaché et renvoie
    True : l'appelant doit alors se terminer rapidement (l'installeur attend
    la fin du processus). Renvoie False s'il n'y a rien à faire."""
    pending = read_pending(data_dir)
    if not pending:
        return False
    install = Path(install or install_dir())
    exe = exe or exe_name()
    if not is_newer(pending["version"], current_version()):
        clear_pending(data_dir)
        return False
    app_dir = Path(pending.get("app_dir", ""))
    if not (app_dir / exe).is_file():
        log.warning("Mise à jour %s introuvable sur le disque : abandonnée.", pending["version"])
        clear_pending(data_dir)
        return False
    if not is_safe_install_dir(install, exe):
        log.error("Dossier du programme inattendu (%s) : mise à jour non installée.", install)
        clear_pending(data_dir)
        return False

    attempts = int(pending.get("attempts", 0)) + 1
    if attempts > MAX_APPLY_ATTEMPTS:
        log.error("Mise à jour %s abandonnée après %s essais (voir updates/update.log).", pending["version"], attempts - 1)
        clear_pending(data_dir)
        return False
    pending["attempts"] = attempts
    write_pending(data_dir, pending)

    folder = updates_dir(data_dir)
    script = folder / "apply_update.ps1"
    script.write_text(APPLY_SCRIPT, encoding="ascii")
    command = [
        "powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
        "-WindowStyle", "Hidden", "-File", str(script),
        "-ParentPid", str(parent_pid or os.getpid()),
        "-InstallDir", str(install),
        "-SourceDir", str(app_dir),
        "-WorkDir", str(pending.get("work_dir") or app_dir.parent),
        "-ExeName", exe,
        "-Relaunch", "1" if relaunch else "0",
        "-LogFile", str(folder / "update.log"),
        "-PendingFile", str(pending_path(data_dir)),
    ]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    popen(
        command, cwd=str(folder), creationflags=flags, close_fds=True,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    log.info("Installation de la version %s lancée (relance : %s).", pending["version"], relaunch)
    return True


# --- vérification en tâche de fond -----------------------------------------------------------

class UpdateWorker:
    """Thread démon : vérifie la version disponible dès le démarrage puis
    toutes les heures, et toutes les 2 minutes tant qu'il n'y a pas de
    connexion — la mise à jour arrive donc dès que le poste se reconnecte."""

    def __init__(self, data_dir, base_url, first_delay=FIRST_CHECK_DELAY):
        self.data_dir = Path(data_dir)
        self.base_url = base_url
        self.first_delay = first_delay
        self.stop_event = threading.Event()
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._run, name="update-worker", daemon=True)
        self._thread.start()
        return self._thread

    def stop(self):
        self.stop_event.set()

    def run_once(self):
        """Un tour ; renvoie le délai avant le suivant."""
        try:
            status = check_and_stage(self.base_url, self.data_dir)
            log.info("Vérification de mise à jour : %s.", status)
            return CHECK_INTERVAL
        except requests.RequestException as exc:
            log.info("Vérification de mise à jour impossible pour l'instant (réseau) : %s", exc)
            return RETRY_INTERVAL
        except Exception:  # noqa: BLE001 — ce thread ne doit jamais mourir
            log.exception("Erreur pendant la vérification de mise à jour.")
            return CHECK_INTERVAL

    def _run(self):
        if self.stop_event.wait(self.first_delay):
            return
        while not self.stop_event.is_set():
            delay = self.run_once()
            self.stop_event.wait(delay)
