#!/usr/bin/env python3
"""Install a GNOME autostart entry for the OpenRouter tracker.

The API key is deliberately not copied anywhere: keep it in GNOME Keyring,
1Password, or a systemd encrypted credential (see README "Providing the API
key"). The only file written here is the autostart launcher.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent
AUTOSTART_DIR = Path.home() / ".config" / "autostart"
CONFIG_DIR = Path.home() / ".config" / "openrouter-tracker"
DESKTOP_FILE = AUTOSTART_DIR / "openrouter-tracker.desktop"
# Written by older versions when they copied .env (including the API key).
LEGACY_ENV_FILE = CONFIG_DIR / "config.env"


def _python_exec() -> Path:
    venv_python = PROJECT_ROOT / ".venv" / "bin" / "python3"
    if venv_python.exists():
        return venv_python
    return Path(sys.executable).resolve()


def _desktop_entry(exec_path: Path) -> str:
    return f"""[Desktop Entry]
Type=Application
Version=1.0
Name=OpenRouter Tracker
Comment=Track OpenRouter credit usage in the Ubuntu top bar
Exec={exec_path} {PROJECT_ROOT / "run.py"}
Path={PROJECT_ROOT}
Terminal=false
X-GNOME-Autostart-enabled=true
Categories=Utility;
"""


def main() -> int:
    AUTOSTART_DIR.mkdir(parents=True, exist_ok=True)

    # Do not copy .env here or create a config dir. If an older install left a
    # plaintext key behind (in ~/.config/openrouter-tracker/config.env), at
    # least make that file private to the user.
    if LEGACY_ENV_FILE.exists():
        try:
            os.chmod(LEGACY_ENV_FILE, 0o600)
        except OSError:
            pass

    DESKTOP_FILE.write_text(_desktop_entry(_python_exec()), encoding="utf-8")
    print(f"Installed autostart entry: {DESKTOP_FILE}")
    print(
        "No API key was copied. The tracker reads it from GNOME Keyring, "
        "1Password, a systemd credential, or (deprecated) an env file; "
        "see README 'Providing the API key'."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
