#!/usr/bin/env python3
"""Resolve the OpenRouter API key from an OS secret store.

Lookup order (first hit wins):

1. systemd encrypted credential: ``$CREDENTIALS_DIRECTORY/openrouter_api_key``
   (when launched by systemd with ``LoadCredentialEncrypted=...``)
2. ``OPENROUTER_API_KEY`` in the process environment (manual runs only; values
   found in ``.env`` / ``config.env`` are *not* treated as this source)
3. GNOME Keyring via ``secret-tool`` (service ``openrouter-tracker``,
   username ``api-key``)
4. 1Password CLI via ``op read`` when ``OPENROUTER_OP_REF`` is set
5. Legacy plaintext ``.env`` / ``config.env`` (deprecated; warns on stderr)

A successfully resolved key is cached in memory for the rest of the process.
Failed lookups are retried on the next poll, so storing the key after the app
has started takes effect without a restart.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from openrouter_tracker import config

SECRET_TOOL_SERVICE = "openrouter-tracker"
SECRET_TOOL_USERNAME = "api-key"
_SECRET_TOOL_TIMEOUT_SECONDS = 10
_OP_TIMEOUT_SECONDS = 20

_cached_key: str | None = None
_cached_source: str | None = None


class CredentialError(RuntimeError):
    """Raised when no usable OpenRouter API key can be resolved.

    ``kind`` is ``"not_configured"`` when nothing was found anywhere, or
    ``"unavailable"`` when a configured store (keyring, 1Password, systemd
    credential) could not be read, for example because it is locked.
    """

    def __init__(self, message: str, *, kind: str = "not_configured") -> None:
        super().__init__(message)
        self.kind = kind


def clear_cached_key() -> None:
    """Forget the cached key so the next lookup re-resolves it."""
    global _cached_key, _cached_source
    _cached_key = None
    _cached_source = None


def key_source() -> str | None:
    """Where the cached key came from (for logging/debugging)."""
    return _cached_source


def _clean(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip()
    return value or None


def _first_line(text: str | None) -> str:
    lines = (text or "").strip().splitlines()
    return lines[0] if lines else ""


def _systemd_credential() -> str | None:
    directory = os.getenv("CREDENTIALS_DIRECTORY")
    if not directory:
        return None
    try:
        return _clean((Path(directory) / "openrouter_api_key").read_text(encoding="utf-8"))
    except OSError:
        return None


def _keyring_lookup() -> tuple[str | None, tuple[str, str] | None]:
    binary = shutil.which("secret-tool")
    if not binary:
        return None, None
    try:
        proc = subprocess.run(
            [
                binary,
                "lookup",
                "service",
                SECRET_TOOL_SERVICE,
                "username",
                SECRET_TOOL_USERNAME,
            ],
            capture_output=True,
            text=True,
            timeout=_SECRET_TOOL_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, ("unavailable", f"GNOME Keyring lookup failed: {exc}")
    if proc.returncode == 0:
        return _clean(proc.stdout), None
    stderr = _first_line(proc.stderr)
    if proc.returncode == 1 and not stderr:
        # secret-tool exits 1 with no output simply when no item matches.
        return None, None
    return None, (
        "unavailable",
        f"GNOME Keyring lookup failed: {stderr or f'secret-tool exit {proc.returncode}'}",
    )


def _onepassword_lookup() -> tuple[str | None, tuple[str, str] | None]:
    ref = _clean(os.getenv("OPENROUTER_OP_REF"))
    if not ref:
        return None, None
    binary = shutil.which("op")
    if not binary:
        return None, (
            "unavailable",
            "OPENROUTER_OP_REF is set but the 1Password CLI (op) is not installed",
        )
    try:
        proc = subprocess.run(
            [binary, "read", ref],
            capture_output=True,
            text=True,
            timeout=_OP_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return None, (
            "unavailable",
            "1Password CLI timed out (is the 1Password app unlocked?)",
        )
    except OSError as exc:
        return None, ("unavailable", f"1Password CLI failed: {exc}")
    if proc.returncode == 0:
        return _clean(proc.stdout), None
    reason = _first_line(proc.stderr) or f"op exit {proc.returncode}"
    return None, ("unavailable", f"1Password CLI failed: {reason}")


def _legacy_env_file_lookup() -> tuple[str | None, str | None]:
    for path, value in config.LEGACY_KEY_FILES:
        key = _clean(value)
        if key:
            return key, str(path)
    return None, None


def _resolve() -> tuple[str | None, str | None, list[tuple[str, str]]]:
    problems: list[tuple[str, str]] = []

    key = _systemd_credential()
    if key:
        return key, "systemd credential", problems

    key = _clean(os.getenv("OPENROUTER_API_KEY"))
    if key:
        return key, "environment", problems

    key, problem = _keyring_lookup()
    if key:
        return key, "GNOME Keyring", problems
    if problem:
        problems.append(problem)

    key, problem = _onepassword_lookup()
    if key:
        return key, "1Password", problems
    if problem:
        problems.append(problem)

    key, path = _legacy_env_file_lookup()
    if key:
        print(
            "Warning: OPENROUTER_API_KEY is being read from a plaintext file "
            f"({path}). Move it to GNOME Keyring or 1Password; see the "
            "README section 'Providing the API key'.",
            file=sys.stderr,
        )
        return key, f"plaintext file {path}", problems

    return None, None, problems


def get_api_key() -> str:
    """Return the OpenRouter API key or raise :class:`CredentialError`."""
    global _cached_key, _cached_source
    if _cached_key:
        return _cached_key

    key, source, problems = _resolve()
    if key:
        _cached_key = key
        _cached_source = source
        return key

    unavailable = [message for kind, message in problems if kind == "unavailable"]
    if unavailable:
        raise CredentialError(
            "OpenRouter API key store unavailable: " + "; ".join(unavailable),
            kind="unavailable",
        )
    raise CredentialError(
        "No OpenRouter API key found. Store one in GNOME Keyring, point "
        "OPENROUTER_OP_REF at a 1Password item, or provide a systemd "
        "credential; see the README section 'Providing the API key'.",
        kind="not_configured",
    )
