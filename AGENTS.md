# AGENTS.md — OpenRouter Top-Bar Tracker

> Lightweight GNOME panel indicator for real-time OpenRouter credit & model-usage tracking. Local fork (branch `local-fork`) of HendersonViz/openrouter-tracker.

## Architecture

| Layer | File(s) | Responsibility |
|-------|---------|----------------|
| Entry point | `run.py` | Instantiates indicator, installs Ctrl-C handler, starts GTK main loop |
| Indicator UI | `openrouter_tracker/indicator.py` | AppIndicator3 tray icon, menu, usage chart, stale/failure display, raw-data window |
| API Client | `openrouter_tracker/api.py` | `GET /api/v1/key` key/credit fetch, `GET /api/v1/credits` account credits, `GET /api/v1/keys` per-key limits/usage (management key with API-key read access), `GET /api/v1/activity` per-model daily usage; raises `FetchError` / `CredentialError` |
| Credentials | `openrouter_tracker/credentials.py` | Resolves the API key from systemd credential → env → GNOME Keyring (`secret-tool`) → 1Password (`op read`) → legacy `.env` fallback; caches the key in memory |
| Config | `openrouter_tracker/config.py` | Env-driven defaults (`REFRESH_INTERVAL`, `USAGE_GRAPH_DAYS`, `OPENROUTER_OP_REF`); records legacy plaintext key lines in `LEGACY_KEY_FILES` instead of exporting them |
| Autostart | `install_autostart.py` | Writes only `~/.config/autostart/openrouter-tracker.desktop`; never copies keys |

### Data Flow
```
run.py
 └── OpenRouterIndicator (GTK/AppIndicator3)
      ├── Background thread (urllib)
      │    ├── credentials.get_api_key() → secret store
      │    ├── GET https://openrouter.ai/api/v1/key (+ /api/v1/credits, /api/v1/activity)
      │    └── on 401: cached key is cleared so the next poll re-resolves it
      └── GLib.idle_add → update menu items (top bar shows only the robot icon;
                         set_label is never called)
           ├── success → Balance line = min(account balance, key remaining);
           │             account/key breakdown rows visible only when the key
           │             has a limit (hidden for management/unlimited keys)
           ├── keys section → GET /api/v1/keys, one item per key:
           │             "name · $spend / $limit Monthly\n    $remaining
           │             remaining · resets <local time>" when limit is set
           │             (spend = usage_daily/weekly/monthly per limit_reset;
           │             reset windows are UTC: daily 00:00, Monday 00:00,
           │             1st 00:00); "name · no key limit · $X used" otherwise;
           │             placeholder when the key lacks API-keys read access
           ├── usage chart → last N dates, models with spend > $0.00 only,
           │                 sorted most used first, top 5 shown
           │                 (_MAX_USAGE_MODELS); when truncated the header says
           │                 "top 5 of N models" and the total row says
           │                 "All N models · Total (...)"; row totals use same
           │                 dates as the bars
           └── failure → keep last balance marked "(stale)" or show
                         "Balance: <reason>" if never loaded
```

## Tech Decisions

- **Python + GTK3 + AppIndicator3** because it integrates natively with GNOME's top bar; avoids Electron bloat.
- **Background threading** so the UI stays responsive on slow network; `GLib.idle_add` marshals results to the GTK thread.
- **urllib** instead of `requests` to minimize external dependencies (only need `PyGObject` plus system GTK3/AppIndicator/Gtk-3.0 typelibs).
- **No plaintext key by default** — key comes from GNOME Keyring, 1Password CLI, a systemd credential, or the process environment. Plaintext `.env` keys still work as a deprecated fallback with a warning.
- **Failures never fake a number or erase a good one** — stale balances are marked `(stale)`; menu shows last refresh age and error reason.
- **Top bar is icon-only** — balance and details live in the menu; do not reintroduce a panel label.
- **Fixed menu slots** — dynamic key and usage rows are pre-created (`_key_slots`, `_model_slots`, `_total_item`) and only shown/hidden/relabelled in place. Never insert or remove menu children during refresh: the GNOME AppIndicator extension applies DBusMenu additions asynchronously but child moves synchronously, which scrambles the visible order (e.g. a separator jumps below Quit).

## Setup (Arch + GNOME, this workstation)

Dependencies are already present: `gnome-shell-extension-appindicator` (enabled), `libappindicator`, `python-gobject` 3.58, `gtk3`, `libsecret`. No venv needed; run with system `python3 run.py`. Store the key in GNOME Keyring:

```bash
secret-tool store --label="OpenRouter tracker key" service openrouter-tracker username api-key
```

Ubuntu setup (upstream): `sudo apt install gcc pkg-config python3-dev libgtk-3-dev libgirepository-2.0-dev libcairo2-dev gir1.2-ayatanaappindicator3-0.1`, then `pip install -r requirements.txt`.

Tests: `python3 -m unittest discover -s tests -v` (stubs `gi`; no display required).

## Roadmap

- [x] Model-specific usage query — inline 7-day per-model barchart in the dropdown (via `/api/v1/activity`; requires a Management key)
- [x] Auto-start `.desktop` entry for GNOME startup (and tray toggle)
- [x] Secret-store key resolution (GNOME Keyring / 1Password / systemd credential)
- [x] Stale-balance and distinct failure states
- [ ] Config file (`~/.config/openrouter-tracker/config.json`) so model/interval can be set via UI menu
- [ ] Click-to-copy current credit balance to clipboard
- [ ] Optional GTK4 + libayatana-appindicator3 port for newer distros

## API Reference

- **OpenRouter Key endpoint**: `GET https://openrouter.ai/api/v1/key`
  - Returns: `{ data: { limit, limit_remaining, usage, ... } }`
- **OpenRouter Credits endpoint**: `GET https://openrouter.ai/api/v1/credits`
  - Returns: `{ data: { total_credits, total_usage } }` (account-level)
- **OpenRouter Keys endpoint**: `GET https://openrouter.ai/api/v1/keys`
  - Returns: `{ data: [ { hash, name, label, disabled, limit, limit_remaining, limit_reset, usage, usage_daily, usage_weekly, usage_monthly, ... } ] }` (Management key with API-key read access required; disabled and expired keys excluded by default)
  - `limit_reset` is `daily`, `weekly`, `monthly`, or `null` (total/no reset); reset windows roll over at 00:00 UTC (weekly on Monday, monthly on the 1st)
- **OpenRouter Activity endpoint**: `GET https://openrouter.ai/api/v1/activity`
  - Returns: `{ data: [ { date, model, usage, requests, prompt_tokens, ... } ] }` (last 30 completed UTC days; Management key required)
- **Docs**: https://openrouter.ai/docs

---
*If future models become top priority, extend `indicator.py` to fetch generations and filter by `model`.*
