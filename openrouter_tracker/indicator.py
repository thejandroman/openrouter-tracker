#!/usr/bin/env python3
"""AppIndicator for displaying OpenRouter credit status."""
import datetime as _dt
import json
from pathlib import Path
import subprocess
import sys
import threading
import time
import webbrowser
import gi

gi.require_version("Gtk", "3.0")
try:
    gi.require_version("AyatanaAppIndicator3", "0.1")
    from gi.repository import AyatanaAppIndicator3 as AppIndicator3  # type: ignore[attr-defined]
except (ValueError, ImportError):
    gi.require_version("AppIndicator3", "0.1")
    from gi.repository import AppIndicator3  # type: ignore[attr-defined]
from gi.repository import Gtk, GLib  # type: ignore[attr-defined]

from openrouter_tracker.api import FetchError, fetch_activity, fetch_keys, fetch_usage
from openrouter_tracker.credentials import CredentialError
from openrouter_tracker.config import (
    OPENROUTER_BASE_URL,
    PROJECT_ROOT,
    REFRESH_INTERVAL,
    USAGE_GRAPH_DAYS,
)

AUTOSTART_FILE = Path.home() / ".config" / "autostart" / "openrouter-tracker.desktop"


class OpenRouterIndicator:
    """Simple top-bar credit indicator."""

    # Dynamic rows (keys and usage models) are pre-created in the menu and
    # shown/hidden + relabelled in place rather than inserted/removed on each
    # refresh. Inserting/removing children changes DBusMenu positions, and the
    # GNOME AppIndicator extension applies additions asynchronously while it
    # applies moves synchronously, which can scramble the menu order (e.g. a
    # separator ending up at the bottom).
    _MAX_KEY_SLOTS = 20

    def __init__(self) -> None:
        self.indicator = AppIndicator3.Indicator.new(
            "openrouter-tracker",
            "",  # no fallback icon
            AppIndicator3.IndicatorCategory.APPLICATION_STATUS,
        )
        self.indicator.set_status(AppIndicator3.IndicatorStatus.ACTIVE)
        self.indicator.set_icon_theme_path(str(PROJECT_ROOT / "icons"))
        self.indicator.set_icon_full("robot", "OpenRouter Tracker")
        self.menu = Gtk.Menu()
        self.indicator.set_menu(self.menu)

        self.title_item = Gtk.MenuItem(label="OpenRouter Tracker")
        self.title_item.set_sensitive(False)
        self.menu.append(self.title_item)

        self.sep1 = Gtk.SeparatorMenuItem()
        self.menu.append(self.sep1)

        self.balance_item = Gtk.MenuItem(label="Balance: --")
        self.balance_item.connect("activate", self._open_credits)
        self.menu.append(self.balance_item)

        self.account_balance_item = Gtk.MenuItem(label="Account balance: --")
        self.account_balance_item.set_sensitive(False)
        self.menu.append(self.account_balance_item)

        self.key_balance_item = Gtk.MenuItem(label="API key remaining: --")
        self.key_balance_item.set_sensitive(False)
        self.menu.append(self.key_balance_item)

        self.spent_item = Gtk.MenuItem(label="API key usage: --")
        self.spent_item.set_sensitive(False)
        self.menu.append(self.spent_item)

        self.sep_keys = Gtk.SeparatorMenuItem()
        self.menu.append(self.sep_keys)

        self.keys_header_item = Gtk.MenuItem(label="Keys")
        self.keys_header_item.connect("activate", self._open_keys)
        self.menu.append(self.keys_header_item)

        self._keys_placeholder = Gtk.MenuItem(label="Keys: loading...")
        self._keys_placeholder.set_sensitive(False)
        self.menu.append(self._keys_placeholder)

        self._key_slots: list[Gtk.MenuItem] = []
        for _ in range(self._MAX_KEY_SLOTS):
            slot = Gtk.MenuItem(label="")
            slot.set_sensitive(False)
            slot.set_visible(False)
            self.menu.append(slot)
            self._key_slots.append(slot)
        self._key_items: list[Gtk.MenuItem] = []

        self.sep_graph = Gtk.SeparatorMenuItem()
        self.menu.append(self.sep_graph)

        self.graph_header_item = Gtk.MenuItem(label="Usage (last 7 days)")
        self.graph_header_item.connect("activate", self._open_usage)
        self.menu.append(self.graph_header_item)

        self._graph_items: list[Gtk.MenuItem] = []
        self._graph_placeholder = Gtk.MenuItem(label="Usage graph: loading...")
        self._graph_placeholder.set_sensitive(False)
        self.menu.append(self._graph_placeholder)

        self._model_slots: list[Gtk.MenuItem] = []
        for _ in range(self._MAX_USAGE_MODELS):
            slot = Gtk.MenuItem(label="")
            slot.set_sensitive(False)
            slot.set_visible(False)
            self.menu.append(slot)
            self._model_slots.append(slot)

        self._total_item = Gtk.MenuItem(label="")
        self._total_item.set_sensitive(False)
        self._total_item.set_visible(False)
        self.menu.append(self._total_item)

        self.updated_item = Gtk.MenuItem(label="Updated: --")
        self.updated_item.set_sensitive(False)
        self.menu.append(self.updated_item)

        self.refresh_item = Gtk.MenuItem(label="Refresh now")
        self.refresh_item.connect("activate", self._request_refresh)
        self.menu.append(self.refresh_item)

        self.sep2 = Gtk.SeparatorMenuItem()
        self.menu.append(self.sep2)

        self.dashboard_item = Gtk.MenuItem(label="Open dashboard")
        self.dashboard_item.connect("activate", self._open_dashboard)
        self.menu.append(self.dashboard_item)

        self.autostart_item = Gtk.CheckMenuItem(label="Launch at login")
        self.autostart_item.set_active(self._autostart_is_enabled())
        self.autostart_item.connect("toggled", self._toggle_autostart)
        self.menu.append(self.autostart_item)

        self.raw_item = Gtk.MenuItem(label="View raw response (logs)")
        self.raw_item.connect("activate", self._show_raw)
        self.menu.append(self.raw_item)

        self.quit_item = Gtk.MenuItem(label="Quit")
        self.quit_item.connect("activate", self._quit)
        self.menu.append(self.quit_item)

        self.menu.show_all()
        # show_all() marks every child visible again; re-apply the initial
        # hidden state for rows that should only appear once data arrives.
        self._set_key_detail_rows_visible(False)
        for slot in self._key_slots:
            slot.set_visible(False)
        for slot in self._model_slots:
            slot.set_visible(False)
        self._total_item.set_visible(False)

        self._latest_raw: dict | None = None
        self._latest_updated_at: float | None = None
        self._last_balance_text: str | None = None
        self._status_error: str | None = None
        self._last_error_detail: str | None = None
        self._stop = threading.Event()
        self._refresh_requested = threading.Event()
        self._thread = threading.Thread(target=self._poll, daemon=True)
        GLib.timeout_add_seconds(1, self._tick_updated_age)

    @staticmethod
    def _as_amount(value) -> float:
        try:
            return float(value or 0)
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _format_currency(value: float) -> str:
        return f"${value:.2f}"

    @staticmethod
    def _format_optional_currency(value: float | None) -> str:
        if value is None:
            return "unavailable"
        return f"${value:.2f}"

    @staticmethod
    def _format_date_range(dates: list[str]) -> str:
        """Human-readable label for the dates the usage bars cover."""
        start = _dt.date.fromisoformat(dates[0])
        end = _dt.date.fromisoformat(dates[-1])
        if start == end:
            return f"{start:%b} {start.day}"
        if start.year == end.year and start.month == end.month:
            return f"{start:%b} {start.day}–{end.day}"
        if start.year == end.year:
            return f"{start:%b} {start.day} – {end:%b} {end.day}"
        return (
            f"{start:%b} {start.day}, {start.year} – "
            f"{end:%b} {end.day}, {end.year}"
        )

    @staticmethod
    def _normalize_activity_date(value) -> str | None:
        """Normalize an activity row's ``date`` to ``YYYY-MM-DD``.

        OpenRouter has returned both ``YYYY-MM-DD`` and
        ``YYYY-MM-DD HH:MM:SS`` (and ISO timestamps). Returns None when the
        value is missing or unparseable.
        """
        if value is None:
            return None
        text = str(value).strip()
        if not text:
            return None
        date_part = text.split("T", 1)[0].split(" ", 1)[0]
        try:
            return _dt.date.fromisoformat(date_part).isoformat()
        except ValueError:
            return None

    def _resolve_key_remaining(self, key_data: dict) -> float | None:
        remaining = key_data.get("limit_remaining")
        if remaining is not None:
            return max(self._as_amount(remaining), 0.0)

        limit = key_data.get("limit")
        if limit is None:
            return None

        return max(self._as_amount(limit) - self._as_amount(key_data.get("usage")), 0.0)

    def _resolve_effective_balance(
        self,
        account_balance: float | None,
        key_balance: float | None,
    ) -> float | None:
        balances = [value for value in (account_balance, key_balance) if value is not None]
        if not balances:
            return None
        return min(balances)

    def _poll(self) -> None:
        while not self._stop.is_set():
            GLib.idle_add(self._set_refresh_state, True)
            data = activity = keys = None
            credential_error: CredentialError | None = None
            fetch_error: str | None = None
            try:
                data = fetch_usage()
            except CredentialError as exc:
                credential_error = exc
            except FetchError as exc:
                fetch_error = str(exc)
            except Exception as exc:  # keep the indicator alive on surprises
                fetch_error = str(exc) or exc.__class__.__name__
            if data is not None:
                # None means the call itself failed; [] means the key simply
                # lacks the management permission for that endpoint.
                activity = fetch_activity()
                keys = fetch_keys()
                self._latest_raw = data
                self._latest_updated_at = time.time()
            GLib.idle_add(
                self._update_ui, data, activity, keys, credential_error, fetch_error
            )
            GLib.idle_add(self._set_refresh_state, False)

            while not self._stop.is_set():
                if self._refresh_requested.wait(timeout=REFRESH_INTERVAL):
                    self._refresh_requested.clear()
                    break
                break

    def _set_refresh_state(self, is_refreshing: bool) -> bool:
        self.refresh_item.set_sensitive(not is_refreshing)
        self.refresh_item.set_label("Refreshing..." if is_refreshing else "Refresh now")
        return False

    def _tick_updated_age(self) -> bool:
        if self._stop.is_set():
            return False
        if self._latest_updated_at is None:
            self.updated_item.set_label(
                f"Updated: {self._status_error}" if self._status_error else "Updated: --"
            )
            return True
        age_seconds = max(int(time.time() - self._latest_updated_at), 0)
        if self._status_error:
            self.updated_item.set_label(
                f"Updated: {age_seconds}s ago · {self._status_error}"
            )
        else:
            self.updated_item.set_label(f"Updated: {age_seconds}s ago")
        return True

    def _set_key_detail_rows_visible(self, visible: bool) -> None:
        for item in (self.account_balance_item, self.key_balance_item, self.spent_item):
            item.set_visible(visible)

    def _render_failure(
        self,
        credential_error: CredentialError | None,
        fetch_error: str | None,
    ) -> None:
        if credential_error is not None:
            if credential_error.kind == "unavailable":
                short, detail = "key store unavailable", str(credential_error)
            else:
                short, detail = "no API key", str(credential_error)
        else:
            short = "fetch failed"
            detail = fetch_error or "fetch failed"
        self._status_error = short
        self._last_error_detail = detail

        if self._last_balance_text is not None:
            # Keep the last known balance visible in the menu, marked stale so
            # it is never mistaken for a fresh number.
            self.balance_item.set_label(f"{self._last_balance_text} (stale)")
            self._tick_updated_age()
            return

        self.balance_item.set_label(f"Balance: {short}")
        self._set_key_detail_rows_visible(False)
        self._render_keys(None, "Keys: unavailable (no data yet)")
        self._render_usage_graph(None, "Usage graph: unavailable (no data yet)")
        self._tick_updated_age()

    def _update_ui(
        self,
        data: dict | None,
        activity: list[dict] | None = None,
        keys: list[dict] | None = None,
        credential_error: CredentialError | None = None,
        fetch_error: str | None = None,
    ) -> bool:
        if data is None:
            self._render_failure(credential_error, fetch_error)
            return False

        self._status_error = None
        self._last_error_detail = None
        key_payload = data.get("key") or {}
        key_data = key_payload.get("data", key_payload)
        credits_payload = data.get("credits") or {}
        credits_data = credits_payload.get("data") if "data" in credits_payload else None

        key_usage = self._as_amount(key_data.get("usage"))
        key_balance = self._resolve_key_remaining(key_data) if key_data else None

        account_balance = None
        if credits_data is not None:
            total_credits = self._as_amount(credits_data.get("total_credits"))
            total_usage = self._as_amount(credits_data.get("total_usage"))
            account_balance = max(total_credits - total_usage, 0.0)

        effective_balance = self._resolve_effective_balance(account_balance, key_balance)
        balance_text = f"Balance: {self._format_optional_currency(effective_balance)}"
        self._last_balance_text = balance_text
        self.balance_item.set_label(balance_text)

        # Account/key breakdown only matters when the key itself has a
        # spending limit. For a management or unlimited key (key_balance is
        # None) "Balance" already is the account balance, so hide the extras.
        has_key_limit = key_balance is not None
        self._set_key_detail_rows_visible(has_key_limit)
        if has_key_limit:
            self.account_balance_item.set_label(
                f"Account balance: {self._format_optional_currency(account_balance)}"
            )
            self.key_balance_item.set_label(
                f"API key remaining: {self._format_optional_currency(key_balance)}"
            )
            self.spent_item.set_label(
                f"API key usage: {self._format_currency(key_usage)}"
            )

        self._render_keys(
            keys,
            "Keys: unavailable (needs management key with API keys -> Read Only)",
        )
        self._render_usage_graph(
            activity,
            "Usage graph: unavailable (fetch failed)"
            if activity is None
            else "Usage graph: unavailable (needs management key)",
        )
        self._tick_updated_age()
        return False

    # --- per-key budget lines ---------------------------------------------

    @staticmethod
    def _next_reset_at(
        interval: str | None, now: _dt.datetime | None = None
    ) -> _dt.datetime | None:
        """Local datetime of the next reset for a limit_reset interval.

        OpenRouter windows are UTC: daily at 00:00 UTC, weekly on Monday
        00:00 UTC, monthly on the 1st at 00:00 UTC.
        """
        if interval not in {"daily", "weekly", "monthly"}:
            return None
        now_utc = (now or _dt.datetime.now(_dt.timezone.utc)).astimezone(
            _dt.timezone.utc
        )
        if interval == "daily":
            nxt = now_utc + _dt.timedelta(days=1)
            nxt = nxt.replace(hour=0, minute=0, second=0, microsecond=0)
        elif interval == "weekly":
            days_ahead = 7 - now_utc.weekday()
            nxt = (now_utc + _dt.timedelta(days=days_ahead)).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
        else:
            year = now_utc.year + (1 if now_utc.month == 12 else 0)
            month = 1 if now_utc.month == 12 else now_utc.month + 1
            nxt = now_utc.replace(
                year=year, month=month, day=1, hour=0, minute=0, second=0, microsecond=0
            )
        return nxt.astimezone()

    @staticmethod
    def _format_local_datetime(value: _dt.datetime) -> str:
        local = value.astimezone()
        hour12 = local.hour % 12 or 12
        ampm = "AM" if local.hour < 12 else "PM"
        return f"{local:%b} {local.day}, {local.year} {hour12}:{local.minute:02d} {ampm}"

    @classmethod
    def _format_key_entry(
        cls, key: dict, now: _dt.datetime | None = None
    ) -> str:
        """Two-line menu label for one API key: name + budget information."""
        name = str(key.get("name") or key.get("label") or "").strip()
        if not name:
            name = f"key {str(key.get('hash') or '?')[:8]}"
        limit = key.get("limit")
        if limit is None:
            usage = cls._as_amount(key.get("usage"))
            return f"{name} · no key limit · ${usage:.2f} used"

        limit_value = cls._as_amount(limit)
        reset = key.get("limit_reset")
        usage_field = {
            "daily": "usage_daily",
            "weekly": "usage_weekly",
            "monthly": "usage_monthly",
        }.get(reset, "usage")
        remaining = key.get("limit_remaining")
        spend = key.get(usage_field)
        if spend is None:
            spend = (
                max(limit_value - cls._as_amount(remaining), 0.0)
                if remaining is not None
                else cls._as_amount(key.get("usage"))
            )
        spend_value = cls._as_amount(spend)
        remaining_value = (
            max(cls._as_amount(remaining), 0.0)
            if remaining is not None
            else max(limit_value - spend_value, 0.0)
        )
        period = {
            "daily": "Daily",
            "weekly": "Weekly",
            "monthly": "Monthly",
        }.get(reset, "Total")
        reset_at = cls._next_reset_at(reset, now)
        reset_text = (
            f"resets {cls._format_local_datetime(reset_at)}"
            if reset_at is not None
            else "no reset"
        )
        return (
            f"{name} · ${spend_value:.2f} / ${limit_value:.2f} {period}\n"
            f"    ${remaining_value:.2f} remaining · {reset_text}"
        )

    def _hide_key_slots(self) -> None:
        for slot in self._key_slots:
            slot.set_visible(False)
        self._key_items = []

    def _render_keys(
        self,
        keys: list[dict] | None,
        unavailable_text: str = "Keys: unavailable",
    ) -> None:
        if keys is None:
            self._hide_key_slots()
            self._keys_placeholder.set_label(unavailable_text)
            self._keys_placeholder.set_visible(True)
            return

        self._keys_placeholder.set_visible(False)
        if not keys:
            self._hide_key_slots()
            self._keys_placeholder.set_label("No API keys found")
            self._keys_placeholder.set_visible(True)
            return

        self._hide_key_slots()
        limit = self._MAX_KEY_SLOTS
        overflow = len(keys) - limit
        if overflow > 0:
            # Keep the last visible slot for a "more keys" hint.
            limit -= 1
        for slot, key in zip(self._key_slots[:limit], keys):
            slot.set_label(self._format_key_entry(key))
            slot.set_visible(True)
        if overflow > 0:
            extra = self._key_slots[limit]
            extra.set_label(f"+{overflow} more keys — click Keys to view all")
            extra.set_visible(True)
        self._key_items = [slot for slot in self._key_slots if slot.get_visible()]

    _BLOCKS = " ▁▂▃▄▅▆▇█"  # index 0 (zero) -> space, 1..8 -> rising bars
    _MODEL_COL = 22
    _MAX_USAGE_MODELS = 5  # keep the menu short; Total still covers all models

    def _render_usage_graph(
        self,
        activity: list[dict] | None,
        unavailable_text: str = "Usage graph: unavailable (needs management key)",
    ) -> None:
        """Update the inline barchart rows (last N days, per model)."""
        self.graph_header_item.set_label(f"Usage (last {USAGE_GRAPH_DAYS} days)")
        for slot in self._model_slots:
            slot.set_visible(False)
        self._total_item.set_visible(False)
        self._graph_items = []

        def show_placeholder(text: str) -> None:
            self._graph_placeholder.set_label(text)
            self._graph_placeholder.set_visible(True)

        if not activity:
            show_placeholder(unavailable_text)
            return

        self._graph_placeholder.set_visible(False)

        per_model: dict[str, dict[str, float]] = {}
        all_dates: set[str] = set()
        for row in activity:
            date = self._normalize_activity_date(row.get("date"))
            model = row.get("model") or "unknown"
            usage = self._as_amount(row.get("usage"))
            if not date:
                continue
            all_dates.add(date)
            per_model.setdefault(model, {})
            per_model[model][date] = per_model[model].get(date, 0.0) + usage

        dates = sorted(all_dates)[-USAGE_GRAPH_DAYS:]
        if not dates:
            show_placeholder("Usage graph: no data in range")
            return

        max_val = max(
            (per_model[m].get(d, 0.0) for m in per_model for d in dates),
            default=0.0,
        )

        def bar_for(day_values: dict[str, float]) -> str:
            chars = []
            for d in dates:
                v = day_values.get(d, 0.0)
                if v <= 0 or max_val <= 0:
                    chars.append(self._BLOCKS[0])
                    continue
                level = int(round((v / max_val) * (len(self._BLOCKS) - 2))) + 1
                level = max(1, min(level, len(self._BLOCKS) - 1))
                chars.append(self._BLOCKS[level])
            return "".join(chars)

        # Totals cover the same displayed dates as the bars, ordered most-used
        # first, and only models with a nonzero spend are listed.
        model_totals = sorted(
            (
                (m, sum(dv.get(d, 0.0) for d in dates))
                for m, dv in per_model.items()
            ),
            key=lambda kv: kv[1],
            reverse=True,
        )
        model_totals = [
            (m, t) for m, t in model_totals if t > 0 and f"{t:.2f}" != "0.00"
        ]
        if not model_totals:
            show_placeholder("No usage in this period")
            return

        grand_total = sum(t for _, t in model_totals)
        truncated = len(model_totals) > self._MAX_USAGE_MODELS
        if truncated:
            self.graph_header_item.set_label(
                f"Usage — top {self._MAX_USAGE_MODELS} of {len(model_totals)} models "
                f"(last {USAGE_GRAPH_DAYS} days)"
            )
        visible_rows: list[Gtk.MenuItem] = []
        for slot, (model, total) in zip(
            self._model_slots, model_totals[: self._MAX_USAGE_MODELS]
        ):
            name = (
                model
                if len(model) <= self._MODEL_COL
                else model[: self._MODEL_COL - 1] + "…"
            )
            slot.set_label(f"{name:<{self._MODEL_COL}} {bar_for(per_model[model])} ${total:.2f}")
            slot.set_visible(True)
            visible_rows.append(slot)

        date_range = self._format_date_range(dates)
        total_text = (
            f"All {len(model_totals)} models · Total ({date_range}): ${grand_total:.2f}"
            if truncated
            else f"Total ({date_range}): ${grand_total:.2f}"
        )
        self._total_item.set_label(f"{'':<{self._MODEL_COL}} {total_text}")
        self._total_item.set_visible(True)
        visible_rows.append(self._total_item)
        self._graph_items = visible_rows

    def _request_refresh(self, _item=None) -> None:
        if self._stop.is_set():
            return
        self.updated_item.set_label("Updated: refreshing...")
        self._refresh_requested.set()

    def _show_raw(self, _item) -> None:
        win = Gtk.Window(title="OpenRouter Raw Usage (last fetch)")
        win.set_default_size(500, 300)
        scrolled = Gtk.ScrolledWindow()
        win.add(scrolled)
        buf = Gtk.TextBuffer()
        if self._latest_raw:
            raw_text = json.dumps(self._latest_raw, indent=2, sort_keys=True)
            if self._last_error_detail:
                raw_text = (
                    f"Last error: {self._last_error_detail}\n\n"
                    f"Last successful response:\n{raw_text}"
                )
        else:
            raw_text = self._last_error_detail or "No data yet"
        buf.set_text(raw_text)
        view = Gtk.TextView(buffer=buf, editable=False, monospace=True)
        scrolled.add(view)
        win.show_all()
        self._raw_window = win  # keep reference alive

    def _quit(self, _item) -> None:
        Gtk.main_quit()

    def _open_dashboard(self, _item) -> None:
        self._open_credits()

    def _open_credits(self, _item=None) -> None:
        webbrowser.open(f"{OPENROUTER_BASE_URL}/settings/credits")

    def _open_keys(self, _item=None) -> None:
        webbrowser.open(f"{OPENROUTER_BASE_URL}/workspaces/default/keys")

    def _open_usage(self, _item=None) -> None:
        webbrowser.open(f"{OPENROUTER_BASE_URL}/workspaces/default/activity")

    @staticmethod
    def _autostart_is_enabled() -> bool:
        if not AUTOSTART_FILE.is_file():
            return False
        try:
            lines = set(AUTOSTART_FILE.read_text(encoding="utf-8").splitlines())
        except OSError:
            return False
        lines = {line.strip() for line in lines}
        return "X-GNOME-Autostart-enabled=false" not in lines and "Hidden=true" not in lines

    def _toggle_autostart(self, item) -> None:
        if getattr(self, "_updating_autostart_item", False):
            return
        if item.get_active():
            self._install_autostart()
        else:
            self._disable_autostart()

    def _set_autostart_item_active(self, active: bool) -> None:
        self._updating_autostart_item = True
        self.autostart_item.set_active(active)
        self._updating_autostart_item = False

    def _install_autostart(self) -> None:
        try:
            subprocess.run(
                [sys.executable, str(PROJECT_ROOT / "install_autostart.py")],
                check=True,
                capture_output=True,
                text=True,
            )
        except subprocess.CalledProcessError as exc:
            self._set_autostart_item_active(False)
            self.updated_item.set_label("Updated: startup install failed")
            self._latest_raw = {"autostart_error": exc.stderr.strip() or exc.stdout.strip()}
            return

        self._set_autostart_item_active(True)
        self.updated_item.set_label("Updated: startup enabled")

    def _disable_autostart(self) -> None:
        try:
            AUTOSTART_FILE.unlink(missing_ok=True)
        except OSError as exc:
            self._set_autostart_item_active(True)
            self.updated_item.set_label("Updated: startup disable failed")
            self._latest_raw = {"autostart_error": str(exc)}
            return

        self._set_autostart_item_active(False)
        self.updated_item.set_label("Updated: startup disabled")

    def run(self) -> None:
        self._thread.start()
        Gtk.main()
        self._stop.set()
        self._thread.join(timeout=5)
