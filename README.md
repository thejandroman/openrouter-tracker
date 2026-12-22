# OpenRouter Top-Bar Tracker

A minimal GNOME panel indicator that polls your [OpenRouter](https://openrouter.ai) credit balance and shows it in a tray menu (the top bar shows only the robot icon).

> Local fork of [HendersonViz/openrouter-tracker](https://github.com/HendersonViz/openrouter-tracker)
> (pushed to `thejandroman/openrouter-tracker`, `master`). Changes vs. upstream:
>
> - **API key from a secret store**: resolved from a systemd credential, the
>   `OPENROUTER_API_KEY` environment variable, GNOME Keyring (`secret-tool`),
>   or 1Password (`op read` via `OPENROUTER_OP_REF`), with a deprecated
>   plaintext `.env` / `config.env` fallback that warns. Env-file keys are no
>   longer exported to the environment; the resolved key is cached in memory
>   and cleared on HTTP 401.
> - **Icon-only top bar**: no balance text next to the robot icon; the balance
>   lives in the tray menu.
> - **Simpler balance rows**: `Balance` is the only balance row unless the key
>   has a spending limit, in which case account balance, API-key remaining, and
>   key usage rows appear. Removed the static `Model:` row and
>   `OPENROUTER_DEFAULT_MODEL`.
> - **Clickable headers**: Balance opens the credits page, Keys opens
>   `/workspaces/default/keys`, Usage opens `/workspaces/default/activity`.
> - **Keys section**: per-key budget lines from `GET /api/v1/keys` — spend /
>   limit for the reset window (Daily / Weekly / Monthly / Total), remaining,
>   and next reset in local time; unlimited keys show `no key limit · $X used`;
>   placeholder when the management key lacks API-key read access.
> - **Usage chart cleanup**: only models with spend above $0.00, most-used
>   first, capped at top 5 with an explicit `top 5 of N models` header and
>   `All N models · Total` row when truncated; totals cover the same dates as
>   the bars; activity datetime strings are normalized; the total row shows a
>   readable date range instead of weekday initials.
> - **Failure handling**: failed refreshes mark the balance `(stale)` and show
>   the error with age; the raw viewer shows the last error; distinct
>   `no API key`, `key store unavailable`, and `fetch failed` states; a credits
>   failure no longer breaks the balance refresh.
> - **Autostart safety**: installer writes only the `.desktop` entry, never
>   copies `.env`, and restricts a legacy plaintext `config.env` to `0600`.
> - **Docs and tests**: Arch setup, secret-store and read-only management-key
>   instructions, updated `AGENTS.md` / `.env.example`, and a headless unittest
>   suite under `tests/`.

## Features

- **Credit balance in the tray menu**: the top bar shows only the robot icon; click it to see `Balance: $12.34`. Clicking the **Balance**, **Keys**, or **Usage** header opens the matching OpenRouter page (credits / keys / activity)
- **Breakdown rows only when relevant**: for a key with a spending limit the menu also shows account balance, API-key remaining, and key usage. For a management/unlimited key those rows are hidden because `Balance` already is the account balance
- **Keys section**: one entry per API key with its budget information. Keys with a spending limit show spend / limit for the reset window (e.g. `$0.11 / $10.00 Monthly`), remaining amount, and next reset time in local time; keys without a limit show `no key limit · $X used`. Needs a Management key with API-key read access, otherwise marked unavailable
- **Usage (last 7 days)**: per-model chart listing only models with spend above $0.00, ordered most used to least used, capped at the top 5 models to keep the menu short. When more than 5 models have spend, the header reads `Usage — top 5 of N models (last 7 days)` and the final row reads `All N models · Total (<date range>): $X`; otherwise the final row is just `Total (<date range>): $X`. Each row's dollar amount covers the same days as its bars; needs a Management key, otherwise marked unavailable
- **Manual refresh** from the tray menu when you want an immediate balance update
- **Auto-refresh** every 5 minutes by default (configurable via env)
- **Balance rule**: `Balance` is the lower of account credits and API-key remaining when the key has a limit; otherwise it is the account credit balance
- **Honest failure states**: a failed refresh keeps `Balance` marked `(stale)` (e.g. `Balance: $12.34 (stale)`) and the menu shows when the last refresh succeeded; `no API key`, `key store unavailable`, and `fetch failed` are distinct
- **Raw JSON viewer** for quick debugging of the API response (or the last error)
- Zero Electron / no browser engine — just GTK3 + Python

## Providing the API key

The key is resolved at startup, in this order (first hit wins):

1. **systemd encrypted credential** — `$CREDENTIALS_DIRECTORY/openrouter_api_key`, when the tracker is launched as a systemd user service with `LoadCredentialEncrypted=openrouter_api_key:/path/to/openrouter_api_key.cred` (strongest at-rest option; see `man systemd-creds`)
2. **`OPENROUTER_API_KEY` in the process environment** — for manual runs only; an `OPENROUTER_API_KEY` line in `.env` or `config.env` is *not* exported into the environment
3. **GNOME Keyring** (`secret-tool`, recommended for the autostart tray)
4. **1Password CLI** (`op read`), only when `OPENROUTER_OP_REF` is set
5. **Legacy plaintext `.env` / `~/.config/openrouter-tracker/config.env`** — still works, prints a warning

A successfully resolved key is kept in memory for the life of the process; failed lookups are retried on the next refresh, so you can store the key after starting the app.

### GNOME Keyring (recommended)

Store the key once (you will be prompted to enter it without echo, so it never lands in shell history):

```bash
secret-tool store --label="OpenRouter tracker key" \
    service openrouter-tracker username api-key
```

Check it is there (prints the key — mind shoulder-surfers):

```bash
secret-tool lookup service openrouter-tracker username api-key
```

The login keyring is unlocked automatically when you sign in to GNOME, so the autostarted tray shows the balance straight away.

### 1Password (optional)

Create an item in the 1Password app (for example a Login item named
"OpenRouter Tracker" in the `Private` vault with the API key in the `credential`
field), then set the reference in `~/.config/openrouter-tracker/config.env` or
your shell environment:

```bash
export OPENROUTER_OP_REF="op://Private/OpenRouter Tracker/credential"
```

The 1Password desktop app must be unlocked when the tracker starts (it stays
working afterwards because the key is cached in memory). If 1Password is locked
at login the bar shows `Key error` until 1Password is unlocked and you refresh.

### Read-only management key (optional, least privilege)

Standard OpenRouter inference keys can always spend credits on models. If you
want a key that can only read credit information and cannot make model calls,
create a **Management API key** at
https://openrouter.ai/settings/management-keys — management keys are rejected
by OpenRouter's completion endpoints.

- **Custom** access level (most restrictive): grant **Billing → Read Only**
  (allows `GET /api/v1/credits` and `GET /api/v1/key`), **API keys →
  Read Only** to list each key's name, limit, and usage in the Keys section
  (`GET /api/v1/keys`), and **Activity → Read Only** if you want the 7-day
  usage chart. Every other route returns `403`.
- **Read only** access level: simpler, but can read more account metadata
  (keys, activity, guardrails, etc.) — still no inference and no writes.

Grants are fixed when a management key is created, so if the Keys section
says it is unavailable, create a new management key with API-key read access
and delete the old one.

Store the management key in GNOME Keyring / 1Password exactly like any other
key. Because it has no spending limit of its own, the menu then shows only
`Balance` (the account balance from `/api/v1/credits`); the account/key detail
rows are hidden. Note that this shows the **account** credit pool, not the
remaining monthly cap of a separate inference key; reading a specific key's
limit would require the management `GET /api/v1/keys` endpoint, which this
fork does not call.

## Quick Start

### 1. Install system dependencies

On Ubuntu/GNOME:

```bash
sudo apt update
sudo apt install gcc pkg-config python3-dev libgtk-3-dev \
    libgirepository-2.0-dev libcairo2-dev gir1.2-ayatanaappindicator3-0.1
```

> If `gir1.2-ayatanaappindicator3-0.1` is not found, try `gir1.2-appindicator3-0.1`.

On Arch Linux (this workstation — these packages are already installed, so you can skip this command):

```bash
sudo pacman -S --needed gnome-shell-extension-appindicator libappindicator \
    python-gobject gtk3 libsecret
```

Also enable the GNOME **AppIndicator and KStatusNotifierItem Support** shell
extension if it is not already on.

### 2. Set up Python environment

Not needed if your system Python already has PyGObject (as on this workstation).
Otherwise:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 3. Store your API key

See [Providing the API key](#providing-the-api-key) above. There is no `.env`
to create for the key. Until a key is stored the menu's Balance line reads
`no API key` (updated line says the same); after storing it, choose **Refresh
now** from the tray menu (or wait for the next 5-minute poll) — no restart
needed.

### 4. Run

```bash
python3 run.py
```

You should see a new robot icon appear in the GNOME top bar (no balance text next to it). Click it to open the menu with the balance and usage details.

## Configuration (Environment Variables)

Set these in `~/.config/openrouter-tracker/config.env` or the project `.env`
(non-secret settings only; or export them in the environment):

| Variable | Default | Description |
|----------|---------|-------------|
| `OPENROUTER_API_KEY` | — | Prefer a secret store; see above. Process environment only for manual runs |
| `OPENROUTER_OP_REF` | — | 1Password secret reference, e.g. `op://Private/OpenRouter Tracker/credential` |
| `OPENROUTER_REFRESH_INTERVAL` | `300` | Poll interval in seconds |
| `OPENROUTER_USAGE_GRAPH_DAYS` | `7` | Days shown in the per-model usage chart |
| `OPENROUTER_BASE_URL` | `https://openrouter.ai` | API base URL |

`/api/v1/credits` is used for account-level credits when the current key is allowed to access it. If OpenRouter returns `403`, the tray will still show API-key remaining and mark account balance as unavailable.

## Auto-start on Login

Install the tracker into GNOME autostart:

```bash
python3 install_autostart.py
```

That creates only:

- `~/.config/autostart/openrouter-tracker.desktop`

It does **not** copy `.env` or any key. If an older version left a plaintext
key in `~/.config/openrouter-tracker/config.env`, the installer restricts that
file to `0600`; move the key to GNOME Keyring and remove the line when you can.

You can also manage startup from the tray menu with the `Launch at login` switch. Its checked state reflects whether the autostart launcher is enabled. If a project `.venv` exists, the launcher runs `.venv/bin/python3`; otherwise it uses the Python that ran the installer. The launcher stores this checkout's absolute path, so rerun `python3 install_autostart.py` if you move or rename the folder.

At login the tracker starts inside the GNOME session, where the session bus and the unlocked login keyring are normally already available. If the first poll runs before the keyring is unlocked, the menu shows `key store unavailable` and the tracker retries on the next refresh (or **Refresh now**). If the robot icon does not appear right after login, verify the AppIndicator shell extension is enabled, or add `X-GNOME-Autostart-Delay=5` to the `.desktop` file so the tracker starts after GNOME Shell finishes loading.

## Project Layout

```
├── AGENTS.md                  # Coding agent instructions
├── README.md                  # Human docs (this file)
├── requirements.txt           # PyGObject
├── run.py                     # Entry point
├── .env.example               # Non-secret settings template
├── install_autostart.py       # GNOME autostart entry (no key copy)
├── tests/                     # unittest suite (no display needed)
└── openrouter_tracker/
    ├── __init__.py
    ├── indicator.py           # GTK / AppIndicator UI
    ├── api.py                 # OpenRouter HTTP client
    ├── credentials.py         # Secret-store key resolution
    └── config.py              # Env defaults
```

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The suite runs headless (stubs Gtk/AppIndicator) and covers the API client,
credential resolution, indicator state/formatting/poll/autostart logic, the
`run.py` entry point, and the autostart installer.

## License

MIT
