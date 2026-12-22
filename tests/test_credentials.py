"""Tests for secret-store API key resolution (no real keyring/1Password needed)."""
from __future__ import annotations

import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

from openrouter_tracker import config, credentials
from openrouter_tracker.credentials import CredentialError, get_api_key


def _completed(returncode: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=["cmd"], returncode=returncode, stdout=stdout, stderr=stderr)


class CredentialResolutionTests(unittest.TestCase):
    def setUp(self) -> None:
        credentials.clear_cached_key()
        self._legacy = config.LEGACY_KEY_FILES
        config.LEGACY_KEY_FILES = []

    def tearDown(self) -> None:
        config.LEGACY_KEY_FILES = self._legacy
        credentials.clear_cached_key()

    def test_environment_key_wins_before_secret_stores(self) -> None:
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "env-key"}, clear=True), \
                mock.patch.object(credentials.shutil, "which") as which:
            self.assertEqual(get_api_key(), "env-key")
            which.assert_not_called()

    def test_systemd_credential_is_first(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "openrouter_api_key").write_text("cred-key\n", encoding="utf-8")
            with mock.patch.dict(
                os.environ,
                {"CREDENTIALS_DIRECTORY": tmp, "OPENROUTER_API_KEY": "env-key"},
                clear=True,
            ), mock.patch.object(credentials.subprocess, "run") as run:
                self.assertEqual(get_api_key(), "cred-key")
                run.assert_not_called()

    def test_gnome_keyring_lookup(self) -> None:
        completed = _completed(stdout="keyring-key\n")
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(credentials.shutil, "which", return_value="/usr/bin/secret-tool"), \
                mock.patch.object(credentials.subprocess, "run", return_value=completed) as run:
            self.assertEqual(get_api_key(), "keyring-key")
            args = run.call_args.args[0]
            self.assertEqual(
                args,
                ["/usr/bin/secret-tool", "lookup", "service", "openrouter-tracker", "username", "api-key"],
            )
            self.assertEqual(credentials.key_source(), "GNOME Keyring")

    def test_onepassword_used_after_keyring_miss(self) -> None:
        calls: list[list[str]] = []

        def fake_run(args, **kwargs):
            calls.append(args)
            if args[0].endswith("secret-tool"):
                return _completed(returncode=1)  # no matching item
            if args[0].endswith("op"):
                return _completed(returncode=0, stdout="op-key\n")
            raise AssertionError(f"unexpected command {args}")

        def fake_which(name: str):
            return {"secret-tool": "/usr/bin/secret-tool", "op": "/usr/bin/op"}.get(name)

        with mock.patch.dict(
            os.environ, {"OPENROUTER_OP_REF": "op://Private/OpenRouter Tracker/credential"}, clear=True
        ), mock.patch.object(credentials.shutil, "which", side_effect=fake_which), \
                mock.patch.object(credentials.subprocess, "run", side_effect=fake_run):
            self.assertEqual(get_api_key(), "op-key")
        self.assertEqual(
            calls[1], ["/usr/bin/op", "read", "op://Private/OpenRouter Tracker/credential"]
        )
        self.assertEqual(credentials.key_source(), "1Password")

    def test_legacy_env_file_works_but_warns(self) -> None:
        config.LEGACY_KEY_FILES = [(Path("/home/me/.env"), "legacy-key")]
        stderr = io.StringIO()
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(credentials.shutil, "which", return_value=None), \
                redirect_stderr(stderr):
            self.assertEqual(get_api_key(), "legacy-key")
        self.assertIn("plaintext", stderr.getvalue())
        self.assertIn("/home/me/.env", stderr.getvalue())
        self.assertTrue(credentials.key_source().startswith("plaintext file"))

    def test_missing_key_everywhere_is_not_configured(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(credentials.shutil, "which", return_value=None):
            with self.assertRaises(CredentialError) as ctx:
                get_api_key()
        self.assertEqual(ctx.exception.kind, "not_configured")
        self.assertIn("No OpenRouter API key found", str(ctx.exception))

    def test_keyring_failure_is_unavailable(self) -> None:
        completed = _completed(returncode=1, stderr="Cannot autolaunch D-Bus without X11 $DISPLAY\n")
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(credentials.shutil, "which", return_value="/usr/bin/secret-tool"), \
                mock.patch.object(credentials.subprocess, "run", return_value=completed):
            with self.assertRaises(CredentialError) as ctx:
                get_api_key()
        self.assertEqual(ctx.exception.kind, "unavailable")
        self.assertIn("GNOME Keyring lookup failed", str(ctx.exception))

    def test_op_ref_without_op_binary_is_unavailable(self) -> None:
        with mock.patch.dict(
            os.environ, {"OPENROUTER_OP_REF": "op://Private/item/field"}, clear=True
        ), mock.patch.object(credentials.shutil, "which", return_value=None):
            with self.assertRaises(CredentialError) as ctx:
                get_api_key()
        self.assertEqual(ctx.exception.kind, "unavailable")
        self.assertIn("1Password CLI", str(ctx.exception))

    def test_systemd_credential_read_error_falls_through(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(
                os.environ,
                {"CREDENTIALS_DIRECTORY": tmp, "OPENROUTER_API_KEY": "env-key"},
                clear=True,
            ), mock.patch.object(credentials.subprocess, "run") as run:
                self.assertEqual(get_api_key(), "env-key")
                run.assert_not_called()

    def test_keyring_lookup_exception_is_unavailable(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(
                    credentials.shutil, "which", return_value="/usr/bin/secret-tool"
                ), mock.patch.object(
                    credentials.subprocess,
                    "run",
                    side_effect=subprocess.TimeoutExpired("secret-tool", 10),
                ):
            with self.assertRaises(CredentialError) as ctx:
                get_api_key()
        self.assertEqual(ctx.exception.kind, "unavailable")
        self.assertIn("GNOME Keyring lookup failed", str(ctx.exception))

    def test_onepassword_failure_reason_and_empty_stderr_fallback(self) -> None:
        def which(name: str):
            return {"secret-tool": "/usr/bin/secret-tool", "op": "/usr/bin/op"}.get(name)

        for stderr_text, expected in (
            ("account is locked\n", "account is locked"),
            ("", "op exit 1"),
        ):
            with self.subTest(stderr=stderr_text):
                credentials.clear_cached_key()

                def fake_run(args, _stderr=stderr_text, **kwargs):
                    if args[0].endswith("secret-tool"):
                        return _completed(returncode=1)
                    return _completed(returncode=1, stderr=_stderr)

                with mock.patch.dict(
                    os.environ, {"OPENROUTER_OP_REF": "op://Private/item/field"}, clear=True
                ), mock.patch.object(credentials.shutil, "which", side_effect=which), \
                        mock.patch.object(credentials.subprocess, "run", side_effect=fake_run):
                    with self.assertRaises(CredentialError) as ctx:
                        get_api_key()
                self.assertEqual(ctx.exception.kind, "unavailable")
                self.assertIn(expected, str(ctx.exception))

    def test_onepassword_timeout_and_oserror_are_unavailable(self) -> None:
        def which(name: str):
            return "/usr/bin/op" if name == "op" else None

        for side_effect, expected in (
            (subprocess.TimeoutExpired("op", 20), "timed out"),
            (OSError("boom"), "boom"),
        ):
            with self.subTest(side_effect=type(side_effect).__name__):
                credentials.clear_cached_key()
                with mock.patch.dict(
                    os.environ, {"OPENROUTER_OP_REF": "op://Private/item/field"}, clear=True
                ), mock.patch.object(credentials.shutil, "which", side_effect=which), \
                        mock.patch.object(
                            credentials.subprocess, "run", side_effect=side_effect
                        ):
                    with self.assertRaises(CredentialError) as ctx:
                        get_api_key()
                self.assertEqual(ctx.exception.kind, "unavailable")
                self.assertIn(expected, str(ctx.exception))

    def test_success_is_cached_and_clear_forces_reresolution(self) -> None:
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "first"}, clear=True):
            self.assertEqual(get_api_key(), "first")
            os.environ["OPENROUTER_API_KEY"] = "second"
            self.assertEqual(get_api_key(), "first")
            credentials.clear_cached_key()
            self.assertEqual(get_api_key(), "second")


class ConfigKeyHandlingTests(unittest.TestCase):
    def test_strip_quotes(self) -> None:
        self.assertEqual(config._strip_quotes('"abc"'), "abc")
        self.assertEqual(config._strip_quotes("'abc'"), "abc")
        self.assertEqual(config._strip_quotes("abc"), "abc")
        self.assertEqual(config._strip_quotes('"'), '"')

    def test_key_in_env_file_is_not_exported_to_environment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp) / ".config" / "openrouter-tracker"
            config_dir.mkdir(parents=True)
            (config_dir / "config.env").write_text(
                "export OPENROUTER_API_KEY='file-key'\nOPENROUTER_REFRESH_INTERVAL=60\n",
                encoding="utf-8",
            )
            repo_root = Path(__file__).resolve().parent.parent
            script = (
                "import json, os\n"
                "from openrouter_tracker import config\n"
                "print(json.dumps({\n"
                "  'env_key': os.environ.get('OPENROUTER_API_KEY'),\n"
                "  'legacy': [(str(p), v) for p, v in config.LEGACY_KEY_FILES],\n"
                "  'interval': config.REFRESH_INTERVAL,\n"
                "}))\n"
            )
            env = {
                "HOME": tmp,
                "PATH": os.environ.get("PATH", ""),
                "PYTHONPATH": str(repo_root),
            }
            result = subprocess.run(
                [sys.executable, "-c", script],
                cwd=repo_root,
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            import json

            payload = json.loads(result.stdout)
        self.assertIsNone(payload["env_key"])
        self.assertEqual(len(payload["legacy"]), 1)
        self.assertEqual(payload["legacy"][0][1], "file-key")
        self.assertTrue(payload["legacy"][0][0].endswith("config.env"))
        self.assertEqual(payload["interval"], 60)


if __name__ == "__main__":
    unittest.main()
