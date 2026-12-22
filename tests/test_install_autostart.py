"""Tests for install_autostart.py, run in throwaway HOME directories."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PROJECT_ROOT / "install_autostart.py"


def _expected_python() -> Path:
    venv_python = PROJECT_ROOT / ".venv" / "bin" / "python3"
    if venv_python.exists():
        return venv_python
    return Path(sys.executable).resolve()


class AutostartInstallerTests(unittest.TestCase):
    def _run(self, home: Path) -> subprocess.CompletedProcess:
        env = {"HOME": str(home), "PATH": os.environ.get("PATH", "")}
        return subprocess.run(
            [sys.executable, str(SCRIPT)],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )

    def test_creates_only_desktop_entry_and_never_copies_env_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".env").write_text(
                "OPENROUTER_API_KEY=should-not-be-copied\n", encoding="utf-8"
            )
            result = self._run(home)
            desktop = home / ".config" / "autostart" / "openrouter-tracker.desktop"
            self.assertTrue(desktop.is_file())
            text = desktop.read_text(encoding="utf-8")
            self.assertIn(f"Exec={_expected_python()} {PROJECT_ROOT / 'run.py'}", text)
            self.assertIn(f"Path={PROJECT_ROOT}", text)
            self.assertIn("X-GNOME-Autostart-enabled=true", text)
            self.assertFalse(
                (home / ".config" / "openrouter-tracker" / "config.env").exists()
            )
            self.assertFalse((home / ".config" / "openrouter-tracker").exists())
            files = sorted(p for p in (home / ".config").rglob("*") if p.is_file())
            self.assertEqual(files, [desktop])
            self.assertNotIn("should-not-be-copied", desktop.read_text(encoding="utf-8"))
            self.assertIn("No API key was copied", result.stdout)

    def test_legacy_config_env_is_restricted_to_0600(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            config_env = home / ".config" / "openrouter-tracker" / "config.env"
            config_env.parent.mkdir(parents=True)
            config_env.write_text(
                "OPENROUTER_API_KEY=legacy-key\n", encoding="utf-8"
            )
            config_env.chmod(0o644)
            self._run(home)
            self.assertEqual(config_env.stat().st_mode & 0o777, 0o600)
            self.assertEqual(
                config_env.read_text(encoding="utf-8"), "OPENROUTER_API_KEY=legacy-key\n"
            )
            desktop = home / ".config" / "autostart" / "openrouter-tracker.desktop"
            self.assertTrue(desktop.is_file())


if __name__ == "__main__":
    unittest.main()
