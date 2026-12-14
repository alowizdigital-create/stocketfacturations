"""
Point d'entrée de l'exe Windows (PyInstaller) : démarre Django (SQLite
locale), le serveur waitress, le worker de synchro en tâche de fond, puis
ouvre la fenêtre desktop (pywebview). Aucune dépendance à `manage.py` —
tout est piloté programmatiquement pour tourner sans console ni terminal.

Mise à jour automatique (desktop/updater.py) : une nouvelle version est
téléchargée en tâche de fond dès que le poste a la connexion, puis installée
à la fermeture de la fenêtre — ou au lancement suivant si l'application a été
coupée net, avant même de démarrer Django.

Variable d'environnement `STOCKFACT_NO_GUI=1` : ne pas ouvrir la fenêtre,
rester bloqué en simple serveur HTTP — c'est l'échappatoire utilisée pour
vérifier la pile Django/waitress d'un build sans interaction graphique.
"""

import logging
import os
import socket
import sys
from pathlib import Path


def _bootstrap_logging():
    """Filet de sécurité posé AVANT tout le reste : en mode fenêtré sans
    console, une exception pendant django.setup()/migrate serait sinon
    invisible et le processus disparaîtrait sans aucune trace."""

    if getattr(sys, "frozen", False):
        import platformdirs

        data_dir = Path(platformdirs.user_data_dir("StockFacturation", "Zweey"))
    else:
        data_dir = Path(__file__).resolve().parent.parent / "var" / "offline"
    data_dir.mkdir(parents=True, exist_ok=True)

    log_file = data_dir / "launcher.log"
    logging.basicConfig(
        filename=str(log_file),
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    def _log_uncaught(exc_type, exc_value, exc_tb):
        logging.critical("Exception non interceptée", exc_info=(exc_type, exc_value, exc_tb))

    sys.excepthook = _log_uncaught
    return data_dir, log_file


def _show_fatal_error(message):
    """Affiche une erreur à l'utilisateur même si la fenêtre principale
    n'a jamais pu s'ouvrir — pas de console disponible pour un print()."""
    logging.critical(message)
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(0, message, "Zweey — Erreur", 0x10)
    except Exception:  # noqa: BLE001 — dernier recours, ne doit jamais lever
        pass


def _ensure_desktop_shortcut(log):
    """Crée un raccourci sur le Bureau au premier lancement — l'app est
    distribuée en --onedir portable (voir scripts/build_exe.ps1), sans
    installeur classique qui s'en chargerait autrement. Idempotent (ne
    recrée rien si le raccourci existe déjà, même renommé/déplacé par
    l'utilisateur puisqu'on ne vérifie que le chemin standard) et jamais
    bloquant : un échec ici (permissions, PowerShell absent...) ne doit
    jamais empêcher l'application de démarrer.

    Utilise le Bureau réel de l'utilisateur (résolu par PowerShell via
    [Environment]::GetFolderPath, pas un simple %USERPROFILE%\\Desktop en
    dur) — nécessaire car ce dossier peut être redirigé (OneDrive Known
    Folder Move, Bureau localisé)."""
    if not getattr(sys, "frozen", False):
        return
    try:
        import subprocess

        exe_path = sys.executable
        exe_dir = str(Path(exe_path).parent)
        ps_script = (
            '$desktop = [Environment]::GetFolderPath("Desktop"); '
            '$path = Join-Path $desktop "Zweey.lnk"; '
            'if (-not (Test-Path $path)) { '
            "$shell = New-Object -ComObject WScript.Shell; "
            "$sc = $shell.CreateShortcut($path); "
            f'$sc.TargetPath = "{exe_path}"; '
            f'$sc.WorkingDirectory = "{exe_dir}"; '
            f'$sc.IconLocation = "{exe_path},0"; '
            '$sc.Description = "Zweey - Gestion de stock et facturation"; '
            "$sc.Save() }"
        )
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script],
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            log.warning("Raccourci Bureau non créé (code %s) : %s", result.returncode, result.stderr)
    except Exception:
        log.exception("Impossible de créer le raccourci sur le Bureau (non bloquant).")


def _resolve_port(preferred=8765):
    """Port fixe si disponible (pratique, stable) ; sinon un port libre
    découvert dynamiquement — ne bloque jamais le démarrage pour cette
    raison (ex: une instance précédente mal fermée occupe encore le port)."""

    for port in (preferred, 0):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", port))
                bound_port = s.getsockname()[1]
            return bound_port
        except OSError:
            continue
    raise RuntimeError("Impossible de trouver un port libre.")


def main():
    data_dir, log_file = _bootstrap_logging()
    log = logging.getLogger("desktop.launcher")
    log.info("Démarrage — logs dans %s", log_file)

    _ensure_desktop_shortcut(log)

    os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings.offline"

    updates_enabled = getattr(sys, "frozen", False) and os.environ.get("STOCKFACT_NO_GUI") != "1"
    if updates_enabled:
        # Une mise à jour prête mais pas installée (application coupée net,
        # panne de courant...) : on l'installe maintenant et on relance.
        try:
            from desktop import updater

            if updater.apply_pending(data_dir, relaunch=True):
                log.info("Mise à jour en attente : installation puis relance.")
                sys.exit(0)
        except SystemExit:
            raise
        except Exception:  # noqa: BLE001 — une mise à jour ratée ne bloque jamais le démarrage
            log.exception("Installation de la mise à jour en attente impossible.")

    try:
        import django

        django.setup()
    except Exception:
        log.exception("Échec de django.setup()")
        _show_fatal_error("L'application n'a pas pu démarrer (initialisation Django).")
        sys.exit(1)

    try:
        from django.core.management import call_command

        # Idempotent et rapide (no-op si déjà à jour) — exécuté à chaque
        # lancement pour ne jamais laisser une base locale en retard
        # après une mise à jour de l'app.
        call_command("migrate", interactive=False, verbosity=0)
    except Exception:
        log.exception("Échec de la migration de la base locale")
        _show_fatal_error(
            "La base de données locale n'a pas pu être mise à jour. "
            "Consultez le journal pour plus de détails :\n" + str(data_dir / "app.log")
        )
        sys.exit(1)

    from django.core.wsgi import get_wsgi_application

    application = get_wsgi_application()

    port = _resolve_port()
    log.info("Port résolu : %s", port)

    import waitress

    server = waitress.create_server(application, host="127.0.0.1", port=port, threads=4)

    import threading

    server_thread = threading.Thread(target=server.run, name="waitress", daemon=True)
    server_thread.start()

    from desktop.sync_worker import SyncWorker

    sync_worker = SyncWorker()
    sync_worker.start()

    update_worker = None
    if updates_enabled:
        from django.conf import settings as django_settings

        from desktop.updater import UpdateWorker

        update_worker = UpdateWorker(data_dir, django_settings.SYNC_BASE_URL)
        update_worker.start()

    url = f"http://127.0.0.1:{port}/"

    if os.environ.get("STOCKFACT_NO_GUI") == "1":
        # Échappatoire de vérification (pas de GUI dans cet environnement
        # de build) : reste bloqué en serveur HTTP nu jusqu'à Ctrl+C/kill.
        log.info("STOCKFACT_NO_GUI=1 — pas de fenêtre, serveur seul sur %s", url)
        try:
            server_thread.join()
        except KeyboardInterrupt:
            pass
        finally:
            sync_worker.stop()
            server.close()
        return

    import webview

    icon_path = None
    if getattr(sys, "frozen", False):
        candidate = Path(sys._MEIPASS) / "app.ico"  # noqa: SLF001
        if candidate.exists():
            icon_path = str(candidate)
    else:
        candidate = Path(__file__).resolve().parent.parent / "pyinstaller" / "app.ico"
        if candidate.exists():
            icon_path = str(candidate)

    window = webview.create_window("Zweey", url, width=1280, height=800)
    restart_requested = {"value": False}

    def _on_closing():
        log.info("Fenêtre fermée — arrêt propre du worker et du serveur.")
        sync_worker.stop()
        if update_worker is not None:
            update_worker.stop()
        server.close()

    window.events.closing += _on_closing

    if updates_enabled:
        from apps.sync import app_update

        def _restart_for_update():
            # Bouton « Redémarrer maintenant » : on ferme la fenêtre ; la
            # suite de main() installe la mise à jour et relance l'exe.
            restart_requested["value"] = True
            window.destroy()

        app_update.set_restart_handler(_restart_for_update)

    webview.start(gui="edgechromium", icon=icon_path)

    if updates_enabled:
        try:
            from desktop import updater

            updater.apply_pending(data_dir, relaunch=restart_requested["value"])
        except Exception:  # noqa: BLE001
            log.exception("Installation de la mise à jour à la fermeture impossible.")


if __name__ == "__main__":
    main()
