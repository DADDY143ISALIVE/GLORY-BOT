# -*- coding: utf-8 -*-
# ==============================================================================
#  MATRIX GLORY BOT — License keys, Telegram Web App verification, Telegram bot
#  Owner: Sakin Sixnine (@Sakin6ix9ine)
#  Pure standard library at import time (aiohttp is imported lazily by the bot).
# ==============================================================================
import asyncio
import hashlib
import hmac
import html
import json
import os
import secrets
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl

KEY_PREFIX = "MATRIX"


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, "") or default))
    except ValueError:
        return default


# Devices one key may use at the same time (per-key `max_devices` overrides it).
DEFAULT_MAX_DEVICES = _env_int("DEFAULT_MAX_DEVICES", 3)
DEVICE_LIMIT_MSG = "Device limit reached"
_KEY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def normalize_key(raw: Any) -> str:
    return "".join(str(raw or "").split()).upper()


# ------------------------------------------------------------------ license store
class LicenseStore:
    """JSON-backed license keys. rec: days, credits, created, note, revoked,
    activated_at, expires_at (0 = lifetime), tg_id (Telegram id of the first user = wallet owner),
    max_devices (0/missing = DEFAULT_MAX_DEVICES), devices {device_key: {tg_id, first, last, pending}}."""

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.RLock()
        self._data: Dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        with self._lock:
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    d = json.load(f)
                self._data = d if isinstance(d, dict) else {}
            except FileNotFoundError:
                self._data = {}
            except Exception:
                self._data = {}

    def _save(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._data, f, indent=2)
        os.replace(tmp, self.path)

    @staticmethod
    def _new_key() -> str:
        parts = ["".join(secrets.choice(_KEY_ALPHABET) for _ in range(4)) for _ in range(3)]
        return KEY_PREFIX + "-" + "-".join(parts)

    def generate(self, days: int = 30, credits: int = 0, count: int = 1, note: str = "",
                 max_devices: int = 0) -> List[str]:
        days = max(0, int(days))
        credits = max(0, int(credits))
        count = max(1, min(50, int(count)))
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
                    "max_devices": max(0, min(100, int(max_devices or 0))), "devices": {},
                }
                out.append(k)
            self._save()
        return out

    def get(self, key: str) -> Optional[dict]:
        with self._lock:
            rec = self._data.get(normalize_key(key))
            return dict(rec) if rec else None

    @staticmethod
    def _expired(rec: dict, now: float) -> bool:
        exp = rec.get("expires_at")
        return bool(exp) and now >= float(exp)

    @staticmethod
    def device_limit(rec: dict) -> int:
        try:
            n = int(rec.get("max_devices") or 0)
        except (TypeError, ValueError):
            n = 0
        return n if n > 0 else DEFAULT_MAX_DEVICES

    @staticmethod
    def _devs(rec: dict) -> dict:
        """Device table of a record. Keys activated before devices existed had one bound Telegram id;
        it becomes a 'pending' device that the first real device of that account adopts (no extra slot)."""
        devs = rec.get("devices")
        if not isinstance(devs, dict):
            devs = {}
            rec["devices"] = devs
            if rec.get("tg_id") and rec.get("activated_at") is not None:
                t = float(rec.get("activated_at") or time.time())
                devs["tg" + str(rec["tg_id"])] = {"tg_id": str(rec["tg_id"]), "first": t, "last": t, "pending": True}
        return devs

    @staticmethod
    def _clean_device_id(device_id: Optional[str]) -> str:
        d = "".join(ch for ch in str(device_id or "") if ch.isalnum())[:32]
        return d if len(d) >= 8 else ""

    def activate(self, key: str, tg_id: Optional[str], device_id: Optional[str] = None
                 ) -> Tuple[bool, str, Optional[dict], bool]:
        """Returns (ok, error, record, first_activation).
        device_id = id of the browser / Telegram client opening the dashboard (None when the key is
        sent in the bot chat: that only reserves a pending slot for the Telegram account until its
        first dashboard open). One key may be used on up to device_limit(rec) devices."""
        k = normalize_key(key)
        now = time.time()
        with self._lock:
            rec = self._data.get(k)
            if not rec:
                return False, "Invalid key", None, False
            if rec.get("revoked"):
                return False, "This key has been revoked", None, False
            first = rec.get("activated_at") is None
            if not first and self._expired(rec, now):
                return False, "This key has expired", None, False
            did = self._clean_device_id(device_id)
            if not did and not tg_id:
                return False, "Device could not be identified - open it from the bot", None, False
            devs = self._devs(rec)
            limit = self.device_limit(rec)
            tg = str(tg_id) if tg_id else ""
            pending_key = "tg" + tg if tg else ""

            dev_key = ""
            if did:
                dev_key = ("tg" + tg + ":" if tg else "web:") + did
                if dev_key not in devs:
                    if pending_key and devs.get(pending_key, {}).get("pending"):
                        entry = devs.pop(pending_key)
                        entry.pop("pending", None)
                        devs[dev_key] = entry          # adopt the reserved slot
                    elif len(devs) >= limit:
                        return False, (f"{DEVICE_LIMIT_MSG} ({len(devs)}/{limit} devices in use). "
                                       "Ask the owner to reset devices or raise the limit"), None, False
                    else:
                        devs[dev_key] = {"tg_id": tg or None, "first": now, "last": now}
                devs[dev_key]["last"] = now
            else:
                if not any(str(d.get("tg_id") or "") == tg for d in devs.values()):
                    if len(devs) >= limit:
                        return False, (f"{DEVICE_LIMIT_MSG} ({len(devs)}/{limit} devices in use). "
                                       "Ask the owner to reset devices or raise the limit"), None, False
                    devs[pending_key] = {"tg_id": tg, "first": now, "last": now, "pending": True}

            if first:
                rec["bonus_pending"] = True
                rec["activated_at"] = now
                rec["expires_at"] = (now + int(rec.get("days", 0)) * 86400) if int(rec.get("days", 0)) > 0 else 0
            if tg and not rec.get("tg_id"):
                rec["tg_id"] = tg
            self._save()
            out = dict(rec)
            out["device_key"] = dev_key
            return True, "", out, first

    def find_for_tg(self, tg_id: str) -> Optional[str]:
        """Newest usable key already linked to this Telegram id (used to open the
        dashboard without asking for the key again after the bot activated it)."""
        now = time.time()
        with self._lock:
            best, best_t = None, -1.0
            for k, rec in self._data.items():
                devs = rec.get("devices") if isinstance(rec.get("devices"), dict) else {}
                mine = str(rec.get("tg_id") or "") == str(tg_id) or any(
                    str(d.get("tg_id") or "") == str(tg_id) for d in devs.values())
                if not mine or rec.get("revoked"):
                    continue
                if rec.get("activated_at") is None or self._expired(rec, now):
                    continue
                if float(rec.get("activated_at") or 0) > best_t:
                    best, best_t = k, float(rec.get("activated_at") or 0)
            return best

    def claim_bonus(self, key: str) -> int:
        """Credits of a key, returned exactly once after its first activation (whether that
        happened in the bot chat or in the web page). Keys activated before this field
        existed have no pending flag and never pay twice."""
        with self._lock:
            rec = self._data.get(normalize_key(key))
            if not rec or not rec.get("bonus_pending"):
                return 0
            rec["bonus_pending"] = False
            self._save()
            return max(0, int(rec.get("credits", 0)))

    def session_ok(self, key: str, tg_id: Optional[str], device_key: Optional[str] = None) -> bool:
        """Key still valid (not revoked/expired). With device_key, the device must still be
        registered, so 'reset devices' signs those devices out."""
        with self._lock:
            rec = self._data.get(normalize_key(key))
            if not rec or rec.get("revoked") or rec.get("activated_at") is None:
                return False
            if self._expired(rec, time.time()):
                return False
            if device_key:
                devs = rec.get("devices")
                return isinstance(devs, dict) and device_key in devs
            return True

    def listing(self) -> List[dict]:
        with self._lock:
            out = [{"key": k, **v} for k, v in self._data.items()]
        out.sort(key=lambda x: x.get("created", 0), reverse=True)
        return out

    def action(self, key: str, action: str, days: int = 0, value: int = 0) -> Tuple[bool, str]:
        k = normalize_key(key)
        with self._lock:
            rec = self._data.get(k)
            if not rec:
                return False, "Key not found"
            if action == "revoke":
                rec["revoked"] = True
            elif action == "unrevoke":
                rec["revoked"] = False
            elif action == "reset_bind":
                rec["tg_id"] = None
                rec["devices"] = {}
            elif action == "reset_devices":
                rec["devices"] = {}
            elif action == "set_limit":
                try:
                    n = int(value)
                except (TypeError, ValueError):
                    n = 0
                if not 1 <= n <= 100:
                    return False, "Device limit must be 1-100"
                rec["max_devices"] = n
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


# ------------------------------------------------------------------ Telegram identity
class TgDirectory:
    """Everyone the bot or the Web App has seen, keyed by Telegram numeric id (the only stable identity;
    usernames and names can change). path=None keeps it in memory only."""

    def __init__(self, path: Optional[str] = None):
        self.path = path
        self._lock = threading.RLock()
        self._data: Dict[str, dict] = {}
        if path:
            try:
                with open(path, "r", encoding="utf-8") as f:
                    d = json.load(f)
                self._data = d if isinstance(d, dict) else {}
            except Exception:
                self._data = {}

    def _save(self) -> None:
        if not self.path:
            return
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._data, f)
        os.replace(tmp, self.path)

    def touch(self, user: Optional[dict]) -> None:
        """Record a Telegram user dict (from a bot message or verified Web App initData)."""
        if not isinstance(user, dict) or user.get("is_bot"):
            return
        uid = str(user.get("id", ""))
        if not uid.isdigit():
            return
        prof = {k: str(user.get(k) or "")[:64] for k in ("first_name", "last_name", "username")}
        now = time.time()
        with self._lock:
            rec = self._data.get(uid)
            if rec is None:
                self._data[uid] = {**prof, "first_seen": now, "last_seen": now}
                self._save()
                return
            changed = any(rec.get(k) != v for k, v in prof.items())
            if changed or now - float(rec.get("last_seen") or 0) > 600:
                rec.update(prof)
                rec["last_seen"] = now
                self._save()

    def get(self, tg_id: Any) -> dict:
        with self._lock:
            return dict(self._data.get(str(tg_id), {}))

    def display(self, tg_id: Any) -> str:
        r = self.get(tg_id)
        if r.get("username"):
            return "@" + r["username"]
        name = (str(r.get("first_name") or "") + " " + str(r.get("last_name") or "")).strip()
        return name or ("tg" + str(tg_id))

    def find(self, query: str) -> Optional[str]:
        q = str(query or "").strip().lstrip("@").lower()
        if not q:
            return None
        with self._lock:
            if q.isdigit():
                return q if q in self._data else None
            for uid, r in self._data.items():
                if str(r.get("username") or "").lower() == q:
                    return uid
        return None

    def recent(self, n: int = 10) -> List[Tuple[str, dict]]:
        with self._lock:
            rows = sorted(self._data.items(), key=lambda kv: float(kv[1].get("last_seen") or 0), reverse=True)
            return [(k, dict(v)) for k, v in rows[:n]]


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


def format_devices(rec: dict) -> str:
    devs = rec.get("devices") if isinstance(rec.get("devices"), dict) else {}
    used = len(devs)
    if used == 0 and rec.get("tg_id") and rec.get("activated_at") is not None:
        used = 1  # legacy key bound before devices existed
    return f"{used}/{LicenseStore.device_limit(rec)}"


class TelegramBot:
    """Long-polling bot (no webhook needed, works on Render). Sends a button that
    opens the dashboard as a Telegram Web App. Admin ids can manage keys by chat."""

    def __init__(self, token: str, store: LicenseStore, public_url: Callable[[], str],
                 admin_ids: List[int], owner_handle: str, log: Callable[[str], None],
                 directory: Optional["TgDirectory"] = None):
        self.token = token
        self.store = store
        self.public_url = public_url
        self.admin_ids = {int(x) for x in admin_ids}
        self.owner_id = int(admin_ids[0]) if admin_ids else 0
        self.directory = directory if directory is not None else TgDirectory(None)
        self.owner_handle = owner_handle
        self.log = log
        self._session = None
        self._offset = 0
        self._rate = RateLimiter(max_fail=6, window=600)
        self._warned_no_https = False
        self._menu_url = ""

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

    def _dashboard_url(self) -> str:
        """Telegram only accepts https:// for Web App buttons."""
        url = (self.public_url() or "").strip().rstrip("/")
        if url.startswith("https://"):
            return url + "/dashboard"
        if not self._warned_no_https:
            self._warned_no_https = True
            self.log("[TG] No https public URL yet - the dashboard button stays hidden until one exists "
                     "(Cloudflare tunnel / hosting domain / PUBLIC_URL=https://your-domain).")
        return ""

    def _open_markup(self, open_btn: bool = True, key_btn: bool = True) -> Optional[dict]:
        rows = []
        dash = self._dashboard_url() if open_btn else ""
        if dash:
            rows.append([{"text": "Open Dashboard", "web_app": {"url": dash}}])
        if key_btn:
            rows.append([{"text": "Get Key - @" + self.owner_handle, "url": "https://t.me/" + self.owner_handle}])
        return {"inline_keyboard": rows} if rows else None

    async def _send(self, chat_id: int, text: str, markup: Optional[dict] = None) -> None:
        p: Dict[str, Any] = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
                             "disable_web_page_preview": True}
        if markup:
            p["reply_markup"] = markup
        d = await self._call("sendMessage", p)
        if markup and d is not None and not d.get("ok"):
            self.log(f"[TG] sendMessage with buttons rejected: {d.get('description')}")
            p.pop("reply_markup", None)
            await self._call("sendMessage", p)

    def role_of(self, uid: int) -> str:
        if uid and uid == self.owner_id:
            return "OWNER"
        return "ADMIN" if uid in self.admin_ids else "USER"

    def _who_text(self, tg_id: str) -> str:
        r = self.directory.get(tg_id)
        role = self.role_of(int(tg_id)) if tg_id.isdigit() else "USER"
        name = (str(r.get("first_name") or "") + " " + str(r.get("last_name") or "")).strip()
        lines = [f"ID: <code>{html.escape(tg_id)}</code>", f"Role: <b>{role}</b>"]
        if name:
            lines.append("Name: " + html.escape(name))
        if r.get("username"):
            lines.append("Username: @" + html.escape(r["username"]))
        keys = [x for x in self.store.listing()
                if str(x.get("tg_id") or "") == tg_id
                or any(str(d.get("tg_id") or "") == tg_id for d in (x.get("devices") or {}).values())]
        for x in keys[:3]:
            lines.append(f"Key: <code>{x['key']}</code> | "
                         + ("revoked" if x.get("revoked") else html.escape(format_expiry(x)))
                         + f" | devices {format_devices(x)}")
        if not keys and role == "USER":
            lines.append("Key: none")
        if r.get("last_seen"):
            lines.append("Last seen: " + time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(float(r["last_seen"]))))
        return "\n".join(lines)

    @staticmethod
    def _find_key_token(text: str) -> str:
        for tok in text.replace(",", " ").replace("\n", " ").split():
            k = normalize_key(tok).strip("`'\"")
            if k.startswith(KEY_PREFIX) and 8 <= len(k) <= 64:
                return k
        return ""

    async def _activate_from_chat(self, chat_id: int, uid: int, key: str) -> None:
        bucket = "tg" + str(uid)
        if not self._rate.allowed(bucket):
            await self._send(chat_id, "Too many wrong keys. Try again in a few minutes.",
                             self._open_markup(open_btn=False))
            return
        ok, err, rec, first = self.store.activate(key, str(uid))
        if not ok:
            if not err.startswith(DEVICE_LIMIT_MSG):
                self._rate.fail(bucket)
            await self._send(chat_id, "\u274c " + html.escape(err), self._open_markup(open_btn=False))
            return
        self._rate.reset(bucket)
        self.log(f"[TG] key activated in chat by tg {uid} (first={first})")
        markup = self._open_markup(key_btn=False)
        text = ("\u2705 <b>Key activated</b>" if first else "\u2705 <b>Key verified</b>") \
            + f"\nValid until: {html.escape(format_expiry(rec))}\nDevices: {format_devices(rec)}\n"
        if markup:
            text += "Tap <b>Open Dashboard</b> below."
        else:
            text += f"The dashboard link is not ready yet. Contact @{html.escape(self.owner_handle)}."
        await self._send(chat_id, text, markup)

    async def _handle(self, msg: dict) -> None:
        chat_id = msg.get("chat", {}).get("id")
        user = msg.get("from") or {}
        uid = int(user.get("id", 0) or 0)
        text = str(msg.get("text") or "").strip()
        if not chat_id or not text or not uid:
            return
        self.directory.touch(user)
        if not text.startswith("/"):
            key = self._find_key_token(text)
            if key:
                await self._activate_from_chat(chat_id, uid, key)
            return
        parts = text.split()
        cmd = parts[0].split("@")[0].lower()
        args = parts[1:]
        is_admin = uid in self.admin_ids
        if cmd in ("/start", "/open", "/dashboard"):
            key = self._find_key_token(" ".join(args)) if args else ""
            if key:
                await self._activate_from_chat(chat_id, uid, key)
                return
            bound = self.store.find_for_tg(str(uid))
            if is_admin or bound:
                await self._send(chat_id, "<b>MATRIX GLORY BOT</b>\nTap <b>Open Dashboard</b> below.",
                                 self._open_markup(key_btn=False))
            else:
                await self._send(chat_id,
                    "<b>MATRIX GLORY BOT</b>\nSend your license key here (it starts with "
                    f"<code>{KEY_PREFIX}-</code>) and the dashboard button will appear.\n"
                    f"Need a key? Contact @{html.escape(self.owner_handle)}.",
                    self._open_markup(open_btn=False))
        elif cmd == "/id":
            await self._send(chat_id, f"Your Telegram ID: <code>{uid}</code>")
        elif cmd == "/whoami":
            await self._send(chat_id, self._who_text(str(uid)))
        elif is_admin and cmd == "/user" and args:
            tid = self.directory.find(args[0])
            if not tid:
                await self._send(chat_id, "No such Telegram user seen by the bot yet.")
            else:
                await self._send(chat_id, self._who_text(tid))
        elif is_admin and cmd == "/users":
            rows = self.directory.recent(10)
            await self._send(chat_id, "\n".join(
                f"<code>{k}</code> {html.escape(self.directory.display(k))} | {self.role_of(int(k))}"
                for k, _ in rows) or "Nobody yet.")
        elif cmd == "/help":
            lines = ["/start - open the dashboard", "/id - show your Telegram ID",
                     "/whoami - your role, ID and key"]
            if is_admin:
                lines += ["/user ID|@username - look up a Telegram user", "/users - latest 10 users","/genkey [days] [credits] [count] [devices] - create keys (days 0 = lifetime)",
                          "/keys - latest 10 keys", "/revoke KEY", "/unrevoke KEY", "/resetbind KEY",
                          "/devices KEY - list devices of a key", "/setlimit KEY N - max devices for a key",
                          "/resetdevices KEY - sign out all devices of a key"]
            await self._send(chat_id, "\n".join(lines))
        elif is_admin and cmd == "/genkey":
            try:
                days = int(args[0]) if len(args) > 0 else 30
                credits = int(args[1]) if len(args) > 1 else 0
                count = int(args[2]) if len(args) > 2 else 1
                devices = int(args[3]) if len(args) > 3 else 0
            except ValueError:
                await self._send(chat_id, "Usage: /genkey [days] [credits] [count] [devices]")
                return
            keys = self.store.generate(days, credits, count, note=f"tg:{uid}", max_devices=devices)
            await self._send(chat_id, f"Created {len(keys)} key(s) - {days or 'lifetime'} days, {credits} credits, "
                             f"{devices or DEFAULT_MAX_DEVICES} devices:\n"
                             + "\n".join(f"<code>{k}</code>" for k in keys))
        elif is_admin and cmd == "/keys":
            rows = self.store.listing()[:10]
            await self._send(chat_id, "\n".join(
                f"<code>{r['key']}</code> | {'revoked' if r.get('revoked') else format_expiry(r)}"
                f" | dev {format_devices(r)}"
                + (f" | tg {r['tg_id']}" if r.get("tg_id") else "") for r in rows) or "No keys yet.")
        elif is_admin and cmd in ("/revoke", "/unrevoke", "/resetbind") and args:
            act = {"/revoke": "revoke", "/unrevoke": "unrevoke", "/resetbind": "reset_bind"}[cmd]
            ok, err = self.store.action(args[0], act)
            await self._send(chat_id, "Done." if ok else err)
        elif is_admin and cmd == "/resetdevices" and args:
            ok, err = self.store.action(args[0], "reset_devices")
            await self._send(chat_id, "All devices signed out." if ok else err)
        elif is_admin and cmd == "/setlimit" and len(args) >= 2:
            try:
                n = int(args[1])
            except ValueError:
                n = 0
            ok, err = self.store.action(args[0], "set_limit", value=n)
            await self._send(chat_id, f"Device limit set to {n}." if ok else err)
        elif is_admin and cmd == "/devices" and args:
            rec = self.store.get(args[0])
            if not rec:
                await self._send(chat_id, "Key not found")
            else:
                devs = rec.get("devices") if isinstance(rec.get("devices"), dict) else {}
                lines = [f"Devices {format_devices(rec)}"]
                for dk, d in list(devs.items())[:30]:
                    who = self.directory.display(d["tg_id"]) if d.get("tg_id") else "web"
                    last = time.strftime("%Y-%m-%d %H:%M", time.gmtime(float(d.get("last") or 0)))
                    lines.append(f"<code>{html.escape(dk[:18])}</code> {html.escape(who)} | {last} UTC"
                                 + (" | waiting first open" if d.get("pending") else ""))
                await self._send(chat_id, "\n".join(lines))

    async def refresh_menu(self) -> None:
        """Point the chat menu button at the current dashboard URL; when the URL changed
        (tunnel restart, new deploy) also tell the admins the new link."""
        dash = self._dashboard_url()
        if not dash or dash == self._menu_url:
            return
        d = await self._call("setChatMenuButton", {"menu_button": {
            "type": "web_app", "text": "Open", "web_app": {"url": dash}}})
        if not (d and d.get("ok")):
            return
        first = not self._menu_url
        self._menu_url = dash
        self.log(f"[TG] dashboard button now opens: {dash}")
        for aid in self.admin_ids:
            await self._send(aid, ("Dashboard link ready:" if first else "Dashboard link changed:")
                             + f"\n<code>{html.escape(dash)}</code>", self._open_markup(key_btn=False))

    async def run(self, session) -> None:
        self._session = session
        me = await self._call("getMe")
        if not (me and me.get("ok")):
            self.log("[TG] Bot token rejected by Telegram (getMe failed) - bot not started")
            return
        self.log(f"[TG] Bot online as @{me['result'].get('username')}")
        await self._call("deleteWebhook", {"drop_pending_updates": False})
        while True:
            try:
                await self.refresh_menu()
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
