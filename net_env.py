"""Cross-platform network, proxy, and SSL certificate bootstrap for Delilah.

Solves three real-world connectivity issues on macOS, Windows, and Linux:
  1. `uv` self-contained Python builds (`python-build-standalone`) may need `SSL_CERT_FILE` pointed at
     `/etc/ssl/cert.pem` or `certifi.where()` so `urllib`, `httpx`, `requests`, and `imaplib` never fail TLS.
  2. Apps launched from macOS Finder / Spotlight / Launchpad do not inherit Terminal `https_proxy` exports,
     and Clash Verge / ClashX / Surge / V2Ray users often run a local HTTP proxy on `127.0.0.1` (`7897`,
     `7890`, `7892`, `6152`, `10809`, `1087`) with or without macOS System Proxy toggled on.
  3. Raw `socket.create_connection(("1.1.1.1", 53))` fails behind HTTP proxies / firewalls even when HTTPS
     works fine — `check_online()` tests through the active proxy as well as direct sockets.
"""
from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import threading
import time

_LOCAL_PROXY_PORTS = (7897, 7890, 7892, 6152, 10809, 1087, 8118)
_LOCK = threading.Lock()
_BOOTSTRAPPED = False
_ONLINE_CACHE: dict[str, object] = {"t": 0.0, "online": False, "ping_ms": None}


def _ensure_ssl_certs():
    """Ensure SSL_CERT_FILE / REQUESTS_CA_BUNDLE point to a readable CA bundle."""
    cur = os.environ.get("SSL_CERT_FILE", "").strip()
    if cur and os.path.isfile(cur):
        return
    candidates: list[str] = []
    try:
        import ssl
        vp = ssl.get_default_verify_paths()
        if vp.cafile and os.path.isfile(vp.cafile):
            candidates.append(vp.cafile)
    except Exception:
        pass
    if sys.platform == "darwin" and os.path.isfile("/etc/ssl/cert.pem"):
        candidates.append("/etc/ssl/cert.pem")
    try:
        import certifi
        cw = certifi.where()
        if cw and os.path.isfile(cw):
            candidates.append(cw)
    except Exception:
        pass
    for c in candidates:
        if os.path.isfile(c):
            os.environ.setdefault("SSL_CERT_FILE", c)
            os.environ.setdefault("REQUESTS_CA_BUNDLE", c)
            break


def _set_http_proxy_env(proxy_url: str):
    p = (proxy_url or "").strip()
    if not p:
        return
    if "://" not in p:
        p = "http://" + p
    for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
        os.environ[k] = p
    # Clear socks all_proxy when an HTTP proxy is available so stdlib urllib never fails on socks5://
    for sk in ("all_proxy", "ALL_PROXY"):
        if os.environ.get(sk, "").lower().startswith("socks"):
            os.environ.pop(sk, None)


def active_http_proxy() -> str:
    """Return active HTTP(S) proxy URL if configured, else ''."""
    for k in ("https_proxy", "HTTPS_PROXY", "http_proxy", "HTTP_PROXY"):
        v = (os.environ.get(k) or "").strip()
        if v:
            return v if "://" in v else f"http://{v}"
    return ""


def _read_macos_scutil_proxy() -> str:
    if sys.platform != "darwin":
        return ""
    try:
        out = subprocess.run(["scutil", "--proxy"], capture_output=True, text=True, timeout=1.5).stdout or ""
    except Exception:
        return ""
    for prefix in ("HTTPS", "HTTP"):
        en = re.search(rf"\b{prefix}Enable\s*:\s*1\b", out)
        mh = re.search(rf"\b{prefix}Proxy\s*:\s*(\S+)", out)
        mp = re.search(rf"\b{prefix}Port\s*:\s*(\d+)", out)
        if en and mh and mp:
            return f"http://{mh.group(1)}:{mp.group(1)}"
    return ""


def _probe_direct_tcp(timeout: float = 0.8) -> int | None:
    """Return direct RTT in ms to 1.1.1.1:443 or 8.8.8.8:443, or None if blocked/unreachable."""
    for host in ("1.1.1.1", "8.8.8.8"):
        t0 = time.monotonic()
        try:
            with socket.create_connection((host, 443), timeout=timeout):
                return max(1, int(round((time.monotonic() - t0) * 1000)))
        except OSError:
            continue
    return None


def _probe_via_http(proxy_url: str = "", timeout: float = 2.8) -> int | None:
    """Verify actual HTTP(S) internet reachability (optionally through `proxy_url`), returning RTT ms."""
    import urllib.request
    handlers = [urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})] if proxy_url else []
    opener = urllib.request.build_opener(*handlers)
    urls = (
        "http://connectivitycheck.gstatic.com/generate_204",
        "https://www.google.com/generate_204",
        "http://cp.cloudflare.com/generate_204",
    )
    for u in urls:
        t0 = time.monotonic()
        try:
            req = urllib.request.Request(u, headers={"User-Agent": "Delilah/1.0"})
            with opener.open(req, timeout=timeout) as resp:
                if resp.status in (200, 204, 301, 302):
                    return max(1, int(round((time.monotonic() - t0) * 1000)))
        except Exception:
            continue
    return None


def _discover_local_proxy_port() -> str:
    """Check common localhost proxy ports (Clash Verge 7897, Clash 7890, Surge 6152, V2Ray 10809)."""
    for port in _LOCAL_PROXY_PORTS:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.06):
                cand = f"http://127.0.0.1:{port}"
                if _probe_via_http(cand, timeout=2.0) is not None:
                    return cand
        except OSError:
            continue
    return ""


def configure_network_env(force_probe: bool = False) -> str:
    """Bootstrap SSL certs and HTTP(S) proxy env vars. Fast (<2ms) unless direct TCP fails."""
    global _BOOTSTRAPPED
    with _LOCK:
        if _BOOTSTRAPPED and not force_probe:
            return active_http_proxy()
        _ensure_ssl_certs()

        existing = active_http_proxy()
        if existing:
            _set_http_proxy_env(existing)
            _BOOTSTRAPPED = True
            return existing

        # 1. Check OS system proxy settings (macOS scutil / Windows Registry)
        if sys.platform == "darwin":
            sc_proxy = _read_macos_scutil_proxy()
            if sc_proxy:
                _set_http_proxy_env(sc_proxy)
                _BOOTSTRAPPED = True
                return sc_proxy
        elif sys.platform == "win32":
            import urllib.request
            sys_proxies = urllib.request.getproxies()
            win_p = sys_proxies.get("https") or sys_proxies.get("http") or ""
            if win_p:
                _set_http_proxy_env(win_p)
                _BOOTSTRAPPED = True
                return win_p

        # 2. If forced or on macOS/Windows where a local proxy client (Clash Verge etc.) may be running
        #    without System Proxy toggled on, probe localhost proxy ports if direct TCP is blocked.
        if force_probe or sys.platform in ("darwin", "win32"):
            if _probe_direct_tcp(timeout=0.55) is None:
                found = _discover_local_proxy_port()
                if found:
                    _set_http_proxy_env(found)
                    _BOOTSTRAPPED = True
                    return found

        _BOOTSTRAPPED = True
        return active_http_proxy()


def check_online(timeout: float = 2.5, force: bool = False) -> tuple[bool, int | None]:
    """Return `(is_online, ping_ms)` across direct internet AND HTTP/HTTPS proxies."""
    now = time.monotonic()
    if not force and (now - float(_ONLINE_CACHE["t"])) < (20.0 if _ONLINE_CACHE["online"] else 4.0):
        return bool(_ONLINE_CACHE["online"]), _ONLINE_CACHE["ping_ms"]  # type: ignore[return-value]

    proxy = configure_network_env(force_probe=False)

    ping_ms: int | None = None
    if proxy:
        ping_ms = _probe_via_http(proxy, timeout=timeout)
        if ping_ms is None:
            # User may have closed their proxy app and switched to direct Wi-Fi
            direct = _probe_direct_tcp(timeout=min(1.0, timeout))
            if direct is not None:
                for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
                    os.environ.pop(k, None)
                ping_ms = direct
    else:
        ping_ms = _probe_direct_tcp(timeout=min(1.0, timeout))
        if ping_ms is None:
            # Direct raw TCP to 1.1.1.1 blocked — check local proxy ports & HTTP generate_204
            proxy = configure_network_env(force_probe=True)
            ping_ms = _probe_via_http(proxy, timeout=timeout)

    online = ping_ms is not None
    _ONLINE_CACHE.update(t=now, online=online, ping_ms=ping_ms)
    return online, ping_ms


def is_online(timeout: float = 2.5) -> bool:
    return check_online(timeout=timeout)[0]
