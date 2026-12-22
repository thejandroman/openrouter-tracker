"""UI-state tests for the indicator, using lightweight Gtk/GLib/AppIndicator stubs.

Runs headless: no display, GNOME Shell, or PyGObject needed.
"""
from __future__ import annotations

import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock


class FakeIndicator:
    def __init__(self) -> None:
        self.labels: list[tuple[str, str]] = []
        self.status = None
        self.menu = None

    def set_status(self, status) -> None:
        self.status = status

    def set_icon_theme_path(self, path) -> None:
        pass

    def set_icon_full(self, name, description) -> None:
        pass

    def set_menu(self, menu) -> None:
        self.menu = menu

    def set_label(self, text, title="") -> None:
        self.labels.append((text, title))

    @property
    def last_label(self) -> str | None:
        return self.labels[-1][0] if self.labels else None


class FakeMenuItem:
    def __init__(self, label="", **_kwargs) -> None:
        self.label = label
        self._parent = None
        self._sensitive = True
        self._active = False
        self._handlers: dict[str, object] = {}

    def set_label(self, label) -> None:
        self.label = label

    def get_label(self) -> str:
        return self.label

    def set_sensitive(self, sensitive) -> None:
        self._sensitive = sensitive

    def connect(self, signal, callback) -> None:
        self._handlers[signal] = callback

    def set_active(self, active) -> None:
        self._active = active
        callback = self._handlers.get("toggled")
        if callback is not None:
            callback(self)

    def get_active(self) -> bool:
        return self._active

    def get_parent(self):
        return self._parent

    def show(self) -> None:
        pass


class FakeMenu:
    def __init__(self) -> None:
        self.children: list[FakeMenuItem] = []

    def append(self, item) -> None:
        self.children.append(item)
        item._parent = self

    def insert(self, item, position) -> None:
        self.children.insert(position, item)
        item._parent = self

    def remove(self, item) -> None:
        self.children.remove(item)
        item._parent = None

    def get_children(self):
        return list(self.children)

    def show_all(self) -> None:
        pass


def _install_gi_stubs() -> None:
    gi_module = types.ModuleType("gi")

    def require_version(name, version) -> None:
        if name == "AyatanaAppIndicator3":
            raise ValueError("Namespace AyatanaAppIndicator3 not available")

    gi_module.require_version = require_version

    def idle_add(fn, *args):
        fn(*args)
        return False

    glib = types.SimpleNamespace(
        idle_add=idle_add,
        timeout_add_seconds=lambda interval, fn: 0,
    )
    gtk = types.SimpleNamespace(
        Menu=FakeMenu,
        MenuItem=FakeMenuItem,
        SeparatorMenuItem=FakeMenuItem,
        CheckMenuItem=FakeMenuItem,
    )

    class AppIndicator:
        @staticmethod
        def new(ident, icon, category):
            return FakeIndicator()

    indicator_ns = types.SimpleNamespace(
        Indicator=AppIndicator,
        IndicatorCategory=types.SimpleNamespace(APPLICATION_STATUS="application-status"),
        IndicatorStatus=types.SimpleNamespace(ACTIVE="active"),
    )
    repository = types.ModuleType("gi.repository")
    repository.Gtk = gtk
    repository.GLib = glib
    repository.AppIndicator3 = indicator_ns
    gi_module.repository = repository

    sys.modules["gi"] = gi_module
    sys.modules["gi.repository"] = repository


_install_gi_stubs()

from openrouter_tracker import indicator  # noqa: E402
from openrouter_tracker.credentials import CredentialError  # noqa: E402


def usage_data(
    *,
    key_usage: float = 2.0,
    key_limit: float | None = 10.0,
    total_credits: float = 20.0,
    total_usage: float = 5.0,
    credits_403: bool = False,
) -> dict:
    key_data: dict = {"usage": key_usage, "limit": key_limit, "limit_remaining": None}
    if credits_403:
        credits = {"error": "HTTP 403: Forbidden"}
    else:
        credits = {"data": {"total_credits": total_credits, "total_usage": total_usage}}
    return {"key": {"data": key_data}, "credits": credits}


class IndicatorStateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.object(
            indicator, "AUTOSTART_FILE", Path(self._tmp.name) / "openrouter-tracker.desktop"
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.ind = indicator.OpenRouterIndicator()
        self.ind._latest_updated_at = time.time()

    def _last_graph_labels(self) -> list[str]:
        return [item.label for item in self.ind._graph_items]

    def test_shows_lower_of_account_balance_and_key_remaining(self) -> None:
        # Account balance = 20 - 5 = 15; key remaining = 10 - 2 = 8 -> effective 8.
        self.ind._update_ui(usage_data(), [])
        self.assertEqual(self.ind.indicator.last_label, "$8.00")
        self.assertEqual(self.ind.balance_item.label, "Balance: $8.00")
        self.assertEqual(self.ind.account_balance_item.label, "Account balance: $15.00")
        self.assertEqual(self.ind.key_balance_item.label, "API key remaining: $8.00")
        self.assertEqual(self.ind.spent_item.label, "API key usage: $2.00")
        self.assertIsNone(self.ind._status_error)
        self.assertEqual(self.ind.updated_item.label, "Updated: 0s ago")

    def test_unlimited_key_shows_account_balance(self) -> None:
        self.ind._update_ui(usage_data(key_limit=None, total_credits=12.5, total_usage=2.5), [])
        self.assertEqual(self.ind.indicator.last_label, "$10.00")
        self.assertEqual(self.ind.key_balance_item.label, "API key remaining: unavailable")

    def test_credits_403_falls_back_to_key_remaining(self) -> None:
        self.ind._update_ui(usage_data(credits_403=True), [])
        self.assertEqual(self.ind.indicator.last_label, "$8.00")
        self.assertEqual(self.ind.account_balance_item.label, "Account balance: unavailable")

    def test_fetch_failure_after_success_keeps_last_balance_marked_stale(self) -> None:
        self.ind._update_ui(usage_data(), [])
        self.ind._update_ui(None, None, None, "HTTP 503: Service Unavailable")
        self.assertEqual(self.ind.indicator.last_label, "$8.00*")
        self.assertEqual(self.ind.balance_item.label, "Balance: $8.00")
        self.assertEqual(self.ind._status_error, "fetch failed")
        self.assertIn("fetch failed", self.ind.updated_item.label)
        self.assertEqual(self.ind._last_error_detail, "HTTP 503: Service Unavailable")

    def test_credential_failure_after_success_keeps_last_balance_marked_stale(self) -> None:
        self.ind._update_ui(usage_data(), [])
        self.ind._update_ui(
            None, None, CredentialError("keyring locked", kind="unavailable"), None
        )
        self.assertEqual(self.ind.indicator.last_label, "$8.00*")
        self.assertEqual(self.ind._status_error, "key store unavailable")
        self.assertIn("key store unavailable", self.ind.updated_item.label)

    def test_not_configured_first_run_says_no_key(self) -> None:
        self.ind._latest_updated_at = None
        self.ind._update_ui(
            None, None, CredentialError("No OpenRouter API key found.", kind="not_configured"), None
        )
        self.assertEqual(self.ind.indicator.last_label, "No key")
        self.assertEqual(self.ind.balance_item.label, "Balance: no API key")
        self.assertEqual(self.ind.account_balance_item.label, "Account balance: no API key")
        self.assertEqual(self.ind.key_balance_item.label, "API key remaining: no API key")
        self.assertEqual(self.ind.spent_item.label, "API key usage: no API key")
        self.assertEqual(self.ind.updated_item.label, "Updated: no API key")
        self.assertIn("no data yet", self.ind._graph_placeholder.label)

    def test_key_store_unavailable_first_run_says_key_error(self) -> None:
        self.ind._latest_updated_at = None
        self.ind._update_ui(
            None, None, CredentialError("1Password is locked", kind="unavailable"), None
        )
        self.assertEqual(self.ind.indicator.last_label, "Key error")
        self.assertEqual(self.ind.balance_item.label, "Balance: key store unavailable")
        self.assertEqual(self.ind.updated_item.label, "Updated: key store unavailable")
        self.assertIn("1Password is locked", self.ind._last_error_detail)

    def test_offline_first_run_says_offline(self) -> None:
        self.ind._latest_updated_at = None
        self.ind._update_ui(None, None, None, "timed out")
        self.assertEqual(self.ind.indicator.last_label, "Offline")
        self.assertEqual(self.ind.balance_item.label, "Balance: fetch failed")
        self.assertEqual(self.ind.updated_item.label, "Updated: fetch failed")
        self.assertEqual(self.ind._last_error_detail, "timed out")

    def test_recovery_clears_stale_marker_and_error(self) -> None:
        self.ind._update_ui(usage_data(), [])
        self.ind._update_ui(None, None, None, "timed out")
        self.assertEqual(self.ind.indicator.last_label, "$8.00*")
        self.ind._update_ui(usage_data(key_limit=3.0, key_usage=1.0), [])
        self.assertEqual(self.ind.indicator.last_label, "$2.00")
        self.assertIsNone(self.ind._status_error)
        self.assertIsNone(self.ind._last_error_detail)
        self.assertEqual(self.ind.updated_item.label, "Updated: 0s ago")

    def test_usage_graph_placeholder_distinguishes_fetch_failure(self) -> None:
        self.ind._update_ui(usage_data(), None)
        self.assertIn("fetch failed", self.ind._graph_placeholder.label)
        self.ind._update_ui(usage_data(), [])
        self.assertIn("needs management key", self.ind._graph_placeholder.label)

    def test_usage_graph_renders_per_model_totals(self) -> None:
        activity = [
            {"date": "2026-12-20", "model": "openai/gpt-4o", "usage": 0.5},
            {"date": "2026-12-21", "model": "openai/gpt-4o", "usage": 0.25},
            {"date": "2026-12-21", "model": "anthropic/haiku", "usage": 1.0},
        ]
        self.ind._update_ui(usage_data(), activity)
        labels = self._last_graph_labels()
        self.assertTrue(any("openai/gpt-4o" in label and "$0.75" in label for label in labels))
        self.assertTrue(any("anthropic/haiku" in label and "$1.00" in label for label in labels))
        self.assertTrue(labels[-1].endswith("Total: $1.75"))


if __name__ == "__main__":
    unittest.main()
