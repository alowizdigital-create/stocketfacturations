"""Écrit desktop/build_info.py (version de l'exe hors-ligne) juste avant la
construction PyInstaller — appelé par scripts/build_exe.ps1 et par
.github/workflows/offline-exe.yml.

Version = « 1.<nombre de commits de la branche> » : elle augmente toute seule à
chaque push, sans rien modifier à la main, et deux constructions du même
commit ont la même version. C'est elle que le poste hors-ligne compare à la
dernière version publiée pour décider s'il doit se mettre à jour (voir
apps/sync/app_update.py).

Usage : python scripts/write_build_info.py          (affiche la version)
        python scripts/write_build_info.py --github  (l'ajoute aussi à $GITHUB_ENV)
"""

import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "desktop" / "build_info.py"
MAJOR = 1


def _git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


def main():
    count = int(_git("rev-list", "--count", "HEAD"))
    commit = _git("rev-parse", "--short", "HEAD")
    version = f"{MAJOR}.{count}"
    built_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    TARGET.write_text(
        '"""Généré par scripts/write_build_info.py au moment du build — ne pas modifier."""\n\n'
        f'VERSION = "{version}"\n'
        f'COMMIT = "{commit}"\n'
        f'BUILT_AT = "{built_at}"\n',
        encoding="utf-8",
    )
    if "--github" in sys.argv and os.environ.get("GITHUB_ENV"):
        with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as env_file:
            env_file.write(f"APP_VERSION={version}\nAPP_COMMIT={commit}\n")
    print(version)


if __name__ == "__main__":
    main()
