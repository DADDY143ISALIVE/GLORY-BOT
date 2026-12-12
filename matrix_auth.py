# -*- coding: utf-8 -*-
# ==============================================================================
#  MATRIX GLORY BOT — License keys (multi-device), Telegram Web App verification,
#  Telegram bot (license commands + hook for the full admin command set)
#  Owner: Sakin Sixnine (@Sakin6ix9ine)
#  Pure standard library at import time (aiohttp is imported lazily by the bot).
# ==============================================================================
import asyncio
import copy
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import threading
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl

KEY_PREFIX = "MATRIX"
_KEY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
MAX_DEVICES_CAP = 100
_DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


def normalize_key(raw: Any) -> str:
    return "".join(str(raw or "").split()).upper()


def valid_device_id(raw: Any) -> bool:
    return bool(_DEVICE_ID_RE.match(str(raw or "")))


def license_status(rec: dict, now: Optional[float] = None) -> str:
    """revoked | unused | expired | active (same rules as the admin panel filter)."""
    now = time.time() if now is None else now
    if rec.get("revoked"):
        return "revoked"
    if rec.get("activated_at") is None:
        return "unused"
    exp = rec.get("expires_at")
    if exp and now >= float(exp):
        return "expired"
    return "active"


# ------------------------------------------------------------------ license store
class LicenseStore:
    """JSON-backed license keys.

    rec: days, credits, created, note, revoked, activated_at, expires_at (0 = lifetime),
    tg_id (first Telegram id that used the key, informational), owner_user (the dashboard
    account every device of this key shares: credits and guilds are per key),
    max_devices (how many devices may be signed in with this key at once) and
    devices {device_id: {label, tg_id, ip, ua, first, last}}.

    A device is a browser / Telegram Web App install identified by a random id that the
    page stores locally. The limit is on the number of registered devices, so a client
    that invents new ids only burns its own slots; an admin can remove devices at any time
    and the removed device loses its session on the next request.
    """

    def __init__(self, path: str, default_devices: int = 1):
        self.path = path
        self.default_devices = max(1, min(MAX_DEVICES_CAP, int(default_devices)))
        self._lock = threading.RLock()
        self._data: Dict[str, dict] = {}
        self._load()

    # -- persistence
    def _load(self) -> None:
        with self._lock:
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    d = json.load(f)
                self._data = {k: v for k, v in d.items() if isinstance(v, dict)} if isinstance(d, dict) else {}
            except FileNotFoundError:
                self._data = {}
            except Exception:
                self._data = {}
            if self._migrate():
                try:
                    self._save()
                except Exception:
                    pass

    def _save(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._data, f, indent=2)
        os.replace(tmp, self.path)

    @staticmethod
    def _owner_user_for(key: str, tg_id: Optional[str]) -> str:
        if tg_id:
            return "tg" + str(tg_id)
        return "k" + hashlib.sha256(key.encode()).hexdigest()[:10]

    def _migrate(self) -> bool:
        """Upgrade records written by the single-device version. Returns True if anything changed.
        A legacy Telegram-bound key keeps its one slot as a placeholder device that is adopted by the
        first device opened from that same Telegram account. Legacy keys that were already activated
        get max_devices = 1; raise it with /setdevices or the admin panel."""
        changed = False
        for k, rec in self._data.items():
            if not isinstance(rec.get("devices"), dict):
                rec["devices"] = {}
                changed = True
            md = rec.get("max_devices")
            if not isinstance(md, int) or isinstance(md, bool) or md < 1:
                rec["max_devices"] = 1
                changed = True
            if rec.get("activated_at") is not None:
                if not rec.get("owner_user"):
                    rec["owner_user"] = self._owner_user_for(k, rec.get("tg_id"))
                    changed = True
                if rec.get("tg_id") and not rec["devices"]:
                    ts = float(rec.get("activated_at") or 0)
                    rec["devices"]["legacy-tg" + str(rec["tg_id"])] = {
                        "label": "legacy (Telegram " + str(rec["tg_id"]) + ")", "tg_id": str(rec["tg_id"]),
                        "ip": "", "ua": "", "first": ts, "last": ts, "legacy": True,
                    }
                    changed = True
        return changed

    # -- creation / lookup
    @staticmethod
    def _new_key() -> str:
        parts = ["".join(secrets.choice(_KEY_ALPHABET) for _ in range(4)) for _ in range(3)]
        return KEY_PREFIX + "-" + "-".join(parts)

    def generate(self, days: int = 30, credits: int = 0, count: int = 1, note: str = "",
                 max_devices: Optional[int] = None) -> List[str]:
        days = max(0, int(days))
        credits = max(0, int(credits))
        count = max(1, min(50, int(count)))
        md = self.default_devices if max_devices is None else max(1, min(MAX_DEVICES_CAP, int(max_devices)))
        out: List[str] = []
        with self._lock:
            for _ in range(count):
                k = self._new_key()
                while k in self._data:
                    k = self._new_key()
                self._data[k] = {
                    "days": days, "credits": credits, "created": time.time(),
                    "note": str(note or "")[:80], "revoked": False,
                    "activated_at": None, "expires_at": None, "tg_id": None,
                    "owner_user": None, "max_devices": md, "devices": {},
                }
                out.append(k)
            self._save()
        return out

    def get(self, key: str) -> Optional[dict]:
        with self._lock:
            rec = self._data.get(normalize_key(key))
            return copy.deepcopy(rec) if rec else None

    @staticmethod
    def _expired(rec: dict, now: float) -> bool:
        exp = rec.get("expires_at")
        return bool(exp) and now >= float(exp)

    # -- login / session
    def activate(self, key: str, tg_id: Optional[str], device_id: str, ip: str = "", ua: str = "",
                 label: str = "") -> Tuple[bool, str, Optional[dict], bool]:
        """Register (or refresh) a device for a key. Returns (ok, error, record, first_activation).
        Nothing is modified when the call fails."""
        k = normalize_key(key)
        now = time.time()
        with self._lock:
            rec = self._data.get(k)
            if not rec:
                return False, "Invalid key", None, False
            if rec.get("revoked"):
                return False, "This key has been revoked", None, False
            if not valid_device_id(device_id):
                return False, "Device ID missing - reload the page and try again", None, False
            first = rec.get("activated_at") is None
            if not first and self._expired(rec, now):
                return False, "This key has expired", None, False
            devs = rec.setdefault("devices", {})
            dev = devs.get(device_id)
            if dev is None and tg_id:
                for did, d in list(devs.items()):
                    if d.get("legacy") and str(d.get("tg_id")) == str(tg_id):
                        dev = devs.pop(did)
                        dev.pop("legacy", None)
                        devs[device_id] = dev
                        break
            if dev is None:
                maxd = max(1, int(rec.get("max_devices", 1) or 1))
                if len(devs) >= maxd:
                    return False, (f"Device limit reached ({len(devs)}/{maxd}). "
                                   "Ask the admin to remove a device or raise the limit"), None, False
                dev = {"first": now}
                devs[device_id] = dev
            dev.update({"label": str(label or "")[:40], "tg_id": str(tg_id) if tg_id else dev.get("tg_id"),
                        "ip": str(ip or "")[:64], "ua": str(ua or "")[:160], "last": now})
            if first:
                rec["activated_at"] = now
                d_days = int(rec.get("days", 0) or 0)
                rec["expires_at"] = (now + d_days * 86400) if d_days > 0 else 0
                rec["owner_user"] = self._owner_user_for(k, tg_id)
            if tg_id and not rec.get("tg_id"):
                rec["tg_id"] = str(tg_id)
            self._save()
            return True, "", copy.deepcopy(rec), first

    def session_ok(self, key: str, device_id: Optional[str]) -> bool:
        k = normalize_key(key)
        with self._lock:
            rec = self._data.get(k)
            if not rec or rec.get("revoked") or rec.get("activated_at") is None:
                return False
            now = time.time()
            if self._expired(rec, now):
                return False
            dev = (rec.get("devices") or {}).get(str(device_id or ""))
            if dev is None:
                return False
            if now - float(dev.get("last", 0) or 0) > 300:
                dev["last"] = now
                try:
                    self._save()
                except Exception:
                    pass
            return True

    # -- admin views
    def listing(self) -> List[dict]:
        with self._lock:
            out = []
            for k, v in self._data.items():
                r = copy.deepcopy(v)
                r["devices"] = self._device_rows(v)
                r["key"] = k
                out.append(r)
        out.sort(key=lambda x: x.get("created", 0), reverse=True)
        return out

    @staticmethod
    def _device_rows(rec: dict) -> List[dict]:
        rows = [{"id": did, **d} for did, d in (rec.get("devices") or {}).items()]
        rows.sort(key=lambda x: x.get("last", 0), reverse=True)
        return rows

    def device_list(self, key: str) -> Optional[List[dict]]:
        with self._lock:
            rec = self._data.get(normalize_key(key))
            return copy.deepcopy(self._device_rows(rec)) if rec else None

    # -- admin actions
    def action(self, key: str, action: str, days: int = 0, arg: str = "") -> Tuple[bool, str]:
        k = normalize_key(key)
        with self._lock:
            rec = self._data.get(k)
            if not rec:
                return False, "Key not found"
            if action == "revoke":
                rec["revoked"] = True
            elif action == "unrevoke":
                rec["revoked"] = False
            elif action in ("reset_bind", "clear_devices"):
                rec["devices"] = {}
                rec["tg_id"] = None
            elif action == "set_devices":
                try:
                    n = int(str(arg).strip())
                except ValueError:
                    return False, "Device limit must be a number"
                if n < 1 or n > MAX_DEVICES_CAP:
                    return False, f"Device limit must be 1-{MAX_DEVICES_CAP}"
                used = len(rec.get("devices") or {})
                if n < used:
                    return False, f"{used} devices are signed in - remove some first"
                rec["max_devices"] = n
            elif action == "remove_device":
                ref = str(arg or "").strip()
                devs = rec.get("devices") or {}
                hits = [d for d in devs if d == ref] or (
                    [d for d in devs if d.startswith(ref)] if len(ref) >= 4 else [])
                if not hits:
                    return False, "Device not found"
                if len(hits) > 1:
                    return False, "More than one device matches - use a longer id"
                del devs[hits[0]]
            elif action == "delete":
                del self._data[k]
            elif action == "extend":
                days = int(days)
                if days <= 0:
                    return False, "Days must be positive"
                if rec.get("activated_at") is None:
                    rec["days"] = int(rec.get("days", 0)) + days
                elif rec.get("expires_at"):
                    base = max(float(rec["expires_at"]), time.time())
                    rec["expires_at"] = base + days * 86400
            elif action == "lifetime":
                rec["days"] = 0
                if rec.get("activated_at") is not None:
                    rec["expires_at"] = 0
            else:
                return False, "Unknown action"
            self._save()
            return True, ""

    def purge_expired_unused_revoked(self) -> int:
        with self._lock:
            dead = [k for k, v in self._data.items() if v.get("revoked")]
            for k in dead:
                del self._data[k]
            if dead:
                self._save()
            return len(dead)


# ------------------------------------------------------------------ Telegram Web App
def verify_init_data(init_data: str, bot_token: str, max_age: int = 86400 * 3) -> Optional[dict]:
    """Validate Telegram WebApp initData (HMAC-SHA256 with key 'WebAppData').
    Returns the Telegram user dict (contains 'id') or None."""
    try:
        if not init_data or not bot_token:
            return None
        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
        got = pairs.pop("hash", None)
        if not got:
            return None
        check = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
        secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
        calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calc, got):
            return None
        auth_date = int(pairs.get("auth_date", "0"))
        if auth_date <= 0 or time.time() - auth_date > max_age:
            return None
        user = json.loads(pairs.get("user", "{}"))
        if not isinstance(user, dict) or not str(user.get("id", "")).isdigit():
            return None
        return user
    except Exception:
        return None


class RateLimiter:
    def __init__(self, max_fail: int = 8, window: int = 600):
        self.max_fail, self.window = max_fail, window
        self._fails: Dict[str, List[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, ip: str) -> List[float]:
        cut = time.time() - self.window
        lst = [t for t in self._fails.get(ip, []) if t > cut]
        if lst:
            self._fails[ip] = lst
        else:
            self._fails.pop(ip, None)
        return lst

    def allowed(self, ip: str) -> bool:
        with self._lock:
            return len(self._prune(ip)) < self.max_fail

    def fail(self, ip: str) -> None:
        with self._lock:
            self._prune(ip)
            self._fails.setdefault(ip, []).append(time.time())

    def reset(self, ip: str) -> None:
        with self._lock:
            self._fails.pop(ip, None)


# ------------------------------------------------------------------ Telegram bot
def format_expiry(rec: dict) -> str:
    if rec.get("activated_at") is None:
        d = int(rec.get("days", 0))
        return "starts on first use (" + (f"{d} days" if d else "lifetime") + ")"
    exp = rec.get("expires_at")
    if not exp:
        return "lifetime"
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(float(exp)))


def _fmt_ts(ts: Any) -> str:
    try:
        return time.strftime("%m-%d %H:%M", time.gmtime(float(ts))) if ts else "-"
    except Exception:
        return "-"


def _chunks(text: str, limit: int = 3800) -> List[str]:
    out: List[str] = []
    cur = ""
    for line in text.split("\n"):
        while len(line) > limit:
            if cur:
                out.append(cur)
                cur = ""
            out.append(line[:limit])
            line = line[limit:]
        if len(cur) + len(line) + 1 > limit:
            out.append(cur)
            cur = line
        else:
            cur = cur + "\n" + line if cur else line
    if cur:
        out.append(cur)
    return out or [""]


# admin_exec(cmd, args, rest, uid, is_owner) -> HTML reply, or None if the command is unknown
AdminExec = Callable[[str, List[str], str, int, bool], Awaitable[Optional[str]]]

LICENSE_HELP = (
    "<b>Licenses</b>\n"
    "/genkey [days] [credits] [count] [devices] - create keys (days 0 = lifetime)\n"
    "/keys [all|unused|active|expired|revoked] - latest 15 keys\n"
    "/key KEY - full details + devices\n"
    "/revoke KEY | /unrevoke KEY | /delkey KEY | /purgekeys (delete all revoked)\n"
    "/extend KEY DAYS | /lifetime KEY\n"
    "/devices KEY - list devices | /setdevices KEY N - device limit\n"
    "/kick KEY DEVICE_ID - remove one device | /resetbind KEY - remove all devices"
)


class TelegramBot:
    """Long-polling bot (no webhook needed, works on Render). Sends a button that
    opens the dashboard as a Telegram Web App. Admin ids can manage everything by chat:
    license commands live here, the rest of the admin panel comes through admin_exec."""

    def __init__(self, token: str, store: LicenseStore, public_url: Callable[[], str],
                 admin_ids: List[int], owner_handle: str, log: Callable[[str], None],
                 admin_exec: Optional[AdminExec] = None, extra_help: str = ""):
        self.token = token
        self.store = store
        self.public_url = public_url
        self.admin_ids = [int(x) for x in admin_ids]
        self.owner_handle = owner_handle
        self.log = log
        self.admin_exec = admin_exec
        self.extra_help = extra_help
        self._session = None
        self._offset = 0

    async def _call(self, method: str, payload: Optional[dict] = None, timeout: float = 15) -> Optional[dict]:
        import aiohttp
        try:
            async with self._session.post(
                f"https://api.telegram.org/bot{self.token}/{method}", json=payload or {},
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as r:
                d = await r.json(content_type=None)
                return d if isinstance(d, dict) else None
        except Exception as e:
            self.log(f"[TG] {method} failed: {type(e).__name__}")
            return None

    def _open_markup(self) -> Optional[dict]:
        url = (self.public_url() or "").rstrip("/")
        rows = []
        if url.startswith("https://"):
            rows.append([{"text": "Open MATRIX GLORY BOT", "web_app": {"url": url + "/dashboard"}}])
        rows.append([{"text": "Get Key - @" + self.owner_handle, "url": "https://t.me/" + self.owner_handle}])
        return {"inline_keyboard": rows}

    async def _send(self, chat_id: int, text: str, markup: Optional[dict] = None) -> None:
        parts = _chunks(text)
        for i, part in enumerate(parts):
            p: Dict[str, Any] = {"chat_id": chat_id, "text": part, "parse_mode": "HTML",
                                 "disable_web_page_preview": True}
            if markup and i == len(parts) - 1:
                p["reply_markup"] = markup
            await self._call("sendMessage", p)

    # -- license commands (need only the store)
    def _license_cmd(self, cmd: str, args: List[str], uid: int) -> Optional[str]:
        e = html.escape
        if cmd == "/genkey":
            try:
                days = int(args[0]) if len(args) > 0 else 30
                credits = int(args[1]) if len(args) > 1 else 0
                count = int(args[2]) if len(args) > 2 else 1
                devices = int(args[3]) if len(args) > 3 else None
            except ValueError:
                return "Usage: /genkey [days] [credits] [count] [devices]"
            if days < 0 or credits < 0 or count < 1 or (devices is not None and devices < 1):
                return "Usage: /genkey [days] [credits] [count] [devices]"
            keys = self.store.generate(days, credits, count, note=f"tg:{uid}", max_devices=devices)
            md = devices if devices is not None else self.store.default_devices
            return (f"Created {len(keys)} key(s) - {days or 'lifetime'} days, {credits} credits, "
                    f"{min(md, MAX_DEVICES_CAP)} device(s) each:\n" + "\n".join(f"<code>{k}</code>" for k in keys))
        if cmd == "/keys":
            flt = (args[0].lower() if args else "all")
            if flt not in ("all", "unused", "active", "expired", "revoked"):
                return "Usage: /keys [all|unused|active|expired|revoked]"
            rows = [r for r in self.store.listing() if flt == "all" or license_status(r) == flt]
            total = len(rows)
            rows = rows[:15]
            if not rows:
                return "No matching keys."
            lines = [f"<code>{r['key']}</code> | {license_status(r)} | {e(format_expiry(r))} | "
                     f"dev {len(r['devices'])}/{r.get('max_devices', 1)}"
                     + (f" | {e(r['note'])}" if r.get("note") else "") for r in rows]
            return f"{total} key(s), showing {len(rows)}:\n" + "\n".join(lines)
        if cmd == "/purgekeys":
            return f"Deleted {self.store.purge_expired_unused_revoked()} revoked key(s)."
        if not args:
            return None
        key = args[0]
        if cmd == "/key":
            rec = self.store.get(key)
            if not rec:
                return "Key not found"
            devs = self.store.device_list(key) or []
            head = (f"<code>{e(normalize_key(key))}</code>\nstatus: {license_status(rec)}\n"
                    f"time: {e(format_expiry(rec))}\ncredits: {rec.get('credits', 0)}\n"
                    f"devices: {len(devs)}/{rec.get('max_devices', 1)}"
                    + (f"\nnote: {e(rec['note'])}" if rec.get("note") else ""))
            return head + ("\n" + self._device_lines(devs) if devs else "")
        if cmd == "/devices":
            devs = self.store.device_list(key)
            if devs is None:
                return "Key not found"
            rec = self.store.get(key) or {}
            return (f"Devices {len(devs)}/{rec.get('max_devices', 1)}:\n" + self._device_lines(devs)) if devs \
                else f"No devices yet (limit {rec.get('max_devices', 1)})."
        simple = {"/revoke": "revoke", "/unrevoke": "unrevoke", "/resetbind": "clear_devices",
                  "/delkey": "delete", "/lifetime": "lifetime"}
        if cmd in simple:
            ok, err = self.store.action(key, simple[cmd])
            return "Done." if ok else err
        if cmd == "/extend":
            try:
                days = int(args[1])
            except (IndexError, ValueError):
                return "Usage: /extend KEY DAYS"
            ok, err = self.store.action(key, "extend", days)
            return "Done." if ok else err
        if cmd == "/setdevices":
            if len(args) < 2:
                return "Usage: /setdevices KEY N"
            ok, err = self.store.action(key, "set_devices", arg=args[1])
            return "Done." if ok else err
        if cmd == "/kick":
            if len(args) < 2:
                return "Usage: /kick KEY DEVICE_ID (first 4+ characters are enough, see /devices KEY)"
            ok, err = self.store.action(key, "remove_device", arg=args[1])
            return "Done." if ok else err
        return None

    @staticmethod
    def _device_lines(devs: List[dict]) -> str:
        e = html.escape
        return "\n".join(
            f"<code>{e(d['id'][:10])}</code> {e(d.get('label') or '-')}"
            + (f" | tg {e(str(d['tg_id']))}" if d.get("tg_id") else "")
            + f" | {e(d.get('ip') or '-')} | last {_fmt_ts(d.get('last'))}" for d in devs)

    async def _handle(self, msg: dict) -> None:
        chat_id = msg.get("chat", {}).get("id")
        user = msg.get("from") or {}
        uid = int(user.get("id", 0) or 0)
        text = str(msg.get("text") or "").strip()
        if not chat_id or not text.startswith("/"):
            return
        parts = text.split()
        cmd = parts[0].split("@")[0].lower()
        args = parts[1:]
        rest = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        is_admin = uid in self.admin_ids
        is_owner = bool(self.admin_ids) and uid == self.admin_ids[0]
        if cmd in ("/start", "/open", "/dashboard"):
            await self._send(chat_id,
                "<b>MATRIX GLORY BOT</b>\nTap the button below, then enter your license key.\n"
                f"Need a key? Contact @{html.escape(self.owner_handle)}.", self._open_markup())
        elif cmd == "/id":
            await self._send(chat_id, f"Your Telegram ID: <code>{uid}</code>")
        elif cmd == "/help":
            lines = ["/start - open the dashboard", "/id - show your Telegram ID"]
            out = "\n".join(lines)
            if is_admin:
                out += "\n\n" + LICENSE_HELP + (("\n\n" + self.extra_help) if self.extra_help else "")
            await self._send(chat_id, out)
        elif is_admin:
            reply = self._license_cmd(cmd, args, uid)
            if reply is None and self.admin_exec:
                try:
                    reply = await self.admin_exec(cmd, args, rest, uid, is_owner)
                except Exception as ex:
                    self.log(f"[TG] admin command {cmd} failed: {type(ex).__name__}")
                    reply = "Command failed: " + html.escape(f"{type(ex).__name__}: {ex}")
            if reply is not None:
                await self._send(chat_id, reply)

    async def run(self, session) -> None:
        self._session = session
        me = await self._call("getMe")
        if not (me and me.get("ok")):
            self.log("[TG] Bot token rejected by Telegram (getMe failed) - bot not started")
            return
        self.log(f"[TG] Bot online as @{me['result'].get('username')}")
        await self._call("deleteWebhook", {"drop_pending_updates": False})
        url = (self.public_url() or "").rstrip("/")
        if url.startswith("https://"):
            await self._call("setChatMenuButton", {"menu_button": {
                "type": "web_app", "text": "Open", "web_app": {"url": url + "/dashboard"}}})
        while True:
            try:
                d = await self._call("getUpdates", {"offset": self._offset, "timeout": 25,
                                                    "allowed_updates": ["message"]}, timeout=40)
                if not d or not d.get("ok"):
                    await asyncio.sleep(5)
                    continue
                for u in d.get("result", []):
                    self._offset = int(u["update_id"]) + 1
                    if "message" in u:
                        try:
                            await self._handle(u["message"])
                        except Exception as e:
                            self.log(f"[TG] handler error: {type(e).__name__}")
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(5)
