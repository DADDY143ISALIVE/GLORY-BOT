# -*- coding: utf-8 -*-
"""Start-up hygiene: one running copy, and a free port. Standard library only.

Why: on Termux an earlier `python app.py` often stays alive in the background, and the next start dies with
"[Errno 98] address already in use" (and two copies polling one Telegram token fight each other).
"""
import os
import signal
import socket
import time
from typing import Callable, Optional


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:                                   # a zombie has already exited, it only waits to be reaped
        with open(f"/proc/{pid}/stat", "r", encoding="utf-8", errors="replace") as f:
            if f.read().rsplit(")", 1)[-1].split()[0] == "Z":
                return False
    except Exception:
        pass
    return True


def _cmdline(pid: int) -> Optional[str]:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return f.read().replace(b"\0", b" ").decode("utf-8", "replace")
    except Exception:
        return None


def stop_previous(pidfile: str, log: Callable[[str], None], marker: str = "app.py") -> bool:
    """If the pid file names a live process that really is another copy of this app, stop it
    (SIGTERM, then SIGKILL after 8 s). Returns True when one was stopped."""
    try:
        with open(pidfile, "r", encoding="utf-8") as f:
            pid = int((f.read() or "0").strip())
    except Exception:
        return False
    if pid <= 0 or pid == os.getpid() or not _alive(pid):
        return False
    cmd = _cmdline(pid)
    if cmd is None or marker not in cmd:
        log(f"[START] pid file points to pid {pid}, which is not this app - leaving it alone")
        return False
    log(f"[START] another copy is already running (pid {pid}) - stopping it")
    try:
        os.kill(pid, signal.SIGTERM)
    except Exception:
        return False
    end = time.time() + 8
    while time.time() < end and _alive(pid):
        time.sleep(0.2)
    if _alive(pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except Exception:
            pass
        end = time.time() + 3
        while time.time() < end and _alive(pid):
            time.sleep(0.2)
    return not _alive(pid)


def write_pid(pidfile: str) -> None:
    try:
        with open(pidfile, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except Exception:
        pass


def remove_pid(pidfile: str) -> None:
    try:
        with open(pidfile, "r", encoding="utf-8") as f:
            mine = (f.read().strip() == str(os.getpid()))
        if mine:
            os.remove(pidfile)
    except Exception:
        pass


def port_free(port: int, host: str = "0.0.0.0") -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def pick_port(preferred: int, strict: bool, log: Callable[[str], None], host: str = "0.0.0.0") -> int:
    """preferred if free. strict (a hosting platform dictated PORT): fail loudly instead of moving.
    Otherwise the next free port above it, then any free port."""
    if port_free(preferred, host):
        return preferred
    if strict:
        raise OSError(f"Port {preferred} (from the PORT variable) is already in use")
    for p in range(preferred + 1, preferred + 51):
        if port_free(p, host):
            log(f"[START] port {preferred} is busy - using {p} instead")
            return p
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind((host, 0))
        p = s.getsockname()[1]
    finally:
        s.close()
    log(f"[START] ports {preferred}-{preferred + 50} are busy - using {p} instead")
    return p
