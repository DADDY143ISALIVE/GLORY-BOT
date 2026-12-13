# MATRIX GLORY BOT
Owner: Sakin Sixnine (@Sakin6ix9ine)

## Setup (3 things, all in `app.py`, block "TELEGRAM & LICENSE CONFIG")
1. `TELEGRAM_BOT_TOKEN` - paste the token from @BotFather (or set the env var of the same name on Render).
2. `ADMIN_TG_IDS` - your Telegram numeric id(s), e.g. `[123456789]`. First id = OWNER. Env: `ADMIN_TG_IDS=123,456`.
3. Public URL - Render provides `RENDER_EXTERNAL_URL` automatically; otherwise set `PUBLIC_URL=https://your-app.onrender.com`.

Also change `OWNER_PASSWORD` / `ADMIN_PASSWORD` (env vars) - the defaults are placeholders.

## How access works
- User sends /start to the bot, taps **Open MATRIX GLORY BOT**, enters the license key -> dashboard.
- A key starts counting on first use. It can be used on up to `max_devices` devices (default 1, max 20). A device is a verified Telegram account, or a browser (long-lived `mdev` cookie) when `REQUIRE_TELEGRAM_APP=0`. Devices of the same Telegram account are one slot.
- Admin Telegram ids open the dashboard and `/admin-panel` from the bot with no key.
- Admin panel -> **Licenses**: create / revoke / unlink / extend / delete keys.
- Bot admin commands: `/genkey [days] [credits] [count] [devices]` (days 0 = lifetime), `/keys`, `/revoke KEY`, `/unrevoke KEY`, `/resetbind KEY` (unlink all devices), `/devices KEY`, `/setdevices KEY N`, `/rmdevice KEY tg:ID`.
- Every user only sees and controls the bots, squads, logs and history they launched themselves. Each Telegram account is its own user; browser devices on one key share one user.
- `REQUIRE_TELEGRAM_APP=0` lets a key work in a normal browser (not bound to a Telegram account).

## Render
Start command: `python app.py`. Attach a Disk (e.g. `/var/data`) and set `MATRIX_DATA_DIR=/var/data`,
otherwise users, keys and accounts are lost on every redeploy. See `render.yaml`.

## Railway (open-panel button)
1. New Project > Deploy from GitHub repo (or `railway up`). `railway.json` sets the start command (`python app.py`) and the healthcheck (`/api/ping`).
2. **Settings > Networking > Generate Domain** on the service. Without a public domain there is no https URL, so the bot logs
   `No https public URL yet` and the Open button stays hidden. Railway redeploys and sets `RAILWAY_PUBLIC_DOMAIN`; the app reads it by itself.
   Own domain instead: set `PUBLIC_URL=https://your-domain` in Variables.
3. Variables: `TELEGRAM_BOT_TOKEN`, `ADMIN_TG_IDS`, `OWNER_PASSWORD`, `ADMIN_PASSWORD`. `PORT` is set by Railway.
4. Add a **Volume** (mount `/data`). `RAILWAY_VOLUME_MOUNT_PATH` is used as the data folder automatically, so keys, users and accounts survive redeploys.
5. Run only one copy per bot token (a second one polling the same token gives a 409 in the log). Local `KILL_OLD` is off on hosting platforms.
