# -*- coding: utf-8 -*-
# ==============================================================================
#  MATRIX GLORY BOT — Telegram admin commands that mirror the /admin-panel.
#  Every command calls the same aiohttp handler the panel uses (through
#  app._admin_call), so permissions, validation and side effects are identical.
#  `ns` is the live globals() dict of app.py (app.py runs as __main__, so it
#  cannot be imported from here without loading it twice).
# ==============================================================================
import html
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional

ENGINE_KEYS = ("max_concurrent_matches", "match_idle_timeout", "match_search_timeout", "token_cache_ttl")

ADMIN_HELP = (
    "<b>Overview</b>\n"
    "/stats - panel overview numbers\n"
    "/signup [N] - show / set signup credits (owner only)\n"
    "<b>Squads and logs</b>\n"
    "/squads - live squads | /squad GROUP_ID pause|resume|restart | /delsquad GROUP_ID\n"
    "/logs [N] - last log lines (default 20) | /clearlogs\n"
    "<b>Quick tools</b>\n"
    "/pauseall | /resumeall | /restartall | /syncguilds\n"
    "<b>Engine</b>\n"
    "/engine - show settings | /setengine NAME VALUE (" + ", ".join(ENGINE_KEYS) + ")\n"
    "<b>Coupons</b>\n"
    "/coupon CREDITS [COUNT] | /coupons | /delcoupon CODE | /delusedcoupons\n"
    "<b>Users</b>\n"
    "/users [N] | /addcredits USER AMOUNT (negative allowed) | /setcredits USER N\n"
    "/createuser USER PASSWORD [CREDITS] | /resetpw USER PASSWORD | /deluser USER\n"
    "<b>Notices and history</b>\n"
    "/notice Title | Message | /notices | /delnotice ID | /history [N]\n"
    "<b>Keys</b>\n"
    "/defaultdevices [N] - show / set the device limit given to new keys"
)


def _e(x: Any) -> str:
    return html.escape(str(x if x is not None else ""))


def _ts(t: Any) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.gmtime(float(t))) if t else "-"
    except Exception:
        return "-"


def _fail(d: dict) -> str:
    return "Failed: " + _e((d or {}).get("error") or "unknown error")


def _nint(s: str) -> Optional[int]:
    try:
        return int(str(s).strip())
    except (TypeError, ValueError):
        return None


def make_admin_exec(ns: Dict[str, Any]) -> Callable[[str, List[str], str, int, bool], Awaitable[Optional[str]]]:
    call = lambda *a, **k: ns["_admin_call"](*a, **k)  # noqa: E731

    async def admin_exec(cmd: str, args: List[str], rest: str, uid: int, is_owner: bool) -> Optional[str]:
        # ---------------------------------------------------------------- overview
        if cmd == "/stats":
            d = await call(ns["api_admin_stats"], method="GET", owner=is_owner)
            if not d.get("ok"):
                return _fail(d)
            lic = ns["LICENSES"].listing()
            st = {"active": 0, "unused": 0, "expired": 0, "revoked": 0}
            for r in lic:
                st[ns["matrix_auth"].license_status(r)] += 1
            return (
                "<b>Overview</b>\n"
                f"role: {_e(d.get('role'))}\n"
                f"users: {d.get('total_users')} | credits in wallets: {d.get('total_credits')} | credits spent: {d.get('total_spent')}\n"
                f"bots online: {d.get('online_bots')}/{d.get('total_bots')} | active matches: {d.get('active_matches')} | total matches: {d.get('total_matches')}\n"
                f"glory: {d.get('total_glory')}\n"
                f"coupons: {d.get('total_coupons')} ({d.get('total_coupon_credits')} credits)\n"
                f"keys: {len(lic)} (active {st['active']}, unused {st['unused']}, expired {st['expired']}, revoked {st['revoked']})"
                + (f"\nsignup credits: {d.get('signup_credits')}" if "signup_credits" in d else ""))

        if cmd == "/signup":
            if not is_owner:
                return "Owner only."
            if not args:
                d = await call(ns["api_owner_signup_credits"], method="GET", owner=True)
                return f"Signup credits: {d.get('signup_credits')}" if d.get("ok") else _fail(d)
            n = _nint(args[0])
            if n is None or n < 0:
                return "Usage: /signup N (N >= 0)"
            d = await call(ns["api_owner_signup_credits"], {"signup_credits": n}, owner=True)
            return f"Signup credits set to {d.get('signup_credits')}" if d.get("ok") else _fail(d)

        # ---------------------------------------------------------------- squads / logs
        if cmd == "/squads":
            d = await call(ns["api_admin_squads"], method="GET", owner=is_owner)
            if not d.get("ok"):
                return _fail(d)
            teams = d.get("teams") or []
            if not teams:
                return "No squads."
            lines = []
            for t in teams[:25]:
                bots = t.get("bots_live") or []
                lines.append(
                    f"<code>{_e(t.get('group_id'))}</code> {_e(t.get('clan_name'))} ({_e(t.get('region'))}) | "
                    f"bots {t.get('alive_bots', 0)}/{len(bots)} | matches {t.get('active_matches', 0)} live, "
                    f"{t.get('matches_played', 0)} played | glory +{t.get('group_glory_gained', 0)}")
            more = f"\n... and {len(teams) - 25} more" if len(teams) > 25 else ""
            return f"{len(teams)} squad(s) | max concurrent matches {d.get('max_concurrent_matches')}\n" + "\n".join(lines) + more

        if cmd == "/squad":
            if len(args) < 2 or args[1].lower() not in ("pause", "resume", "restart"):
                return "Usage: /squad GROUP_ID pause|resume|restart"
            d = await call(ns["api_team_action"], {"group_id": args[0], "action": args[1].lower()}, owner=is_owner)
            return f"Done - {d.get('affected', 0)} bot(s) affected." if d.get("ok") else _fail(d)

        if cmd == "/delsquad":
            if not args:
                return "Usage: /delsquad GROUP_ID"
            d = await call(ns["api_team_delete"], {"group_id": args[0]}, owner=is_owner)
            if not d.get("ok"):
                return _fail(d)
            return f"Deleted {d.get('deleted', 0)} squad file(s)." if d.get("deleted") else "Squad not found."

        if cmd == "/logs":
            n = _nint(args[0]) if args else 20
            n = max(1, min(60, n if n is not None else 20))
            d = await call(ns["api_admin_logs"], method="GET", owner=is_owner)
            if not d.get("ok"):
                return _fail(d)
            logs = (d.get("logs") or [])[-n:]
            return "\n".join(f"{_e(l.get('time'))} [{_e(l.get('level'))}] {_e(l.get('message'))}" for l in logs) or "No logs."

        # ---------------------------------------------------------------- quick tools
        bulk = {"/pauseall": "pause_all", "/resumeall": "resume_all", "/restartall": "restart_all",
                "/syncguilds": "sync_guilds", "/clearlogs": "clear_logs"}
        if cmd in bulk:
            d = await call(ns["api_admin_bulk_action"], {"action": bulk[cmd]}, owner=is_owner)
            if not d.get("ok"):
                return _fail(d)
            extra = {k: v for k, v in d.items() if k not in ("ok",)}
            return "Done." + (" " + _e(extra) if extra else "")

        # ---------------------------------------------------------------- engine
        if cmd == "/engine":
            d = await call(ns["api_admin_settings"], method="GET", owner=is_owner)
            if not d.get("ok"):
                return _fail(d)
            return "<b>Engine</b>\n" + "\n".join(f"{k} = {d.get(k)}" for k in ENGINE_KEYS)

        if cmd == "/setengine":
            if len(args) < 2 or args[0] not in ENGINE_KEYS:
                return "Usage: /setengine NAME VALUE\nNAME: " + ", ".join(ENGINE_KEYS)
            try:
                val: Any = float(args[1]) if args[0] in ("match_idle_timeout", "match_search_timeout") else int(args[1])
            except ValueError:
                return "VALUE must be a number"
            d = await call(ns["api_admin_settings"], {args[0]: val}, owner=is_owner)
            if not d.get("ok"):
                return _fail(d)
            return "Updated.\n" + "\n".join(f"{k} = {d.get(k)}" for k in ENGINE_KEYS)

        # ---------------------------------------------------------------- coupons
        if cmd == "/coupon":
            cr = _nint(args[0]) if args else None
            cnt = _nint(args[1]) if len(args) > 1 else 1
            if cr is None or cr < 1 or cnt is None or cnt < 1:
                return "Usage: /coupon CREDITS [COUNT]"
            d = await call(ns["api_admin_create_coupon"], {"credits": cr, "count": cnt}, owner=is_owner)
            if not d.get("ok"):
                return _fail(d)
            return f"Created {d.get('count')} coupon(s) worth {d.get('credits')} credits:\n" + \
                "\n".join(f"<code>{_e(c)}</code>" for c in d.get("codes", []))

        if cmd == "/coupons":
            d = await call(ns["api_admin_coupons"], method="GET", owner=is_owner)
            if not d.get("ok"):
                return _fail(d)
            cs = d.get("coupons") or []
            if not cs:
                return "No coupons."
            lines = [f"<code>{_e(c['code'])}</code> | {c.get('credits')} cr | "
                     + (f"used by {_e(c.get('used_by'))}" if c.get("used_by") else "unused") for c in cs[:20]]
            return f"{len(cs)} coupon(s), showing {len(lines)}:\n" + "\n".join(lines)

        if cmd == "/delcoupon":
            if not args:
                return "Usage: /delcoupon CODE"
            d = await call(ns["api_admin_coupon_delete"], {"code": args[0]}, owner=is_owner)
            return "Deleted." if d.get("ok") else _fail(d)

        if cmd == "/delusedcoupons":
            d = await call(ns["api_admin_coupon_delete"], {"mode": "used"}, owner=is_owner)
            return f"Deleted {d.get('removed', 0)} used coupon(s)." if d.get("ok") else _fail(d)

        # ---------------------------------------------------------------- users
        if cmd == "/users":
            n = _nint(args[0]) if args else 15
            n = max(1, min(50, n if n is not None else 15))
            d = await call(ns["api_admin_users"], method="GET", owner=is_owner)
            if not d.get("ok"):
                return _fail(d)
            us = d.get("users") or []
            if not us:
                return "No users."
            lines = [f"<code>{_e(u['username'])}</code> | {u.get('credits', 0)} cr | {len(u.get('guilds') or [])} guild(s) | {_ts(u.get('created'))}"
                     for u in us[:n]]
            return f"{len(us)} user(s), showing {len(lines)}:\n" + "\n".join(lines)

        if cmd == "/addcredits":
            amt = _nint(args[1]) if len(args) > 1 else None
            if len(args) < 2 or amt is None:
                return "Usage: /addcredits USER AMOUNT"
            d = await call(ns["api_admin_add_credits"], {"username": args[0], "amount": amt}, owner=is_owner)
            return f"New balance: {d.get('new_balance')}" if d.get("ok") else _fail(d)

        if cmd == "/setcredits":
            val = _nint(args[1]) if len(args) > 1 else None
            if len(args) < 2 or val is None or val < 0:
                return "Usage: /setcredits USER N"
            d = await call(ns["api_admin_user_action"], {"username": args[0], "action": "set_credits", "credits": val}, owner=is_owner)
            return f"New balance: {d.get('new_balance')}" if d.get("ok") else _fail(d)

        if cmd == "/createuser":
            if len(args) < 2:
                return "Usage: /createuser USER PASSWORD [CREDITS]"
            cr = _nint(args[2]) if len(args) > 2 else 0
            if cr is None or cr < 0:
                return "CREDITS must be a number >= 0"
            d = await call(ns["api_admin_user_action"], {"username": args[0], "action": "create_user", "password": args[1], "credits": cr}, owner=is_owner)
            return f"Created user <code>{_e(d.get('username'))}</code> with {d.get('credits')} credits." if d.get("ok") else _fail(d)

        if cmd == "/resetpw":
            if len(args) < 2:
                return "Usage: /resetpw USER PASSWORD"
            d = await call(ns["api_admin_user_action"], {"username": args[0], "action": "reset_password", "password": args[1]}, owner=is_owner)
            return "Password reset." if d.get("ok") else _fail(d)

        if cmd == "/deluser":
            if not args:
                return "Usage: /deluser USER"
            d = await call(ns["api_admin_user_action"], {"username": args[0], "action": "delete_user"}, owner=is_owner)
            return "Deleted." if d.get("ok") else _fail(d)

        # ---------------------------------------------------------------- notices / history
        if cmd == "/notice":
            title, sep, msg = rest.partition("|")
            if not sep or not title.strip() or not msg.strip():
                return "Usage: /notice Title | Message"
            d = await call(ns["api_admin_notice_create"], {"title": title.strip(), "message": msg.strip()}, owner=is_owner)
            return "Notice published." if d.get("ok") else _fail(d)

        if cmd == "/notices":
            d = await call(ns["api_admin_notices"], method="GET", owner=is_owner)
            if not d.get("ok"):
                return _fail(d)
            ns_ = d.get("notices") or []
            if not ns_:
                return "No notices."
            return "\n".join(f"<code>{_e(n.get('id'))}</code> | {_e(n.get('title'))} | {_ts(n.get('created'))}" for n in ns_)

        if cmd == "/delnotice":
            if not args:
                return "Usage: /delnotice ID"
            d = await call(ns["api_admin_notice_dismiss"], {"id": args[0]}, owner=is_owner)
            return "Removed." if d.get("ok") else _fail(d)

        if cmd == "/history":
            n = _nint(args[0]) if args else 15
            n = max(1, min(50, n if n is not None else 15))
            d = await call(ns["api_admin_history"], method="GET", owner=is_owner)
            if not d.get("ok"):
                return _fail(d)
            rows = (d.get("history") or [])[:n]
            if not rows:
                return "No history."
            return "\n".join(f"{_ts(r.get('at'))} | {_e(r.get('username'))} | guild {_e(r.get('guild_id'))} ({_e(r.get('region'))}) x{_e(r.get('count'))}" for r in rows)

        # ---------------------------------------------------------------- key defaults
        if cmd == "/defaultdevices":
            store = ns["LICENSES"]
            if not args:
                return f"New keys get {store.default_devices} device(s) by default."
            n = _nint(args[0])
            if n is None or n < 1 or n > ns["matrix_auth"].MAX_DEVICES_CAP:
                return f"Usage: /defaultdevices N (1-{ns['matrix_auth'].MAX_DEVICES_CAP})"
            settings = ns["load_settings"]()
            settings["default_max_devices"] = n
            ns["save_settings"](settings)
            store.default_devices = n
            return f"New keys will get {n} device(s) by default (existing keys keep their own limit)."

        return None

    return admin_exec
