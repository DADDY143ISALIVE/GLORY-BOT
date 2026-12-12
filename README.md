# MATRIX GLORY BOT
Owner: Sakin Sixnine (@Sakin6ix9ine)

## Setup (3 things, all in `app.py`, block "TELEGRAM & LICENSE CONFIG")
1. `TELEGRAM_BOT_TOKEN` - paste the token from @BotFather (or set the env var of the same name on Render).
2. `ADMIN_TG_IDS` - your Telegram numeric id(s), e.g. `[123456789]`. First id = OWNER. Env: `ADMIN_TG_IDS=123,456`.
3. Public URL - Render provides `RENDER_EXTERNAL_URL` automatically; otherwise set `PUBLIC_URL=https://your-app.onrender.com`.

Also change `OWNER_PASSWORD` / `ADMIN_PASSWORD` (env vars) - the defaults are placeholders.

## How access works
- User sends /start to the bot, taps **Open MATRIX GLORY BOT**, enters the license key -> dashboard.
- A key starts counting on first use and links to the first Telegram account that uses it.
- Admin Telegram ids open the dashboard and `/admin-panel` from the bot with no key.
- Admin panel -> **Licenses**: create / revoke / unlink / extend / delete keys.
- Bot admin commands: `/genkey [days] [credits] [count]` (days 0 = lifetime), `/keys`, `/revoke KEY`, `/unrevoke KEY`, `/resetbind KEY`.
- `REQUIRE_TELEGRAM_APP=0` lets a key work in a normal browser (not bound to a Telegram account).

## Render
Start command: `python app.py`. Attach a Disk (e.g. `/var/data`) and set `MATRIX_DATA_DIR=/var/data`,
otherwise users, keys and accounts are lost on every redeploy. See `render.yaml`.
