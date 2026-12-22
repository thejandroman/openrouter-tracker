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
        # Displayed directly under the Keys header, in API order.
        children = self.ind.menu.get_children()
        header_index = children.index(self.ind.keys_header_item)
        displayed = [child.label for child in children[header_index + 1 : header_index + 3]]
        self.assertEqual(displayed, labels)

    def test_keys_unavailable_placeholder_and_empty_listing(self) -> None:
        self.ind._update_ui(usage_data(), [], None)
        self.assertIn("Keys: unavailable", self.ind._keys_placeholder.label)
        self.assertIn("API keys", self.ind._keys_placeholder.label)
        self.ind._update_ui(usage_data(), [], [])
        self.assertEqual([item.label for item in self.ind._key_items], ["No API keys found"])
        self.assertNotIn(self.ind._keys_placeholder, self.ind.menu.get_children())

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
        children = self.ind.menu.get_children()
        header_index = children.index(self.ind.graph_header_item)
        displayed = [child.label for child in children[header_index + 1 : header_index + 4]]
        self.assertEqual(displayed, labels)

    def test_usage_graph_with_only_zero_usage_says_no_usage(self) -> None:
        activity = [
            {"date": "2026-12-20", "model": "zero/one", "usage": 0.0},
            {"date": "2026-12-21", "model": "zero/two", "usage": 0.003},
        ]
        self.ind._update_ui(usage_data(), activity)
        self.assertEqual(self._last_graph_labels(), ["No usage in this period"])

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
        self.assertEqual(self._last_graph_labels(), ["Usage graph: no data in range"])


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
