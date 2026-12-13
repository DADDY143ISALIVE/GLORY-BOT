# MATRIX GLORY BOT
Owner: Sakin Sixnine (@Sakin6ix9ine)

Matrix edition of the 60K-GLORY-15MIN engine (new upstream: v2 token grant with legacy fallback, squad watchdog,
per-proxy cooldown, persisted engine settings) with the Matrix layer on top: key-only access, Telegram Web App
login, multi-device licenses, admin Licenses panel, Matrix theme.

## Deploy on Railway (the Open Dashboard button)
1. New Project > Deploy from GitHub repo (or `railway up`). `railway.json` and `Procfile` start `python app.py`.
2. Service > Variables: `TELEGRAM_BOT_TOKEN`, `ADMIN_TG_IDS` (first id = owner), `OWNER_PASSWORD`, `ADMIN_PASSWORD`.
3. Service > Settings > Networking > **Generate Domain**. Without a public domain the log shows
   `[TG] No https public URL yet ...` and the button stays hidden, because Telegram only accepts https Web App links.
   Redeploy after generating it so `RAILWAY_PUBLIC_DOMAIN` reaches the app (or set `PUBLIC_URL=https://<that domain>`).
4. Add a **Volume** (mount path e.g. `/data`). It is detected through `RAILWAY_VOLUME_MOUNT_PATH`; without it users,
   keys, accounts and squads are lost on every redeploy.
5. After the redeploy the log shows `Public URL (hosting domain) -> https://.../dashboard` and
   `[TG] dashboard button now opens: ...`; the owner also receives the link in Telegram.

Run only one copy per bot token. Two copies polling the same token give `getUpdates failed ... 409`
(a Railway redeploy overlaps the old and new container for a few seconds, this clears by itself).

## Access
- User sends /start to the bot, taps **Open Dashboard**, enters the license key.
- A key starts counting on first use and works on up to `max_devices` devices (default 1, max 20).
- Admin Telegram ids open the dashboard and `/admin-panel` with no key.
- Bot admin commands: `/genkey [days] [credits] [count] [devices]` (days 0 = lifetime), `/keys`, `/revoke KEY`,
  `/unrevoke KEY`, `/resetbind KEY`, `/devices KEY`, `/setdevices KEY N`, `/rmdevice KEY tg:ID`.
- `REQUIRE_TELEGRAM_APP=0` lets a key work in a normal browser.

## Render
`render.yaml` is included: attach a Disk at `/var/data` and set `MATRIX_DATA_DIR=/var/data`.

## Free 24h trial (self-service)
Set `TRIAL_CHANNELS` (see `.env.example`) and add the bot as an **admin** of each channel. Users then tap
**Free 24h Trial** (or send `/trial`): the bot checks channel membership live with `getChatMember`, and only if every
channel is joined it creates and activates a 24h, 1-device key for that Telegram account.
- One trial per Telegram account, ever; `TRIAL_MAX` (default 200) accounts in total. Claims live in `trials.json`.
- Leaving a channel pauses the key at once (Telegram `chat_member` event) and a sweep every `TRIAL_CHECK_SECONDS`
  covers missed events; rejoining restores it. The 24h clock keeps running while paused. An admin `/revoke` is never lifted.
- `/resettrial TG_ID` (admin) revokes that account's trial key and lets it claim again.
- If the bot cannot read a channel (not admin, wrong id) it fails closed and tells the admins in chat.
