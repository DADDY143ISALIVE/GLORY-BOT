# -*- coding: utf-8 -*-
"""Public https URL for the Telegram Web App button.

Order of choice (see resolve_public_url):
  1. PUBLIC_URL env var (explicit, always wins)
  2. the hosting platform's own domain (Render, Railway, Koyeb, Fly, Heroku, Azure, Replit)
  3. a Cloudflare quick tunnel (cloudflared) - started automatically on Termux,
     or anywhere when TUNNEL=1. TUNNEL=0 turns it off.
Standard library only.
"""
import asyncio
import os
import re
import shutil
from typing import Callable, Optional

_URL_RE = re.compile(r"https://([a-z0-9][a-z0-9-]*)\.trycloudflare\.com")


def is_termux() -> bool:
    return bool(os.environ.get("TERMUX_VERSION")) or "com.termux" in os.environ.get("PREFIX", "")


def _https(host_or_url: str) -> str:
    u = (host_or_url or "").strip().rstrip("/")
    if not u:
        return ""
    return u if "://" in u else "https://" + u


def hosting_url() -> str:
    """Domain given by the deployer through its environment, '' when not on a known host.
    Variable names come from each platform's docs and were not run against live deployments."""
    e = os.environ.get
    for name in ("PUBLIC_URL", "RENDER_EXTERNAL_URL", "RAILWAY_PUBLIC_DOMAIN", "RAILWAY_STATIC_URL",
                 "KOYEB_PUBLIC_DOMAIN", "WEBSITE_HOSTNAME", "REPLIT_DEV_DOMAIN"):
        if e(name, "").strip():
            return _https(e(name))
    if e("FLY_APP_NAME", "").strip():
        return _https(e("FLY_APP_NAME").strip() + ".fly.dev")
    if e("HEROKU_APP_NAME", "").strip():
        return _https(e("HEROKU_APP_NAME").strip() + ".herokuapp.com")
    return ""


def on_railway() -> bool:
    """Railway injects these into every deployment (names from Railway's docs, not run against a live deployment)."""
    e = os.environ.get
    return any(e(n, "").strip() for n in ("RAILWAY_ENVIRONMENT_NAME", "RAILWAY_ENVIRONMENT", "RAILWAY_PROJECT_ID",
                                          "RAILWAY_SERVICE_ID", "RAILWAY_PUBLIC_DOMAIN"))


def on_hosting() -> bool:
    """True on a hosting platform (fresh container on every deploy), False on a phone or own machine."""
    return on_railway() or bool(os.environ.get("RENDER") or os.environ.get("DYNO")
                                or os.environ.get("FLY_APP_NAME") or os.environ.get("KOYEB_PUBLIC_DOMAIN"))


def wants_tunnel() -> bool:
    flag = os.environ.get("TUNNEL", "").strip().lower()
    if flag in ("0", "false", "off", "no"):
        return False
    if hosting_url():
        return False
    return flag in ("1", "true", "on", "yes") or is_termux()


def _die_with_parent() -> None:
    """Linux/Android: cloudflared gets SIGTERM if this process dies (even by kill -9), so no orphan tunnel."""
    try:
        import ctypes
        ctypes.CDLL(None).prctl(1, 15)   # PR_SET_PDEATHSIG, SIGTERM
    except Exception:
        pass


class QuickTunnel:
    """Keeps a `cloudflared tunnel --url` process alive and exposes the current trycloudflare URL.
    The URL changes on every cloudflared start; on_url is called each time it does."""

    def __init__(self, port: int, log: Callable[[str], None],
                 on_url: Optional[Callable[[str], None]] = None):
        self.port, self.log, self.on_url = port, log, on_url
        self.url = ""
        self._proc: Optional[asyncio.subprocess.Process] = None

    async def _ensure_binary(self) -> str:
        path = os.environ.get("CLOUDFLARED_PATH", "").strip() or shutil.which("cloudflared") or ""
        if path:
            return path
        if is_termux() and shutil.which("pkg"):
            self.log("[TUNNEL] cloudflared not found - installing with: pkg install -y cloudflared")
            try:
                p = await asyncio.create_subprocess_exec(
                    "pkg", "install", "-y", "cloudflared",
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
                await asyncio.wait_for(p.wait(), timeout=420)
            except Exception as ex:
                self.log(f"[TUNNEL] pkg install failed: {type(ex).__name__}")
            path = shutil.which("cloudflared") or ""
        if not path:
            self.log("[TUNNEL] cloudflared is not available. Termux: run `pkg install cloudflared`, "
                     "or set PUBLIC_URL=https://your-domain and restart.")
        return path

    async def _pump(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stderr is not None
        while True:
            line = await proc.stderr.readline()
            if not line:
                return
            text = line.decode("utf-8", "replace")
            for m in _URL_RE.finditer(text):
                if m.group(1) == "api":      # api.trycloudflare.com appears in error lines
                    continue
                url = m.group(0)
                if url != self.url:
                    self.url = url
                    self.log(f"[TUNNEL] public link: {url}")
                    if self.on_url:
                        self.on_url(url)

    async def run(self) -> None:
        binary = await self._ensure_binary()
        if not binary:
            return
        delay = 3.0
        try:
            while True:
                self.url = ""
                try:
                    self._proc = await asyncio.create_subprocess_exec(
                        binary, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.port}",
                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
                        preexec_fn=_die_with_parent if os.name == "posix" else None)
                    await self._pump(self._proc)
                    await self._proc.wait()
                except asyncio.CancelledError:
                    raise
                except Exception as ex:
                    self.log(f"[TUNNEL] cloudflared failed to start: {type(ex).__name__}")
                self.log(f"[TUNNEL] cloudflared stopped - restarting in {int(delay)}s (the link will change)")
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60.0)
        finally:
            await self.stop()

    async def stop(self) -> None:
        p, self._proc = self._proc, None
        if p and p.returncode is None:
            try:
                p.terminate()
                await asyncio.wait_for(p.wait(), timeout=5)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
