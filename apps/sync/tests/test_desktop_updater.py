"""Mise à jour du poste hors-ligne : vérification, téléchargement, contrôle
d'intégrité, préparation et installation — voir desktop/updater.py.

Le dernier test lance pour de vrai le script PowerShell d'installation (sous
Windows uniquement) sur un faux dossier de programme."""

import hashlib
import io
import json
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from unittest import mock

import pytest
import requests

from desktop import updater

EXE = "stock_facturation.exe"
BASE_URL = "https://zweey.test"


def _app_zip(version_marker="nouvelle", top="stock_facturation", extra=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr(f"{top}/{EXE}", f"exe {version_marker}")
        zf.writestr(f"{top}/_internal/marqueur-{version_marker}.txt", version_marker)
        for name, data in (extra or {}).items():
            zf.writestr(name, data)
    return buffer.getvalue()


def _manifest(payload, version="1.130", **overrides):
    data = {
        "version": version,
        "url": "https://github.com/x/y/releases/download/offline-v1.130/Zweey-Windows.zip",
        "sha256": hashlib.sha256(payload).hexdigest(),
        "size": len(payload),
        "notes": "test",
    }
    data.update(overrides)
    return data


class FakeNetwork:
    """Remplace requests.get : sert le manifeste puis l'archive."""

    def __init__(self, manifest, payload):
        self.manifest = manifest
        self.payload = payload
        self.downloads = 0

    def __call__(self, url, **kwargs):
        if url.endswith("/api/v1/sync/app/latest/"):
            response = mock.Mock()
            response.json.return_value = self.manifest
            response.raise_for_status.return_value = None
            return response
        self.downloads += 1
        response = mock.MagicMock()
        response.__enter__.return_value = response
        response.raise_for_status.return_value = None
        response.iter_content.return_value = [self.payload[i:i + 1000] for i in range(0, len(self.payload), 1000)]
        return response


@pytest.fixture
def install(tmp_path):
    folder = tmp_path / "programme" / "stock_facturation"
    (folder / "_internal").mkdir(parents=True)
    (folder / EXE).write_text("exe ancienne", encoding="utf-8")
    (folder / "_internal" / "marqueur-ancienne.txt").write_text("ancienne", encoding="utf-8")
    return folder


@pytest.fixture
def data_dir(tmp_path):
    folder = tmp_path / "donnees"
    folder.mkdir()
    return folder


@pytest.fixture(autouse=True)
def running_version():
    with mock.patch("desktop.updater.current_version", return_value="1.121"):
        yield


def _stage(data_dir, install, payload, **manifest_overrides):
    network = FakeNetwork(_manifest(payload, **manifest_overrides), payload)
    with mock.patch("desktop.updater.requests.get", side_effect=network):
        status = updater.check_and_stage(BASE_URL, data_dir, install=install, exe=EXE)
    return status, network


# --- vérification et préparation -------------------------------------------------------------

def test_new_version_is_downloaded_verified_and_staged(data_dir, install):
    status, network = _stage(data_dir, install, _app_zip())
    assert status == "staged" and network.downloads == 1
    pending = updater.read_pending(data_dir)
    assert pending["version"] == "1.130" and pending["attempts"] == 0
    app_dir = Path(pending["app_dir"])
    assert (app_dir / EXE).read_text(encoding="utf-8") == "exe nouvelle"
    assert (app_dir / "_internal" / "marqueur-nouvelle.txt").exists()
    assert not list(updater.updates_dir(data_dir).rglob("*.zip"))      # archive supprimée après extraction
    # le programme installé n'a pas encore été touché
    assert (install / EXE).read_text(encoding="utf-8") == "exe ancienne"


def test_same_version_is_not_downloaded_twice(data_dir, install):
    payload = _app_zip()
    _stage(data_dir, install, payload)
    status, network = _stage(data_dir, install, payload)
    assert status == "already_staged" and network.downloads == 0


def test_up_to_date_downloads_nothing(data_dir, install):
    status, network = _stage(data_dir, install, _app_zip(), version="1.121")
    assert status == "up_to_date" and network.downloads == 0
    assert updater.read_pending(data_dir) is None


def test_server_without_release_downloads_nothing(data_dir, install):
    network = FakeNetwork({"version": None}, b"")
    with mock.patch("desktop.updater.requests.get", side_effect=network):
        assert updater.check_and_stage(BASE_URL, data_dir, install=install, exe=EXE) == "up_to_date"
    assert network.downloads == 0


def test_stale_pending_is_dropped_once_installed(data_dir, install):
    _stage(data_dir, install, _app_zip())
    with mock.patch("desktop.updater.current_version", return_value="1.130"):
        status, _ = _stage(data_dir, install, _app_zip())
    assert status == "up_to_date" and updater.read_pending(data_dir) is None


def test_corrupted_download_is_rejected(data_dir, install):
    payload = _app_zip()
    with pytest.raises(updater.UpdateError):
        _stage(data_dir, install, payload, sha256="0" * 64)
    assert updater.read_pending(data_dir) is None
    assert not list(updater.updates_dir(data_dir).rglob("*.part"))


def test_truncated_download_is_rejected(data_dir, install):
    payload = _app_zip()
    with pytest.raises(updater.UpdateError):
        _stage(data_dir, install, payload, size=len(payload) + 10)
    assert updater.read_pending(data_dir) is None


def test_archive_escaping_its_folder_is_refused(data_dir, install):
    payload = _app_zip(extra={"../../evil.txt": "pirate"})
    with pytest.raises(updater.UpdateError):
        _stage(data_dir, install, payload)
    assert not (data_dir.parent / "evil.txt").exists()


def test_archive_without_program_is_refused(data_dir, install):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("lisez-moi.txt", "rien")
    with pytest.raises(updater.UpdateError):
        _stage(data_dir, install, buffer.getvalue())


def test_read_only_program_folder_is_reported(data_dir, install):
    with mock.patch("desktop.updater._is_writable", return_value=False):
        status, network = _stage(data_dir, install, _app_zip())
    assert status == "not_writable" and network.downloads == 0


def test_manifest_without_https_is_ignored(data_dir, install):
    status, network = _stage(data_dir, install, _app_zip(), url="http://github.com/x.zip")
    assert status == "up_to_date" and network.downloads == 0


def test_worker_retries_soon_without_connection(data_dir):
    worker = updater.UpdateWorker(data_dir, BASE_URL)
    with mock.patch("desktop.updater.check_and_stage", side_effect=requests.ConnectionError("pas de réseau")):
        assert worker.run_once() == updater.RETRY_INTERVAL
    with mock.patch("desktop.updater.check_and_stage", return_value="up_to_date"):
        assert worker.run_once() == updater.CHECK_INTERVAL
    with mock.patch("desktop.updater.check_and_stage", side_effect=RuntimeError("bug")):
        assert worker.run_once() == updater.CHECK_INTERVAL      # ne meurt jamais


# --- installation ------------------------------------------------------------------------------

def test_apply_launches_detached_installer(data_dir, install):
    _stage(data_dir, install, _app_zip())
    popen = mock.Mock()
    assert updater.apply_pending(data_dir, relaunch=True, parent_pid=4242, install=install, exe=EXE, popen=popen)
    command = popen.call_args.args[0]
    assert command[0] == "powershell" and "-File" in command
    assert command[command.index("-InstallDir") + 1] == str(install)
    assert command[command.index("-Relaunch") + 1] == "1"
    assert command[command.index("-ParentPid") + 1] == "4242"
    assert popen.call_args.kwargs["cwd"] == str(updater.updates_dir(data_dir))     # jamais dans le dossier du programme
    assert updater.read_pending(data_dir)["attempts"] == 1
    assert (updater.updates_dir(data_dir) / "apply_update.ps1").read_text(encoding="ascii").startswith("param(")


def test_nothing_to_apply(data_dir, install):
    popen = mock.Mock()
    assert updater.apply_pending(data_dir, relaunch=False, install=install, exe=EXE, popen=popen) is False
    popen.assert_not_called()


def test_gives_up_after_repeated_failures(data_dir, install):
    _stage(data_dir, install, _app_zip())
    popen = mock.Mock()
    for _ in range(updater.MAX_APPLY_ATTEMPTS):
        assert updater.apply_pending(data_dir, relaunch=True, install=install, exe=EXE, popen=popen)
    assert updater.apply_pending(data_dir, relaunch=True, install=install, exe=EXE, popen=popen) is False
    assert updater.read_pending(data_dir) is None
    assert popen.call_count == updater.MAX_APPLY_ATTEMPTS


def test_refuses_a_folder_that_is_not_the_program(data_dir, install, tmp_path):
    _stage(data_dir, install, _app_zip())
    stranger = tmp_path / "Documents-perso"
    stranger.mkdir()
    (stranger / EXE).write_text("?", encoding="utf-8")         # pas de dossier _internal
    popen = mock.Mock()
    assert updater.apply_pending(data_dir, relaunch=False, install=stranger, exe=EXE, popen=popen) is False
    popen.assert_not_called()


def test_already_installed_version_is_not_reapplied(data_dir, install):
    _stage(data_dir, install, _app_zip())
    popen = mock.Mock()
    with mock.patch("desktop.updater.current_version", return_value="1.130"):
        assert updater.apply_pending(data_dir, relaunch=True, install=install, exe=EXE, popen=popen) is False
    popen.assert_not_called()


@pytest.mark.skipif(sys.platform != "win32", reason="script PowerShell : Windows uniquement")
def test_powershell_installer_really_swaps_the_program(data_dir, install):
    """Exécute le vrai script : attend la fin d'un faux processus Zweey,
    remplace les fichiers du programme, nettoie, sans relancer."""
    _stage(data_dir, install, _app_zip())
    fake_zweey = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3)"])
    assert updater.apply_pending(data_dir, relaunch=False, parent_pid=fake_zweey.pid, install=install, exe=EXE)

    log_file = updater.updates_dir(data_dir) / "update.log"
    deadline = time.time() + 90
    while time.time() < deadline:
        if log_file.exists() and ("installee" in log_file.read_text(encoding="utf-8", errors="replace")
                                  or "ECHEC" in log_file.read_text(encoding="utf-8", errors="replace")):
            break
        time.sleep(1)
    fake_zweey.wait(timeout=10)
    log_text = log_file.read_text(encoding="utf-8", errors="replace")
    assert "Mise a jour installee" in log_text, log_text

    assert (install / EXE).read_text(encoding="utf-8") == "exe nouvelle"
    assert (install / "_internal" / "marqueur-nouvelle.txt").exists()
    assert not (install / "_internal" / "marqueur-ancienne.txt").exists()      # ancienne version retirée
    assert not install.with_name(install.name + updater.BACKUP_SUFFIX).exists()   # sauvegarde nettoyée
    assert updater.read_pending(data_dir) is None
    assert not (updater.updates_dir(data_dir) / "1.130").exists()                # téléchargement nettoyé


@pytest.mark.skipif(sys.platform != "win32", reason="script PowerShell : Windows uniquement")
def test_powershell_installer_copies_over_when_folder_is_locked(data_dir, install):
    """Un fichier du dossier encore ouvert (antivirus, explorateur...) empêche
    de renommer le dossier : le script copie alors la nouvelle version
    par-dessus au lieu d'échouer."""
    _stage(data_dir, install, _app_zip())
    lock = open(install / "_internal" / "verrou.txt", "w", encoding="utf-8")    # noqa: SIM115 — gardé ouvert exprès
    try:
        fake_zweey = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1)"])
        assert updater.apply_pending(data_dir, relaunch=False, parent_pid=fake_zweey.pid, install=install, exe=EXE)
        log_file = updater.updates_dir(data_dir) / "update.log"
        deadline = time.time() + 90
        while time.time() < deadline:
            text = log_file.read_text(encoding="utf-8", errors="replace") if log_file.exists() else ""
            if "installee" in text or "ECHEC" in text:
                break
            time.sleep(1)
        fake_zweey.wait(timeout=10)
    finally:
        lock.close()
    text = log_file.read_text(encoding="utf-8", errors="replace")
    assert "non renommable" in text and "Mise a jour installee" in text, text
    assert (install / EXE).read_text(encoding="utf-8") == "exe nouvelle"
    assert updater.read_pending(data_dir) is None
