# -*- coding: utf-8 -*-
# ==============================================================================
#  MATRIX GLORY BOT — License keys, Telegram Web App verification, Telegram bot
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
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl

import tunnel

KEY_PREFIX = "MATRIX"
_KEY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


MAX_DEVICES_CAP = 20
SUSPEND_REASON = "trial_left_channel"
_WEB_ID_RE = re.compile(r"[0-9a-f]{16,64}")


def normalize_key(raw: Any) -> str:
    return "".join(str(raw or "").split()).upper()


def make_device_id(tg_id: Optional[str], web_id: Optional[str] = None) -> str:
    """Stable identity of one device slot: 'tg:<telegram id>' (verified by initData) or
    'web:<random id>' (server-issued browser cookie). Empty string = cannot identify."""
    if tg_id and str(tg_id).isdigit():
        return "tg:" + str(tg_id)
    if web_id and _WEB_ID_RE.fullmatch(str(web_id)):
        return "web:" + str(web_id)
    return ""


def _clamp_devices(n: Any) -> int:
    try:
        n = int(n)
    except (TypeError, ValueError):
        n = 1
    return max(1, min(MAX_DEVICES_CAP, n))


def _normalize(rec: dict) -> None:
    """Upgrade a record in place. Old single-bind keys (tg_id only) become max_devices=1
    with that Telegram account as their one device, so their behaviour does not change."""
    rec["max_devices"] = _clamp_devices(rec.get("max_devices", 1))
    devs = rec.get("devices")
    if not isinstance(devs, list):
        devs = []
        if rec.get("tg_id"):
            t = rec.get("activated_at") or rec.get("created") or time.time()
            devs.append({"id": "tg:" + str(rec["tg_id"]), "first_seen": t, "last_seen": t})
    rec["devices"] = [d for d in devs if isinstance(d, dict) and d.get("id")]
    _sync_tg(rec)


def _sync_tg(rec: dict) -> None:
    """Keep the legacy 'tg_id' field = first Telegram device (admin UI and old code read it)."""
    rec["tg_id"] = next((d["id"][3:] for d in rec["devices"] if str(d["id"]).startswith("tg:")), None)


# ------------------------------------------------------------------ license store
class LicenseStore:
    """JSON-backed license keys. rec: days, credits, created, note, revoked,
    activated_at, expires_at (0 = lifetime), max_devices, devices (list of
    {id, first_seen, last_seen}), tg_id (first Telegram device, legacy mirror)."""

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
            for rec in self._data.values():
                if isinstance(rec, dict):
                    _normalize(rec)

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
                 max_devices: int = 1, trial_tg: Optional[str] = None) -> List[str]:
        max_devices = _clamp_devices(max_devices)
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
                    "max_devices": max_devices, "devices": [],
                }
                if trial_tg:
                    self._data[k]["trial_tg"] = str(trial_tg)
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

    def activate(self, key: str, tg_id: Optional[str],
                 web_id: Optional[str] = None) -> Tuple[bool, str, Optional[dict], bool]:
        """Returns (ok, error, record, first_activation). The device is the verified Telegram
        id when there is one, otherwise the browser's web id. A key accepts up to
        max_devices different devices; a device that is already linked always gets back in."""
        k = normalize_key(key)
        now = time.time()
        dev = make_device_id(tg_id, web_id)
        with self._lock:
            rec = self._data.get(k)
            if not rec:
                return False, "Invalid key", None, False
            if rec.get("revoked"):
                return False, "This key has been revoked", None, False
            if not dev:
                return False, "Device could not be identified - open it from the bot or allow cookies", None, False
            first = rec.get("activated_at") is None
            if not first and self._expired(rec, now):
                return False, "This key has expired", None, False
            devs = rec["devices"]
            known = next((d for d in devs if d["id"] == dev), None)
            if known is None and len(devs) >= rec["max_devices"]:
                return False, (f"Device limit reached ({len(devs)}/{rec['max_devices']}) - "
                               "this key is already used on its maximum number of devices"), None, False
            if first:
                rec["bonus_pending"] = True
                rec["activated_at"] = now
                rec["expires_at"] = (now + int(rec.get("days", 0)) * 86400) if int(rec.get("days", 0)) > 0 else 0
            if known is None:
                devs.append({"id": dev, "first_seen": now, "last_seen": now})
            else:
                known["last_seen"] = now
            _sync_tg(rec)
            self._save()
            return True, "", copy.deepcopy(rec), first

    def find_for_tg(self, tg_id: str) -> Optional[str]:
        """Newest usable key already linked to this Telegram id (used to open the
        dashboard without asking for the key again after the bot activated it)."""
        now = time.time()
        with self._lock:
            best, best_t = None, -1.0
            for k, rec in self._data.items():
                if not any(d["id"] == "tg:" + str(tg_id) for d in rec.get("devices", [])) or rec.get("revoked"):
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

    def session_ok(self, key: str, device_id: Optional[str]) -> bool:
        """device_id is 'tg:<id>' / 'web:<id>'; a bare numeric string is read as a Telegram id."""
        dev = str(device_id or "")
        if dev.isdigit():
            dev = "tg:" + dev
        with self._lock:
            rec = self._data.get(normalize_key(key))
            if not rec or rec.get("revoked") or rec.get("activated_at") is None:
                return False
            if self._expired(rec, time.time()):
                return False
            return bool(dev) and any(d["id"] == dev for d in rec["devices"])

    def listing(self) -> List[dict]:
        with self._lock:
            out = [{"key": k, **copy.deepcopy(v)} for k, v in self._data.items()]
        out.sort(key=lambda x: x.get("created", 0), reverse=True)
        return out

    def action(self, key: str, action: str, days: int = 0) -> Tuple[bool, str]:
        k = normalize_key(key)
        with self._lock:
            rec = self._data.get(k)
            if not rec:
                return False, "Key not found"
            if action == "revoke":
                rec["revoked"] = True
                rec.pop("revoke_reason", None)   # an admin revoke is never auto-lifted by the trial watcher
            elif action == "unrevoke":
                rec["revoked"] = False
                rec.pop("revoke_reason", None)
            elif action == "reset_bind":
                rec["devices"] = []
                _sync_tg(rec)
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

    def set_max_devices(self, key: str, n: Any) -> Tuple[bool, str]:
        try:
            n = int(n)
        except (TypeError, ValueError):
            return False, "Device limit must be a number"
        if not 1 <= n <= MAX_DEVICES_CAP:
            return False, f"Device limit must be 1-{MAX_DEVICES_CAP}"
        with self._lock:
            rec = self._data.get(normalize_key(key))
            if not rec:
                return False, "Key not found"
            rec["max_devices"] = n
            self._save()
            return True, ""

    def remove_device(self, key: str, device_id: str) -> Tuple[bool, str]:
        """Frees one slot; that device's open sessions stop working on their next request."""
        with self._lock:
            rec = self._data.get(normalize_key(key))
            if not rec:
                return False, "Key not found"
            dev = str(device_id or "")
            if dev.isdigit():
                dev = "tg:" + dev
            before = len(rec["devices"])
            rec["devices"] = [d for d in rec["devices"] if d["id"] != dev]
            if len(rec["devices"]) == before:
                return False, "Device not found on this key"
            _sync_tg(rec)
            self._save()
            return True, ""

    def set_suspended(self, key: str, suspended: bool) -> bool:
        """Trial keys only: pause (revoke with reason SUSPEND_REASON) or resume a key when its owner
        leaves or rejoins the required channels. An admin revoke is left untouched in both directions.
        Returns True when the state changed."""
        with self._lock:
            rec = self._data.get(normalize_key(key))
            if not rec:
                return False
            if suspended:
                if rec.get("revoked"):
                    return False
                rec["revoked"] = True
                rec["revoke_reason"] = SUSPEND_REASON
            else:
                if not (rec.get("revoked") and rec.get("revoke_reason") == SUSPEND_REASON):
                    return False
                rec["revoked"] = False
                rec.pop("revoke_reason", None)
            self._save()
            return True

    def purge_expired_unused_revoked(self) -> int:
        with self._lock:
            dead = [k for k, v in self._data.items() if v.get("revoked")]
            for k in dead:
                del self._data[k]
            if dead:
                self._save()
            return len(dead)


# ------------------------------------------------------------------ free trial
TRIAL_DAYS = 1   # 24 hours; LicenseStore counts whole days from first activation

_CHAN_USERNAME_RE = re.compile(r"@[A-Za-z][A-Za-z0-9_]{4,31}")
_CHAN_NUMERIC_RE = re.compile(r"-100\d{5,14}")


def parse_trial_channels(raw: str) -> Tuple[List[Tuple[Any, str, str]], List[str]]:
    """Parse TRIAL_CHANNELS: comma separated entries, each one of
         @publicchannel            (link is built from the username)
         https://t.me/publicchannel
         -1001234567890|https://t.me/+InviteHash   (private channel: numeric id plus an invite link)
    Returns ([(chat_id, join_link, label)], [rejected entries]). chat_id is an int for numeric ids."""
    chans: List[Tuple[Any, str, str]] = []
    bad: List[str] = []
    for item in str(raw or "").replace("\n", ",").split(","):
        item = item.strip()
        if not item:
            continue
        chat_part, _, link = item.partition("|")
        chat_part, link = chat_part.strip(), link.strip()
        m = re.fullmatch(r"(?:https?://)?t\.me/([A-Za-z][A-Za-z0-9_]{4,31})/?", chat_part)
        if m:
            chat_part = "@" + m.group(1)
        if _CHAN_USERNAME_RE.fullmatch(chat_part):
            chans.append((chat_part, link or "https://t.me/" + chat_part[1:], chat_part))
        elif _CHAN_NUMERIC_RE.fullmatch(chat_part) and link.startswith("https://"):
            chans.append((int(chat_part), link, "private channel"))
        else:
            bad.append(item)
    return chans, bad


class TrialStore:
    """One free trial per Telegram account, ever. {tg_id: {key, claimed_at}} survives key deletion,
    so removing a trial key does not hand out a second one."""

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.RLock()
        self._data: Dict[str, dict] = {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
            self._data = d if isinstance(d, dict) else {}
        except Exception:
            self._data = {}

    def _save(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._data, f, indent=2)
        os.replace(tmp, self.path)

    def get(self, tg_id: Any) -> Optional[dict]:
        with self._lock:
            rec = self._data.get(str(tg_id))
            return dict(rec) if rec else None

    def items(self) -> List[Tuple[str, dict]]:
        with self._lock:
            return [(k, dict(v)) for k, v in self._data.items()]

    def count(self) -> int:
        with self._lock:
            return len(self._data)

    def claim(self, tg_id: Any, licenses: "LicenseStore", credits: int = 0,
              max_claims: int = 200) -> Tuple[str, dict]:
        """Atomic. Returns ("new", rec) after creating and activating a 24h single-device key for this
        Telegram id, ("exists", rec) when the account already used its trial, or ("full", {}) when
        max_claims accounts have already taken one (an existing claimant is never turned away)."""
        uid = str(tg_id)
        with self._lock:
            old = self._data.get(uid)
            if old:
                return "exists", dict(old)
            if len(self._data) >= max_claims:
                return "full", {}
            key = licenses.generate(TRIAL_DAYS, credits, 1, note="trial tg:" + uid,
                                    max_devices=1, trial_tg=uid)[0]
            ok, err, _rec, _first = licenses.activate(key, uid)
            if not ok:   # a brand new key cannot be refused; if it ever is, do not burn the claim
                licenses.action(key, "delete")
                raise RuntimeError("trial key activation failed: " + err)
            rec = {"key": key, "claimed_at": time.time()}
            self._data[uid] = rec
            self._save()
            return "new", dict(rec)

    def reset(self, tg_id: Any) -> Optional[str]:
        """Forget a claim so the account can take a new trial; returns the old key (or None)."""
        with self._lock:
            rec = self._data.pop(str(tg_id), None)
            if rec:
                self._save()
            return rec.get("key") if rec else None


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


class TelegramBot:
    """Long-polling bot (no webhook needed, works on Render). Sends a button that
    opens the dashboard as a Telegram Web App. Admin ids can manage keys by chat."""

    def __init__(self, token: str, store: LicenseStore, public_url: Callable[[], str],
                 admin_ids: List[int], owner_handle: str, log: Callable[[str], None],
                 directory: Optional["TgDirectory"] = None,
                 trials: Optional["TrialStore"] = None,
                 trial_channels: Optional[List[Tuple[Any, str, str]]] = None,
                 trial_credits: int = 0, trial_max: int = 200, trial_check_seconds: int = 120):
        self.token = token
        self.trials = trials
        self.trial_channels = list(trial_channels or [])
        self.trial_credits = max(0, int(trial_credits))
        self.trial_max = max(1, int(trial_max))
        self.trial_interval = max(30, int(trial_check_seconds))
        self._trial_on = bool(self.trials is not None and self.trial_channels)
        self._trial_last: Dict[int, float] = {}
        self._trial_err_seen: set = set()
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
        self._last_poll_err: Optional[str] = None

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
            hint = tunnel.platform_hint()
            self.log("[TG] No https public URL yet - the dashboard button stays hidden until one exists "
                     "(Cloudflare tunnel / hosting domain / PUBLIC_URL=https://your-domain)."
                     + (" " + hint if hint else ""))
        return ""

    def _open_markup(self, open_btn: bool = True, key_btn: bool = True,
                     trial_btn: bool = False) -> Optional[dict]:
        rows = []
        if trial_btn and self._trial_on:
            rows.append([{"text": "\U0001F381 Free 24h Trial", "callback_data": "trial"}])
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
                if any(d["id"] == "tg:" + tg_id for d in x.get("devices", []))]
        for x in keys[:3]:
            lines.append(f"Key: <code>{x['key']}</code> | "
                         + ("revoked" if x.get("revoked") else html.escape(format_expiry(x)))
                         + f" | devices {len(x.get('devices', []))}/{x.get('max_devices', 1)}")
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
            self._rate.fail(bucket)
            await self._send(chat_id, "\u274c " + html.escape(err), self._open_markup(open_btn=False))
            return
        self._rate.reset(bucket)
        self.log(f"[TG] key activated in chat by tg {uid} (first={first})")
        markup = self._open_markup(key_btn=False)
        text = ("\u2705 <b>Key activated</b>" if first else "\u2705 <b>Key verified</b>") \
            + f"\nValid until: {html.escape(format_expiry(rec))}\n"
        if markup:
            text += "Tap <b>Open Dashboard</b> below."
        else:
            text += f"The dashboard link is not ready yet. Contact @{html.escape(self.owner_handle)}."
        await self._send(chat_id, text, markup)

    # ---------------------------------------------------------------- free trial
    @staticmethod
    def _is_member_result(result: dict) -> bool:
        st = str((result or {}).get("status") or "")
        return st in ("creator", "administrator", "member") or (st == "restricted" and bool(result.get("is_member")))

    async def _check_member(self, uid: int) -> Tuple[str, List[str]]:
        """Live getChatMember on every required channel. Returns ('ok'|'missing'|'error', labels of
        channels the user is missing). 'error' = could not verify (bot not admin there, wrong id, API down):
        never treated as joined."""
        missing: List[str] = []
        errored = False
        for chat, _link, label in self.trial_channels:
            d = await self._call("getChatMember", {"chat_id": chat, "user_id": uid})
            if d is None:
                errored = True
                continue
            if d.get("ok"):
                if not self._is_member_result(d.get("result") or {}):
                    missing.append(label)
                continue
            desc = str(d.get("description") or "")
            low = desc.lower()
            if "user not found" in low or "participant_id_invalid" in low:
                missing.append(label)
                continue
            errored = True
            if (label, desc) not in self._trial_err_seen:
                self._trial_err_seen.add((label, desc))
                self.log(f"[TRIAL] cannot verify {label}: {desc} - the bot must be an ADMIN of that channel")
                for aid in self.admin_ids:
                    await self._send(aid, f"⚠️ Trial check cannot read <b>{html.escape(label)}</b>: "
                                          f"{html.escape(desc)}\nAdd the bot as an admin of that channel.")
        if missing:
            return "missing", missing
        return ("error" if errored else "ok"), []

    def _trial_join_markup(self) -> dict:
        rows = [[{"text": "➡️ Join " + label, "url": link}] for _c, link, label in self.trial_channels]
        rows.append([{"text": "✅ Verify", "callback_data": "trial_verify"}])
        return {"inline_keyboard": rows}

    async def _answer(self, cq_id: Optional[str], text: str = "", alert: bool = False) -> None:
        if cq_id:
            await self._call("answerCallbackQuery", {"callback_query_id": cq_id, "text": text[:190],
                                                     "show_alert": alert})

    async def _trial_request(self, chat_id: int, uid: int, cq_id: Optional[str] = None,
                             verify: bool = False) -> None:
        """/trial or the trial buttons. Verifies channel membership live, then hands out the key."""
        if not self._trial_on:
            await self._answer(cq_id, "Trial is not available right now.", True)
            await self._send(chat_id, f"The free trial is not available right now. Contact @{html.escape(self.owner_handle)}.")
            return
        now = time.time()
        if now - self._trial_last.get(uid, 0.0) < 3.0:
            await self._answer(cq_id, "Please wait a few seconds.")
            return
        if len(self._trial_last) > 2000:
            self._trial_last = {k: v for k, v in self._trial_last.items() if now - v < 60}
        self._trial_last[uid] = now

        old = self.trials.get(str(uid))
        if old:
            await self._answer(cq_id)
            await self._trial_status(chat_id, uid, old)
            return

        state, missing = await self._check_member(uid)
        if state == "missing":
            names = ", ".join(missing)
            await self._answer(cq_id, "❌ Not joined yet: " + names + "\nJoin, then tap Verify.", True)
            if not verify:
                await self._send(chat_id, "<b>\U0001F381 Free 24h trial</b>\nJoin the channel(s) below, "
                                          "then tap <b>Verify</b>. Each account gets one trial.",
                                 self._trial_join_markup())
            return
        if state == "error":
            await self._answer(cq_id, "Verification is temporarily unavailable. Try again in a minute.", True)
            return

        status, rec = self.trials.claim(str(uid), self.store, self.trial_credits, self.trial_max)
        if status == "full":
            await self._answer(cq_id, "Trial slots are full.", True)
            await self._send(chat_id, "All free trial slots are taken. "
                                      f"Contact @{html.escape(self.owner_handle)} for a key.",
                             self._open_markup(open_btn=False))
            return
        if status == "exists":   # lost a double-tap race: the other tap already issued the key
            await self._answer(cq_id)
            await self._trial_status(chat_id, uid, rec)
            return
        await self._answer(cq_id, "✅ Verified!")
        krec = self.store.get(rec["key"]) or {}
        self.log(f"[TRIAL] key issued to tg {uid} ({self.trials.count()}/{self.trial_max})")
        markup = self._open_markup(key_btn=False)
        text = ("✅ <b>Channel membership verified</b>\n\U0001F381 Your 24h trial key (1 device):\n"
                f"<code>{rec['key']}</code>\nValid until: {html.escape(format_expiry(krec))}\n"
                "Stay in the channel(s): leaving pauses the key until you rejoin.\n")
        text += "Tap <b>Open Dashboard</b> below." if markup else \
            f"The dashboard link is not ready yet. Contact @{html.escape(self.owner_handle)}."
        await self._send(chat_id, text, markup)

    async def _trial_status(self, chat_id: int, uid: int, rec: dict) -> None:
        """Account already took its trial: show where that key stands (re-checks the channels first so
        a user who just rejoined is restored immediately)."""
        krec = self.store.get(rec["key"])
        if not krec or self.store._expired(krec, time.time()):
            await self._send(chat_id, "You already used your free trial and it has ended.\n"
                                      f"Need a key? Contact @{html.escape(self.owner_handle)}.",
                             self._open_markup(open_btn=False))
            return
        await self._reverify_trial(uid, notify=False)
        krec = self.store.get(rec["key"]) or krec
        if krec.get("revoked") and krec.get("revoke_reason") == SUSPEND_REASON:
            await self._send(chat_id, "⏸ Your trial key is paused because you are not in the required "
                                      "channel(s). Join them and tap Verify.", self._trial_join_markup())
            return
        if krec.get("revoked"):
            await self._send(chat_id, "This trial key was revoked. "
                                      f"Contact @{html.escape(self.owner_handle)}.")
            return
        await self._send(chat_id, f"You already have a trial key:\n<code>{rec['key']}</code>\n"
                                  f"Valid until: {html.escape(format_expiry(krec))}",
                         self._open_markup(key_btn=False))

    async def _reverify_trial(self, uid: int, notify: bool = True) -> Optional[str]:
        """Live-check one trial owner and pause/resume the key accordingly. Verification errors change nothing."""
        rec = self.trials.get(str(uid)) if self._trial_on else None
        if not rec:
            return None
        krec = self.store.get(rec["key"])
        if not krec or self.store._expired(krec, time.time()):
            return None
        if krec.get("revoked") and krec.get("revoke_reason") != SUSPEND_REASON:
            return None
        state, missing = await self._check_member(uid)
        if state == "missing":
            if self.store.set_suspended(rec["key"], True):
                self.log(f"[TRIAL] key paused: tg {uid} left {', '.join(missing)}")
                if notify:
                    await self._send(uid, "⏸ Your trial key is paused: you left "
                                          + html.escape(", ".join(missing)) + ".\nRejoin to restore it.",
                                     self._trial_join_markup())
        elif state == "ok":
            if self.store.set_suspended(rec["key"], False):
                self.log(f"[TRIAL] key restored: tg {uid} is back in the channel(s)")
                if notify:
                    await self._send(uid, "▶️ Welcome back - your trial key is active again.")
        return state

    def _is_trial_chat(self, chat: dict) -> bool:
        cid = chat.get("id")
        uname = ("@" + str(chat.get("username"))).lower() if chat.get("username") else ""
        for c, _link, _label in self.trial_channels:
            if (isinstance(c, int) and c == cid) or (isinstance(c, str) and c.lower() == uname):
                return True
        return False

    async def _handle_chat_member(self, ev: dict) -> None:
        """Realtime path: Telegram pushes join/leave events for channels where the bot is an admin."""
        if not self._trial_on or not self._is_trial_chat(ev.get("chat") or {}):
            return
        uid = int(((ev.get("new_chat_member") or {}).get("user") or {}).get("id", 0) or 0)
        if uid and self.trials.get(str(uid)):
            await self._reverify_trial(uid)

    async def _handle_callback(self, cq: dict) -> None:
        user = cq.get("from") or {}
        uid = int(user.get("id", 0) or 0)
        cq_id = cq.get("id")
        if not uid:
            return
        self.directory.touch(user)
        chat_id = int(((cq.get("message") or {}).get("chat") or {}).get("id", 0) or uid)
        data = str(cq.get("data") or "")
        if data in ("trial", "trial_verify"):
            await self._trial_request(chat_id, uid, cq_id, verify=(data == "trial_verify"))
        else:
            await self._answer(cq_id)

    async def _trial_watch(self) -> None:
        """Safety net for missed chat_member events (bot not admin, restart): sweep every trial owner."""
        while True:
            await asyncio.sleep(self.trial_interval)
            try:
                for uid, _rec in self.trials.items():
                    if uid.isdigit():
                        await self._reverify_trial(int(uid))
                        await asyncio.sleep(0.1)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.log(f"[TRIAL] sweep error: {type(e).__name__}")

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
                    f"Need a key? Contact @{html.escape(self.owner_handle)}."
                    + ("\nOr tap <b>Free 24h Trial</b>." if self._trial_on else ""),
                    self._open_markup(open_btn=False, trial_btn=True))
        elif cmd == "/trial":
            await self._trial_request(chat_id, uid)
        elif is_admin and cmd == "/resettrial" and args:
            old = self.trials.reset(args[0]) if self.trials is not None and args[0].isdigit() else None
            if old:
                self.store.action(old, "revoke")
            await self._send(chat_id, f"Trial reset, old key revoked: <code>{old}</code>" if old
                             else "No trial claim for that Telegram ID.")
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
            if self._trial_on:
                lines.append("/trial - free 24h trial key (join the channel first)")
            if is_admin:
                lines += ["/resettrial ID - let a Telegram account take a new trial (revokes its old trial key)","/user ID|@username - look up a Telegram user", "/users - latest 10 users",
                          "/genkey [days] [credits] [count] [devices] - create keys (days 0 = lifetime, devices 1-%d)" % MAX_DEVICES_CAP,
                          "/keys - latest 10 keys", "/revoke KEY", "/unrevoke KEY", "/resetbind KEY - unlink every device",
                          "/devices KEY - list the devices of a key", "/setdevices KEY N - change the device limit",
                          "/rmdevice KEY DEVICE_ID - free one device (e.g. tg:123456)"]
            await self._send(chat_id, "\n".join(lines))
        elif is_admin and cmd == "/genkey":
            try:
                days = int(args[0]) if len(args) > 0 else 30
                credits = int(args[1]) if len(args) > 1 else 0
                count = int(args[2]) if len(args) > 2 else 1
                devices = int(args[3]) if len(args) > 3 else 1
            except ValueError:
                await self._send(chat_id, "Usage: /genkey [days] [credits] [count] [devices]")
                return
            if not 1 <= devices <= MAX_DEVICES_CAP:
                await self._send(chat_id, f"Devices must be 1-{MAX_DEVICES_CAP}.")
                return
            keys = self.store.generate(days, credits, count, note=f"tg:{uid}", max_devices=devices)
            await self._send(chat_id, f"Created {len(keys)} key(s) - {days or 'lifetime'} days, {credits} credits, "
                             f"{devices} device(s):\n"
                             + "\n".join(f"<code>{k}</code>" for k in keys))
        elif is_admin and cmd == "/keys":
            rows = self.store.listing()[:10]
            await self._send(chat_id, "\n".join(
                f"<code>{r['key']}</code> | {'revoked' if r.get('revoked') else format_expiry(r)}"
                + f" | devices {len(r.get('devices', []))}/{r.get('max_devices', 1)}" for r in rows) or "No keys yet.")
        elif is_admin and cmd == "/devices" and args:
            rec = self.store.get(args[0])
            if not rec:
                await self._send(chat_id, "Key not found")
            else:
                lines = [f"Devices {len(rec['devices'])}/{rec['max_devices']}:"]
                for d in rec["devices"]:
                    when = time.strftime("%Y-%m-%d %H:%M", time.gmtime(float(d.get("last_seen") or 0)))
                    lines.append(f"<code>{html.escape(d['id'])}</code> | last used {when} UTC")
                await self._send(chat_id, "\n".join(lines))
        elif is_admin and cmd == "/setdevices" and len(args) >= 2:
            ok, err = self.store.set_max_devices(args[0], args[1])
            await self._send(chat_id, "Done." if ok else err)
        elif is_admin and cmd == "/rmdevice" and len(args) >= 2:
            ok, err = self.store.remove_device(args[0], args[1])
            await self._send(chat_id, "Done." if ok else err)
        elif is_admin and cmd in ("/revoke", "/unrevoke", "/resetbind") and args:
            act = {"/revoke": "revoke", "/unrevoke": "unrevoke", "/resetbind": "reset_bind"}[cmd]
            ok, err = self.store.action(args[0], act)
            await self._send(chat_id, "Done." if ok else err)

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
        if self._trial_on:
            self.log(f"[TRIAL] enabled: {len(self.trial_channels)} channel(s), cap {self.trial_max}, "
                     f"{self.trials.count()} claimed")
            watch = asyncio.create_task(self._trial_watch())
        else:
            watch = None
        try:
            await self._poll_loop()
        finally:
            if watch:
                watch.cancel()

    async def _poll_loop(self) -> None:
        allowed = ["message", "callback_query", "chat_member"] if self._trial_on else ["message"]
        while True:
            try:
                await self.refresh_menu()
                d = await self._call("getUpdates", {"offset": self._offset, "timeout": 25,
                                                    "allowed_updates": allowed}, timeout=40)
                if not d or not d.get("ok"):
                    desc = str((d or {}).get("description") or "no response from api.telegram.org")
                    if desc != self._last_poll_err:
                        self._last_poll_err = desc
                        hint = (" - the same bot token is polling somewhere else (Render, another Termux session, "
                                "an old process). Stop the other copy.") if (d or {}).get("error_code") == 409 else ""
                        self.log(f"[TG] getUpdates failed: {desc}{hint}")
                    await asyncio.sleep(5)
                    continue
                self._last_poll_err = None
                for u in d.get("result", []):
                    self._offset = int(u["update_id"]) + 1
                    try:
                        if "message" in u:
                            await self._handle(u["message"])
                        elif "callback_query" in u:
                            await self._handle_callback(u["callback_query"])
                        elif "chat_member" in u:
                            await self._handle_chat_member(u["chat_member"])
                    except Exception as e:
                        self.log(f"[TG] handler error: {type(e).__name__}")
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(5)
