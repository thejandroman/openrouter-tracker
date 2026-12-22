"""UI-state tests for the indicator, using lightweight Gtk/GLib/AppIndicator stubs.

Runs headless: no display, GNOME Shell, or PyGObject needed.
"""
from __future__ import annotations

import datetime as _dt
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


class FakeMenuItem:
    def __init__(self, label="", **_kwargs) -> None:
        self.label = label
        self._parent = None
        self._sensitive = True
        self._active = False
        self._visible = True
        self._handlers: dict[str, object] = {}

    def set_label(self, label) -> None:
        self.label = label

    def get_label(self) -> str:
        return self.label

    def set_sensitive(self, sensitive) -> None:
        self._sensitive = sensitive

    def set_visible(self, visible) -> None:
        self._visible = visible

    def get_visible(self) -> bool:
        return self._visible

    def get_sensitive(self) -> bool:
        return self._sensitive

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


class FakeTextBuffer:
    def __init__(self) -> None:
        self.text = ""

    def set_text(self, text) -> None:
        self.text = text


class FakeTextView:
    def __init__(self, buffer=None, editable=True, monospace=False) -> None:
        self.buffer = buffer
        self.editable = editable
        self.monospace = monospace


class FakeScrolledWindow:
    def __init__(self) -> None:
        self.child = None

    def add(self, widget) -> None:
        self.child = widget


class FakeWindow:
    def __init__(self, title="") -> None:
        self.title = title
        self.children: list[object] = []
        self.shown = False
        self.size = None

    def set_default_size(self, width, height) -> None:
        self.size = (width, height)

    def add(self, child) -> None:
        self.children.append(child)

    def show_all(self) -> None:
        self.shown = True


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
    def main() -> None:
        pass

    def main_quit() -> None:
        pass

    gtk = types.SimpleNamespace(
        Menu=FakeMenu,
        MenuItem=FakeMenuItem,
        SeparatorMenuItem=FakeMenuItem,
        CheckMenuItem=FakeMenuItem,
        Window=FakeWindow,
        ScrolledWindow=FakeScrolledWindow,
        TextBuffer=FakeTextBuffer,
        TextView=FakeTextView,
        main=main,
        main_quit=main_quit,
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

    def _detail_rows_visible(self) -> list[bool]:
        return [
            self.ind.account_balance_item.get_visible(),
            self.ind.key_balance_item.get_visible(),
            self.ind.spent_item.get_visible(),
        ]

    # --- top bar label -----------------------------------------------------

    def test_no_balance_label_is_set_in_the_top_bar(self) -> None:
        self.ind._update_ui(usage_data(), [])
        self.ind._update_ui(None, None, None, None, "timed out")
        self.ind._update_ui(usage_data(), [])
        self.assertEqual(self.ind.indicator.labels, [])

    # --- balance rows ------------------------------------------------------

    def test_limited_key_shows_effective_balance_plus_breakdown(self) -> None:
        # Account balance = 20 - 5 = 15; key remaining = 10 - 2 = 8 -> Balance 8.
        self.ind._update_ui(usage_data(), [])
        self.assertEqual(self.ind.balance_item.label, "Balance: $8.00")
        self.assertEqual(self.ind.account_balance_item.label, "Account balance: $15.00")
        self.assertEqual(self.ind.key_balance_item.label, "API key remaining: $8.00")
        self.assertEqual(self.ind.spent_item.label, "API key usage: $2.00")
        self.assertEqual(self._detail_rows_visible(), [True, True, True])
        self.assertIsNone(self.ind._status_error)
        self.assertEqual(self.ind.updated_item.label, "Updated: 0s ago")

    def test_unlimited_or_management_key_shows_only_balance_row(self) -> None:
        # Key has no limit (e.g. a read-only management key): Balance is the
        # account balance and the key-specific rows are hidden.
        self.ind._update_ui(usage_data(key_limit=None, total_credits=12.5, total_usage=2.5), [])
        self.assertEqual(self.ind.balance_item.label, "Balance: $10.00")
        self.assertEqual(self._detail_rows_visible(), [False, False, False])

    def test_limited_key_after_unlimited_key_restores_breakdown_rows(self) -> None:
        self.ind._update_ui(usage_data(key_limit=None), [])
        self.assertEqual(self._detail_rows_visible(), [False, False, False])
        self.ind._update_ui(usage_data(), [])
        self.assertEqual(self._detail_rows_visible(), [True, True, True])
        self.assertEqual(self.ind.balance_item.label, "Balance: $8.00")

    def test_limit_remaining_field_is_used_when_present(self) -> None:
        data = {
            "key": {"data": {"limit": 10.0, "limit_remaining": 4.5, "usage": 2.0}},
            "credits": {"data": {"total_credits": 20.0, "total_usage": 5.0}},
        }
        self.ind._update_ui(data, [], [])
        self.assertEqual(self.ind.key_balance_item.label, "API key remaining: $4.50")
        self.assertEqual(self.ind.balance_item.label, "Balance: $4.50")

    def test_credits_403_falls_back_to_key_remaining(self) -> None:
        self.ind._update_ui(usage_data(credits_403=True), [])
        self.assertEqual(self.ind.balance_item.label, "Balance: $8.00")
        self.assertEqual(self.ind.account_balance_item.label, "Account balance: unavailable")
        self.assertEqual(self._detail_rows_visible(), [True, True, True])

    # --- per-key budget lines ---------------------------------------------

    def test_keys_section_lists_each_key_with_budget_info(self) -> None:
        keys = [
            {
                "name": "openwork",
                "hash": "ebbbbbbbbbbb",
                "limit": 10.0,
                "limit_remaining": 9.89,
                "limit_reset": "monthly",
                "usage": 0.109,
                "usage_monthly": 0.109,
            },
            {
                "name": "autogpt",
                "hash": "1f8aaaa",
                "limit": None,
                "limit_remaining": None,
                "limit_reset": None,
                "usage": 1.18,
            },
        ]
        self.ind._update_ui(usage_data(), [], keys)
        labels = [item.label for item in self.ind._key_items]
        self.assertEqual(len(labels), 2)
        self.assertIn("openwork", labels[0])
        self.assertIn("$0.11 / $10.00 Monthly", labels[0])
        self.assertIn("$9.89 remaining", labels[0])
        self.assertIn("resets ", labels[0])
        self.assertEqual(labels[1], "autogpt · no key limit · $1.18 used")
        # Displayed directly under the Keys header, in API order and before
        # the fixed separator that precedes the Usage section.
        visible = [c.label for c in self.ind.menu.get_children() if c.get_visible()]
        start = visible.index("Keys") + 1
        self.assertEqual(visible[start : start + len(labels)], labels)
        self.assertFalse(self.ind._keys_placeholder.get_visible())
        children = self.ind.menu.get_children()
        self.assertLess(
            children.index(self.ind._key_slots[0]), children.index(self.ind.sep_graph)
        )
        self.assertLess(
            children.index(self.ind.sep_graph), children.index(self.ind.graph_header_item)
        )

    def test_keys_unavailable_placeholder_and_empty_listing(self) -> None:
        self.ind._update_ui(usage_data(), [], None)
        self.assertIn("Keys: unavailable", self.ind._keys_placeholder.label)
        self.assertIn("API keys", self.ind._keys_placeholder.label)
        self.assertTrue(self.ind._keys_placeholder.get_visible())
        self.assertEqual(self.ind._key_items, [])
        self.ind._update_ui(usage_data(), [], [])
        self.assertEqual(self.ind._key_items, [])
        self.assertEqual(self.ind._keys_placeholder.label, "No API keys found")
        self.assertTrue(self.ind._keys_placeholder.get_visible())

    def test_keys_overflow_beyond_slot_pool_shows_more_hint(self) -> None:
        keys = [
            {"name": f"key{i:02d}", "limit": None, "usage": 1.0} for i in range(25)
        ]
        self.ind._update_ui(usage_data(), [], keys)
        labels = [item.label for item in self.ind._key_items]
        self.assertEqual(len(labels), self.ind._MAX_KEY_SLOTS)
        self.assertEqual(labels[-1], "+5 more keys — click Keys to view all")
        self.assertEqual(labels[0], "key00 · no key limit · $1.00 used")
        self.assertEqual(labels[-2], "key18 · no key limit · $1.00 used")

    def test_unavailable_balance_when_account_and_key_unknown(self) -> None:
        self.ind._update_ui(usage_data(key_limit=None, credits_403=True), [])
        self.assertEqual(self.ind.balance_item.label, "Balance: unavailable")
        self.assertEqual(self._detail_rows_visible(), [False, False, False])
        self.assertEqual(self.ind._as_amount("not-a-number"), 0.0)
        self.assertEqual(self.ind._as_amount(None), 0.0)

    # --- poll / refresh / lifecycle / autostart ----------------------------

    def test_poll_success_fetches_all_endpoints_and_updates_ui(self) -> None:
        def fake_fetch_usage():
            self.ind._stop.set()
            return usage_data()

        with mock.patch.object(
            indicator, "fetch_usage", side_effect=fake_fetch_usage
        ), mock.patch.object(indicator, "fetch_activity", return_value=[]) as fetch_act, \
                mock.patch.object(indicator, "fetch_keys", return_value=[]) as fetch_keys:
            self.ind._poll()
        fetch_act.assert_called_once_with()
        fetch_keys.assert_called_once_with()
        self.assertEqual(self.ind.balance_item.label, "Balance: $8.00")
        self.assertIsNotNone(self.ind._latest_updated_at)
        self.assertIsNotNone(self.ind._latest_raw)
        self.assertEqual(self.ind.refresh_item.label, "Refresh now")
        self.assertTrue(self.ind.refresh_item.get_sensitive())

    def test_poll_credential_error_skips_other_calls(self) -> None:
        def fake_fetch_usage():
            self.ind._stop.set()
            raise CredentialError("store locked", kind="unavailable")

        with mock.patch.object(
            indicator, "fetch_usage", side_effect=fake_fetch_usage
        ), mock.patch.object(indicator, "fetch_activity") as fetch_act, \
                mock.patch.object(indicator, "fetch_keys") as fetch_keys:
            self.ind._poll()
        fetch_act.assert_not_called()
        fetch_keys.assert_not_called()
        self.assertEqual(self.ind.balance_item.label, "Balance: key store unavailable")
        self.assertEqual(self.ind._last_error_detail, "store locked")

    def test_poll_fetch_error_and_unexpected_error(self) -> None:
        for exc, expected_detail in (
            (indicator.FetchError("HTTP 500: oops"), "HTTP 500: oops"),
            (RuntimeError("surprise"), "surprise"),
        ):
            with self.subTest(exc=type(exc).__name__):
                self.ind._stop.clear()
                self.ind._latest_updated_at = None
                self.ind._last_balance_text = None

                def fake_fetch_usage(exc=exc):
                    self.ind._stop.set()
                    raise exc

                with mock.patch.object(
                    indicator, "fetch_usage", side_effect=fake_fetch_usage
                ), mock.patch.object(indicator, "fetch_activity"), \
                        mock.patch.object(indicator, "fetch_keys"):
                    self.ind._poll()
                self.assertEqual(self.ind.balance_item.label, "Balance: fetch failed")
                self.assertEqual(self.ind._last_error_detail, expected_detail)
                self.assertEqual(self.ind._status_error, "fetch failed")

    def test_poll_wait_branches_after_successful_fetch(self) -> None:
        for wake in (True, False):
            with self.subTest(wake=wake):
                self.ind._stop.clear()
                self.ind._refresh_requested.clear()
                self.ind._latest_updated_at = time.time()

                def fake_wait(timeout, _wake=wake):
                    self.ind._stop.set()
                    return _wake

                with mock.patch.object(
                    indicator, "fetch_usage", return_value=usage_data()
                ) as fetch_usage, mock.patch.object(
                    indicator, "fetch_activity", return_value=[]
                ), mock.patch.object(indicator, "fetch_keys", return_value=[]), \
                        mock.patch.object(
                            self.ind._refresh_requested, "wait", side_effect=fake_wait
                        ):
                    self.ind._poll()
                fetch_usage.assert_called_once()
                self.assertFalse(self.ind._refresh_requested.is_set())

    def test_refresh_state_and_manual_refresh_request(self) -> None:
        self.ind._set_refresh_state(True)
        self.assertEqual(self.ind.refresh_item.label, "Refreshing...")
        self.assertFalse(self.ind.refresh_item.get_sensitive())
        self.ind._set_refresh_state(False)
        self.assertEqual(self.ind.refresh_item.label, "Refresh now")
        self.assertTrue(self.ind.refresh_item.get_sensitive())
        self.ind._request_refresh()
        self.assertTrue(self.ind._refresh_requested.is_set())
        self.assertEqual(self.ind.updated_item.label, "Updated: refreshing...")
        # When stopped, refresh requests are ignored.
        self.ind._refresh_requested.clear()
        self.ind._stop.set()
        self.ind._request_refresh()
        self.assertFalse(self.ind._refresh_requested.is_set())
        self.ind._stop.clear()

    def test_tick_updated_age_states(self) -> None:
        self.ind._latest_updated_at = None
        self.assertIs(self.ind._tick_updated_age(), True)
        self.assertEqual(self.ind.updated_item.label, "Updated: --")
        self.ind._status_error = "no API key"
        self.assertEqual(self.ind._tick_updated_age(), True)
        self.assertEqual(self.ind.updated_item.label, "Updated: no API key")
        self.ind._latest_updated_at = time.time()
        self.assertEqual(self.ind._tick_updated_age(), True)
        self.assertIn("no API key", self.ind.updated_item.label)
        self.ind._stop.set()
        self.assertIs(self.ind._tick_updated_age(), False)
        self.ind._stop.clear()

    def test_show_raw_window_displays_data_and_last_error(self) -> None:
        self.ind._latest_raw = {"key": {"data": {"usage": 1}}}
        self.ind._last_error_detail = "HTTP 503: down"
        self.ind._show_raw(None)
        win = self.ind._raw_window
        self.assertEqual(win.title, "OpenRouter Raw Usage (last fetch)")
        self.assertTrue(win.shown)
        text = win.children[0].child.buffer.text
        self.assertIn("Last error: HTTP 503: down", text)
        self.assertIn('"usage": 1', text)

    def test_show_raw_window_without_data_shows_error_or_placeholder(self) -> None:
        self.ind._latest_raw = None
        self.ind._last_error_detail = "no API key"
        self.ind._show_raw(None)
        self.assertEqual(self.ind._raw_window.children[0].child.buffer.text, "no API key")
        self.ind._last_error_detail = None
        self.ind._show_raw(None)
        self.assertEqual(self.ind._raw_window.children[0].child.buffer.text, "No data yet")

    def test_quit_and_open_dashboard(self) -> None:
        with mock.patch.object(indicator.Gtk, "main_quit") as main_quit:
            self.ind._quit(None)
        main_quit.assert_called_once_with()
        with mock.patch.object(indicator.webbrowser, "open") as open_browser:
            self.ind._open_dashboard(None)
        open_browser.assert_called_once_with(
            f"{indicator.OPENROUTER_BASE_URL}/settings/credits"
        )

    def test_run_starts_thread_and_joins(self) -> None:
        with mock.patch.object(self.ind._thread, "start") as start, \
                mock.patch.object(self.ind._thread, "join") as join, \
                mock.patch.object(
                    indicator.Gtk, "main", side_effect=lambda: self.ind._stop.set()
                ):
            self.ind.run()
        start.assert_called_once_with()
        join.assert_called_once_with(timeout=5)
        self.assertTrue(self.ind._stop.is_set())

    def test_autostart_enabled_returns_false_on_read_error(self) -> None:
        autostart = Path(self._tmp.name) / "openrouter-tracker.desktop"
        autostart.write_text("normal\n", encoding="utf-8")
        with mock.patch.object(indicator, "AUTOSTART_FILE", autostart), \
                mock.patch.object(Path, "read_text", side_effect=OSError("denied")):
            self.assertFalse(self.ind._autostart_is_enabled())

    def test_autostart_enabled_variants(self) -> None:
        autostart = Path(self._tmp.name) / "openrouter-tracker.desktop"
        with mock.patch.object(indicator, "AUTOSTART_FILE", autostart):
            autostart.write_text(
                "[Desktop Entry]\nName=OpenRouter Tracker\n", encoding="utf-8"
            )
            self.assertTrue(self.ind._autostart_is_enabled())
            autostart.write_text("X-GNOME-Autostart-enabled=false\n", encoding="utf-8")
            self.assertFalse(self.ind._autostart_is_enabled())
            autostart.write_text("Hidden=true\n", encoding="utf-8")
            self.assertFalse(self.ind._autostart_is_enabled())

    def test_install_autostart_success_and_failure(self) -> None:
        with mock.patch.object(indicator.subprocess, "run") as run:
            self.ind.autostart_item.set_active(True)
        run.assert_called_once()
        self.assertEqual(
            run.call_args.args[0],
            [sys.executable, str(indicator.PROJECT_ROOT / "install_autostart.py")],
        )
        self.assertEqual(self.ind.updated_item.label, "Updated: startup enabled")
        self.assertTrue(self.ind.autostart_item.get_active())

        with mock.patch.object(
            indicator.subprocess,
            "run",
            side_effect=indicator.subprocess.CalledProcessError(
                1, ["x"], output="", stderr="denied"
            ),
        ):
            self.ind.autostart_item.set_active(True)
        self.assertFalse(self.ind.autostart_item.get_active())
        self.assertEqual(self.ind.updated_item.label, "Updated: startup install failed")
        self.assertEqual(self.ind._latest_raw, {"autostart_error": "denied"})

    def test_disable_autostart_success_and_failure(self) -> None:
        autostart = Path(self._tmp.name) / "openrouter-tracker.desktop"
        autostart.write_text("x", encoding="utf-8")
        self.ind.autostart_item._active = True
        with mock.patch.object(indicator, "AUTOSTART_FILE", autostart):
            self.ind.autostart_item.set_active(False)
        self.assertFalse(autostart.exists())
        self.assertEqual(self.ind.updated_item.label, "Updated: startup disabled")

        autostart.write_text("x", encoding="utf-8")
        self.ind.autostart_item._active = True
        with mock.patch.object(indicator, "AUTOSTART_FILE", autostart), \
                mock.patch.object(Path, "unlink", side_effect=OSError("read only")):
            self.ind.autostart_item.set_active(False)
        self.assertTrue(self.ind.autostart_item.get_active())
        self.assertEqual(self.ind.updated_item.label, "Updated: startup disable failed")
        self.assertEqual(self.ind._latest_raw, {"autostart_error": "read only"})

    # --- clickable headers -------------------------------------------------

    def test_balance_keys_usage_rows_open_matching_openrouter_pages(self) -> None:
        with mock.patch.object(indicator.webbrowser, "open") as open_browser:
            for item in (
                self.ind.balance_item,
                self.ind.keys_header_item,
                self.ind.graph_header_item,
            ):
                item._handlers["activate"](item)
        self.assertEqual(
            [call.args[0] for call in open_browser.call_args_list],
            [
                f"{indicator.OPENROUTER_BASE_URL}/settings/credits",
                f"{indicator.OPENROUTER_BASE_URL}/workspaces/default/keys",
                f"{indicator.OPENROUTER_BASE_URL}/workspaces/default/activity",
            ],
        )

    # --- failure states ----------------------------------------------------

    def test_fetch_failure_after_success_marks_balance_stale(self) -> None:
        self.ind._update_ui(usage_data(), [])
        self.ind._update_ui(None, None, None, None, "HTTP 503: Service Unavailable")
        self.assertEqual(self.ind.balance_item.label, "Balance: $8.00 (stale)")
        self.assertEqual(self.ind.account_balance_item.label, "Account balance: $15.00")
        self.assertEqual(self.ind._status_error, "fetch failed")
        self.assertIn("fetch failed", self.ind.updated_item.label)
        self.assertEqual(self.ind._last_error_detail, "HTTP 503: Service Unavailable")

    def test_credential_failure_after_success_marks_balance_stale(self) -> None:
        self.ind._update_ui(usage_data(), [])
        self.ind._update_ui(
            None, None, None, CredentialError("keyring locked", kind="unavailable"), None
        )
        self.assertEqual(self.ind.balance_item.label, "Balance: $8.00 (stale)")
        self.assertEqual(self.ind._status_error, "key store unavailable")
        self.assertIn("key store unavailable", self.ind.updated_item.label)

    def test_repeated_failures_do_not_stack_stale_suffix(self) -> None:
        self.ind._update_ui(usage_data(), [])
        self.ind._update_ui(None, None, None, None, "timed out")
        self.ind._update_ui(None, None, None, None, "timed out")
        self.assertEqual(self.ind.balance_item.label, "Balance: $8.00 (stale)")

    def test_not_configured_first_run(self) -> None:
        self.ind._latest_updated_at = None
        self.ind._update_ui(
            None,
            None,
            None,
            CredentialError("No OpenRouter API key found.", kind="not_configured"),
            None,
        )
        self.assertEqual(self.ind.balance_item.label, "Balance: no API key")
        self.assertEqual(self._detail_rows_visible(), [False, False, False])
        self.assertEqual(self.ind.updated_item.label, "Updated: no API key")
        self.assertIn("no data yet", self.ind._graph_placeholder.label)

    def test_key_store_unavailable_first_run(self) -> None:
        self.ind._latest_updated_at = None
        self.ind._update_ui(
            None, None, None, CredentialError("1Password is locked", kind="unavailable"), None
        )
        self.assertEqual(self.ind.balance_item.label, "Balance: key store unavailable")
        self.assertEqual(self._detail_rows_visible(), [False, False, False])
        self.assertEqual(self.ind.updated_item.label, "Updated: key store unavailable")
        self.assertIn("1Password is locked", self.ind._last_error_detail)

    def test_offline_first_run(self) -> None:
        self.ind._latest_updated_at = None
        self.ind._update_ui(None, None, None, None, "timed out")
        self.assertEqual(self.ind.balance_item.label, "Balance: fetch failed")
        self.assertEqual(self._detail_rows_visible(), [False, False, False])
        self.assertEqual(self.ind.updated_item.label, "Updated: fetch failed")
        self.assertEqual(self.ind._last_error_detail, "timed out")

    def test_recovery_clears_stale_marker_and_error(self) -> None:
        self.ind._update_ui(usage_data(), [])
        self.ind._update_ui(None, None, None, None, "timed out")
        self.assertEqual(self.ind.balance_item.label, "Balance: $8.00 (stale)")
        self.ind._update_ui(usage_data(key_limit=3.0, key_usage=1.0), [])
        self.assertEqual(self.ind.balance_item.label, "Balance: $2.00")
        self.assertIsNone(self.ind._status_error)
        self.assertIsNone(self.ind._last_error_detail)
        self.assertEqual(self.ind.updated_item.label, "Updated: 0s ago")

    # --- usage chart -------------------------------------------------------

    def test_usage_graph_placeholder_distinguishes_fetch_failure(self) -> None:
        self.ind._update_ui(usage_data(), None)
        self.assertIn("fetch failed", self.ind._graph_placeholder.label)
        self.ind._update_ui(usage_data(), [])
        self.assertIn("needs management key", self.ind._graph_placeholder.label)

    def test_usage_graph_lists_only_nonzero_models_most_used_first(self) -> None:
        activity = [
            {"date": "2026-12-20", "model": "openai/gpt-4o", "usage": 0.5},
            {"date": "2026-12-21", "model": "openai/gpt-4o", "usage": 0.25},
            {"date": "2026-12-21", "model": "anthropic/haiku", "usage": 1.0},
            {"date": "2026-12-21", "model": "google/gemini", "usage": 0.004},
            {"date": "2026-12-21", "model": "zero/model", "usage": 0.0},
        ]
        self.ind._update_ui(usage_data(), activity)
        labels = self._last_graph_labels()
        self.assertEqual(len(labels), 3)
        self.assertTrue(labels[0].startswith("anthropic/haiku"))
        self.assertTrue(labels[0].endswith("$1.00"))
        self.assertTrue(labels[1].startswith("openai/gpt-4o"))
        self.assertTrue(labels[1].endswith("$0.75"))
        self.assertTrue(labels[2].endswith("Total (Dec 20–21): $1.75"))
        self.assertFalse(any("google/gemini" in label for label in labels))
        self.assertFalse(any("zero/model" in label for label in labels))
        # Displayed menu order (what the user sees under the header) must match
        # the sorted order: most-used model first, Total line last.
        visible = [c.label for c in self.ind.menu.get_children() if c.get_visible()]
        header_label = self.ind.graph_header_item.label
        start = visible.index(header_label) + 1
        self.assertEqual(visible[start : start + len(labels)], labels)
        self.assertFalse(self.ind._graph_placeholder.get_visible())

    def test_menu_children_stay_fixed_across_updates(self) -> None:
        # Dynamic rows are stable slots: the menu must not insert/remove
        # children at refresh time, otherwise the GNOME AppIndicator extension
        # can apply async DBusMenu additions out of order.
        before = list(self.ind.menu.get_children())
        keys = [{"name": "k", "limit": None, "usage": 1.0}]
        activity = [{"date": "2026-12-21", "model": "m", "usage": 0.5}]
        self.ind._update_ui(usage_data(), activity, keys)
        self.ind._update_ui(usage_data(), activity, keys)
        self.assertEqual(self.ind.menu.get_children(), before)
        children = self.ind.menu.get_children()
        self.assertEqual(children[-1], self.ind.quit_item)
        self.assertNotEqual(children[-2], self.ind.sep_graph)
        self.assertLess(
            children.index(self.ind.keys_header_item), children.index(self.ind.sep_graph)
        )
        self.assertLess(
            children.index(self.ind.sep_graph), children.index(self.ind.graph_header_item)
        )

    def test_usage_graph_with_only_zero_usage_says_no_usage(self) -> None:
        activity = [
            {"date": "2026-12-20", "model": "zero/one", "usage": 0.0},
            {"date": "2026-12-21", "model": "zero/two", "usage": 0.003},
        ]
        self.ind._update_ui(usage_data(), activity)
        self.assertEqual(self._last_graph_labels(), [])
        self.assertEqual(self.ind._graph_placeholder.label, "No usage in this period")
        self.assertTrue(self.ind._graph_placeholder.get_visible())

    def test_usage_graph_limits_to_top_five_models(self) -> None:
        activity = [
            {"date": "2026-12-21", "model": f"m{i}/model", "usage": i * 0.10}
            for i in range(1, 8)  # $0.10 .. $0.70
        ]
        self.ind._update_ui(usage_data(), activity)
        labels = self._last_graph_labels()
        # 5 model rows + the Total row.
        self.assertEqual(len(labels), 6)
        for label, i in zip(labels[:5], [7, 6, 5, 4, 3]):
            self.assertTrue(label.startswith(f"m{i}/model"), label)
        self.assertEqual(
            self.ind.graph_header_item.label,
            "Usage — top 5 of 7 models (last 7 days)",
        )
        self.assertTrue(labels[-1].endswith("All 7 models · Total (Dec 21): $2.80"))
        self.assertFalse(any("m1/model" in label or "m2/model" in label for label in labels))

    def test_rerender_replaces_old_rows_and_reinserts_placeholders(self) -> None:
        keys1 = [{"name": "a", "limit": None, "usage": 1.0}]
        keys2 = [{"name": "b", "limit": None, "usage": 2.0}]
        act1 = [{"date": "2026-12-21", "model": "m1", "usage": 1.0}]
        act2 = [{"date": "2026-12-21", "model": "m2", "usage": 2.0}]
        self.ind._update_ui(usage_data(), act1, keys1)
        self.ind._update_ui(usage_data(), act2, keys2)
        self.assertEqual(
            [item.label for item in self.ind._key_items],
            ["b · no key limit · $2.00 used"],
        )
        graph_labels = self._last_graph_labels()
        self.assertEqual(len(graph_labels), 2)
        self.assertTrue(graph_labels[0].startswith("m2"))
        self.assertFalse(any("m1" in label for label in graph_labels))
        # Placeholders are shown again when data is unavailable and all slots
        # are hidden.
        self.ind._render_keys(None, "Keys: gone")
        self.assertTrue(self.ind._keys_placeholder.get_visible())
        self.assertEqual(self.ind._keys_placeholder.label, "Keys: gone")
        self.assertEqual(self.ind._key_items, [])
        self.ind._render_usage_graph(None, "Usage: gone")
        self.assertTrue(self.ind._graph_placeholder.get_visible())
        self.assertEqual(self.ind._graph_placeholder.label, "Usage: gone")
        self.assertEqual(self.ind._graph_items, [])
        self.assertFalse(any(slot.get_visible() for slot in self.ind._model_slots))
        self.assertFalse(self.ind._total_item.get_visible())

    def test_usage_graph_truncates_long_model_names(self) -> None:
        activity = [
            {
                "date": "2026-12-21",
                "model": "anthropic/claude-sonnet-4-very-long",
                "usage": 0.5,
            }
        ]
        self.ind._update_ui(usage_data(), activity, [])
        labels = self._last_graph_labels()
        self.assertTrue(labels[0].startswith("anthropic/claude-sonn…"))

    def test_run_entry_point_starts_indicator(self) -> None:
        import importlib.util

        run_path = Path(__file__).resolve().parent.parent / "run.py"
        spec = importlib.util.spec_from_file_location("tracker_run_entry", run_path)
        run_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(run_module)
        with mock.patch.object(run_module, "OpenRouterIndicator") as cls:
            self.assertEqual(run_module.main(), 0)
            cls.return_value.run.assert_called_once_with()

    def test_usage_graph_header_is_plain_when_all_models_fit(self) -> None:
        activity = [
            {"date": "2026-12-21", "model": "openai/gpt-4o", "usage": 0.5},
            {"date": "2026-12-21", "model": "anthropic/haiku", "usage": 0.25},
        ]
        self.ind._update_ui(usage_data(), activity)
        self.assertEqual(self.ind.graph_header_item.label, "Usage (last 7 days)")
        self.assertTrue(self._last_graph_labels()[-1].endswith("Total (Dec 21): $0.75"))

    def test_usage_graph_ignores_models_outside_the_displayed_dates(self) -> None:
        activity = [{"date": "2026-12-01", "model": "old/model", "usage": 2.0}]
        for day in range(2, 9):
            activity.append(
                {"date": f"2026-12-{day:02d}", "model": "other/zero", "usage": 0.0}
            )
        activity.append({"date": "2026-12-08", "model": "active/model", "usage": 0.10})
        self.ind._update_ui(usage_data(), activity)
        labels = self._last_graph_labels()
        self.assertEqual(len(labels), 2)
        self.assertTrue(labels[0].startswith("active/model"))
        self.assertTrue(labels[0].endswith("$0.10"))
        self.assertTrue(labels[1].endswith("Total (Dec 2–8): $0.10"))
        self.assertFalse(any("old/model" in label for label in labels))

    def test_usage_graph_accepts_datetime_date_strings(self) -> None:
        # Real /api/v1/activity rows have used "YYYY-MM-DD HH:MM:SS" dates,
        # which used to raise in strptime("%Y-%m-%d") on every refresh.
        activity = [
            {"date": "2026-12-20 00:00:00", "model": "openai/gpt-4o", "usage": 0.5},
            {"date": "2026-12-21 00:00:00", "model": "openai/gpt-4o", "usage": 0.25},
            {"date": "2026-12-21T00:00:00Z", "model": "anthropic/haiku", "usage": 1.0},
        ]
        self.ind._update_ui(usage_data(), activity)
        labels = self._last_graph_labels()
        self.assertEqual(len(labels), 3)
        self.assertTrue(labels[0].startswith("anthropic/haiku"))
        self.assertTrue(labels[0].endswith("$1.00"))
        self.assertTrue(labels[1].startswith("openai/gpt-4o"))
        self.assertTrue(labels[1].endswith("$0.75"))
        self.assertTrue(labels[2].endswith("Total (Dec 20–21): $1.75"))

    def test_usage_graph_skips_unparseable_dates(self) -> None:
        activity = [
            {"date": "not-a-date", "model": "x/y", "usage": 1.0},
            {"date": None, "model": "x/z", "usage": 2.0},
        ]
        self.ind._update_ui(usage_data(), activity)
        self.assertEqual(self._last_graph_labels(), [])
        self.assertEqual(self.ind._graph_placeholder.label, "Usage graph: no data in range")
        self.assertTrue(self.ind._graph_placeholder.get_visible())


class KeyBudgetFormattingTests(unittest.TestCase):
    IND = indicator.OpenRouterIndicator

    def test_format_date_range(self) -> None:
        IND = self.IND
        self.assertEqual(IND._format_date_range(["2026-12-21"]), "Dec 21")
        self.assertEqual(IND._format_date_range(["2026-12-20", "2026-12-21"]), "Dec 20–21")
        self.assertEqual(IND._format_date_range(["2026-11-28", "2026-12-02"]), "Nov 28 – Dec 2")
        self.assertEqual(
            IND._format_date_range(["2026-12-28", "2027-01-02"]),
            "Dec 28, 2026 – Jan 2, 2027",
        )
        self.assertEqual(
            IND._format_date_range(["2026-12-28", "2027-01-02", "2027-01-03"]),
            "Dec 28, 2026 – Jan 3, 2027",
        )
        self.assertEqual(
            IND._format_date_range(["2026-12-28", "2028-01-02"]),
            "Dec 28, 2026 – Jan 2, 2028",
        )

    def test_normalize_activity_date_variants(self) -> None:
        self.assertEqual(self.IND._normalize_activity_date("2026-12-21"), "2026-12-21")
        self.assertEqual(
            self.IND._normalize_activity_date("2026-12-21 00:00:00"), "2026-12-21"
        )
        self.assertEqual(
            self.IND._normalize_activity_date("2026-12-21T05:30:00Z"), "2026-12-21"
        )
        self.assertIsNone(self.IND._normalize_activity_date("garbage"))
        self.assertIsNone(self.IND._normalize_activity_date(""))
        self.assertIsNone(self.IND._normalize_activity_date(None))

    def test_next_reset_daily_weekly_monthly_in_utc(self) -> None:
        now = _dt.datetime(2026, 12, 22, 14, 30, tzinfo=_dt.timezone.utc)  # Tuesday
        self.assertEqual(
            self.IND._next_reset_at("daily", now).astimezone(_dt.timezone.utc),
            _dt.datetime(2026, 12, 23, tzinfo=_dt.timezone.utc),
        )
        self.assertEqual(
            self.IND._next_reset_at("weekly", now).astimezone(_dt.timezone.utc),
            _dt.datetime(2026, 12, 28, tzinfo=_dt.timezone.utc),
        )
        self.assertEqual(
            self.IND._next_reset_at("monthly", now).astimezone(_dt.timezone.utc),
            _dt.datetime(2027, 1, 1, tzinfo=_dt.timezone.utc),
        )
        # A reset on a Monday rolls to the following Monday, not today.
        monday = _dt.datetime(2026, 12, 28, 8, 0, tzinfo=_dt.timezone.utc)
        self.assertEqual(
            self.IND._next_reset_at("weekly", monday).astimezone(_dt.timezone.utc),
            _dt.datetime(2027, 1, 4, tzinfo=_dt.timezone.utc),
        )
        self.assertIsNone(self.IND._next_reset_at(None, now))

    def test_entry_for_limited_key_uses_window_usage_and_remaining(self) -> None:
        now = _dt.datetime(2026, 12, 22, 14, 30, tzinfo=_dt.timezone.utc)
        label = self.IND._format_key_entry(
            {
                "name": "openwork",
                "limit": 10,
                "limit_remaining": 9.891,
                "limit_reset": "monthly",
                "usage": 50.0,
                "usage_monthly": 0.109,
            },
            now=now,
        )
        lines = label.split("\n")
        self.assertEqual(lines[0], "openwork · $0.11 / $10.00 Monthly")
        expected_reset = self.IND._format_local_datetime(
            _dt.datetime(2027, 1, 1, tzinfo=_dt.timezone.utc).astimezone()
        )
        self.assertEqual(lines[1], f"    $9.89 remaining · resets {expected_reset}")

    def test_entry_for_total_limit_says_no_reset(self) -> None:
        label = self.IND._format_key_entry(
            {
                "name": "trial",
                "limit": 5,
                "limit_remaining": 2.5,
                "limit_reset": None,
                "usage": 2.5,
            }
        )
        self.assertEqual(
            label,
            "trial · $2.50 / $5.00 Total\n    $2.50 remaining · no reset",
        )

    def test_entry_falls_back_when_window_usage_or_remaining_missing(self) -> None:
        now = _dt.datetime(2026, 12, 22, 14, 0, tzinfo=_dt.timezone.utc)
        label = self.IND._format_key_entry(
            {
                "name": "k",
                "limit": 10,
                "limit_remaining": 6.5,
                "limit_reset": "daily",
                "usage": 100.0,
            },
            now=now,
        )
        self.assertTrue(label.startswith("k · $3.50 / $10.00 Daily"))
        self.assertIn("$6.50 remaining · resets ", label)
        label2 = self.IND._format_key_entry(
            {"name": "k2", "limit": 10, "limit_remaining": None, "limit_reset": None, "usage": 4.0}
        )
        self.assertEqual(
            label2,
            "k2 · $4.00 / $10.00 Total\n    $6.00 remaining · no reset",
        )
        label3 = self.IND._format_key_entry(
            {
                "name": "k3",
                "limit": 10,
                "limit_remaining": None,
                "limit_reset": "monthly",
                "usage": 4.0,
                "usage_monthly": None,
            }
        )
        self.assertTrue(label3.startswith("k3 · $4.00 / $10.00 Monthly"))
        self.assertIn("$6.00 remaining", label3)

    def test_entry_for_unlimited_key_shows_usage_only(self) -> None:
        label = self.IND._format_key_entry(
            {"name": "pi", "limit": None, "limit_remaining": None, "limit_reset": None, "usage": 0.849}
        )
        self.assertEqual(label, "pi · no key limit · $0.85 used")

    def test_entry_falls_back_to_hash_when_name_missing(self) -> None:
        label = self.IND._format_key_entry(
            {"hash": "abcdef1234567890", "limit": None, "usage": 0}
        )
        self.assertEqual(label, "key abcdef12 · no key limit · $0.00 used")


if __name__ == "__main__":
    unittest.main()
