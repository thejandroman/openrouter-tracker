#!/usr/bin/env python3
"""OpenRouter API client for credit/usage data."""
import json
import urllib.error
import urllib.request
from typing import Any

from openrouter_tracker.config import OPENROUTER_BASE_URL
from openrouter_tracker.credentials import (
    CredentialError,
    clear_cached_key,
    get_api_key,
)


class FetchError(RuntimeError):
    """Raised when the OpenRouter API could not be reached or returned an error."""


def _fetch_json(path: str, *, optional: bool = False) -> Any:
    # May raise CredentialError; callers handle it separately from fetch errors.
    api_key = get_api_key()
    try:
        req = urllib.request.Request(
            f"{OPENROUTER_BASE_URL}{path}",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        if optional and exc.code in {401, 403, 404}:
            return {"error": f"HTTP {exc.code}: {exc.reason}"}
        if exc.code == 401:
            # The cached key was rejected; re-resolve it on the next poll so a
            # rotated key in the secret store is picked up without a restart.
            clear_cached_key()
        raise FetchError(f"HTTP {exc.code}: {exc.reason}") from exc
    except Exception as exc:
        raise FetchError(str(exc) or exc.__class__.__name__) from exc


def fetch_usage() -> dict[str, Any]:
    """Fetch current key limits plus account-level credits when available."""
    key_data = _fetch_json("/api/v1/key")
    try:
        credits_data = _fetch_json("/api/v1/credits", optional=True)
    except FetchError:
        # Account credits are a bonus; keep showing key remaining if it fails.
        credits_data = None
    return {
        "key": key_data,
        "credits": credits_data,
    }


def fetch_keys() -> list[dict[str, Any]] | None:
    """Fetch the account's API keys with their limits and usage.

    Requires a Management key that can read API keys (``API keys -> Read
    Only`` for a Custom key; HTTP 403 otherwise). Returns ``None`` if the
    request failed or the key lacks access, or the list of key objects
    (possibly empty).
    """
    try:
        data = _fetch_json("/api/v1/keys", optional=True)
    except (CredentialError, FetchError):
        return None
    if isinstance(data, dict):
        if "error" in data:
            return None
        rows = data.get("data")
    else:
        rows = data
    if not isinstance(rows, list):
        return None
    return [row for row in rows if isinstance(row, dict)]


def fetch_activity() -> list[dict[str, Any]] | None:
    """Fetch per-model, per-day activity rows for the last 30 completed UTC days.

    Requires a Management key (HTTP 403 for inference-only keys). Each row
    contains ``date`` (YYYY-MM-DD), ``model``, ``usage`` (cost in USD),
    ``requests``, and token counts. Returns ``None`` if the request failed,
    or an empty list if the key lacks access but the call succeeded.
    """
    try:
        data = _fetch_json("/api/v1/activity", optional=True)
    except (CredentialError, FetchError):
        return None
    rows = data.get("data") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return []
    return rows
