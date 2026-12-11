"""Outgoing-request guard: stops RankScope from being used to reach private networks.

When RankScope is online, anyone with an account can type a URL into the crawler, On-Page
Checker, monitors or CMS connection. Without this guard those URLs (or a redirect from them)
could point at the server's own internal addresses: localhost, the cloud metadata service
(169.254.169.254), the private network behind it. Every hop, redirects included, is checked.

Online (PUBLIC_URL set) private addresses are blocked. On your own computer they are allowed,
so you can still audit a site running on localhost. ALLOW_PRIVATE_URLS=true/false overrides.
"""
import asyncio
import ipaddress
import socket

import httpx

from . import config


class UnsafeURL(httpx.RequestError):
    """Raised for a URL that points at a private or local address. It is an httpx.HTTPError,
    so every existing `except httpx.HTTPError` shows it to the user as a normal fetch error."""


def _blocked_ip(ip_text: str) -> bool:
    ip = ipaddress.ip_address(ip_text.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not ip.is_global or ip.is_multicast


def _check_scheme(request: httpx.Request) -> None:
    if request.url.scheme not in ("http", "https"):
        raise UnsafeURL(f"Only http and https addresses can be fetched ({request.url.scheme}:)", request=request)


def _check_addresses(request: httpx.Request, infos) -> None:
    for info in infos:
        if _blocked_ip(info[4][0]):
            raise UnsafeURL(f"{request.url.host} points to a private or local network address, "
                            "which RankScope won't fetch when it's online.", request=request)


def _port(request: httpx.Request) -> int:
    return request.url.port or (443 if request.url.scheme == "https" else 80)


def guard(request: httpx.Request) -> None:
    """httpx request hook (sync clients)."""
    _check_scheme(request)
    if not config.BLOCK_PRIVATE_URLS:
        return
    try:
        infos = socket.getaddrinfo(request.url.host, _port(request), proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return  # unknown host: let httpx report its normal connection error
    _check_addresses(request, infos)


async def aguard(request: httpx.Request) -> None:
    """httpx request hook (async clients)."""
    _check_scheme(request)
    if not config.BLOCK_PRIVATE_URLS:
        return
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(request.url.host, _port(request), proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return
    _check_addresses(request, infos)


# ---- connect-time check (DNS rebinding) ---------------------------------------------------------
# The request hook above looks the name up, but httpx looks it up again when it connects: a hostile DNS
# server can answer "public" the first time and "169.254.169.254" the second. So the connection itself
# resolves once, refuses if any answer is private, and connects to that checked IP. TLS still verifies
# the certificate against the hostname (httpcore uses the URL's host for SNI, not the connect address).

def _pick(host: str, infos) -> str:
    ips = [i[4][0] for i in infos]
    if not ips:
        raise httpcore.ConnectError(f"Couldn't resolve {host}")
    bad = [ip for ip in ips if _blocked_ip(ip)]
    if bad:
        raise httpcore.ConnectError(f"{host} points to a private or local network address, which RankScope won't fetch when it's online.")
    return ips[0]


try:
    import httpcore
    from httpcore._backends.anyio import AnyIOBackend
    from httpcore._backends.sync import SyncBackend

    class _SafeSync(SyncBackend):
        def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
            if config.BLOCK_PRIVATE_URLS:
                try:
                    host = _pick(host, socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP))
                except socket.gaierror as e:
                    raise httpcore.ConnectError(str(e)) from e
            return super().connect_tcp(host, port, timeout=timeout, local_address=local_address, socket_options=socket_options)

    class _SafeAsync(AnyIOBackend):
        async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
            if config.BLOCK_PRIVATE_URLS:
                try:
                    infos = await asyncio.get_running_loop().getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
                except socket.gaierror as e:
                    raise httpcore.ConnectError(str(e)) from e
                host = _pick(host, infos)
            return await super().connect_tcp(host, port, timeout=timeout, local_address=local_address, socket_options=socket_options)
except ImportError:  # httpcore internals moved: fall back to the request hook alone
    _SafeSync = _SafeAsync = None

_TRANSPORT_KW = ("verify", "cert", "limits", "http1", "http2", "trust_env", "retries")


def _transport(cls, backend, kw):
    tkw = {k: kw.pop(k) for k in _TRANSPORT_KW if k in kw}
    if backend is None:
        return None, kw
    t = cls(**tkw)
    pool = getattr(t, "_pool", None)
    if pool is None or not hasattr(pool, "_network_backend"):
        return None, {**kw, **tkw}
    pool._network_backend = backend()
    return t, kw


def check_url(url: str) -> None:
    """Raises UnsafeURL if url isn't http(s) or (online) resolves to a private address. For settings such as
    the Ollama server address, which are fetched with ordinary clients."""
    try:
        req = httpx.Request("GET", url)
    except (httpx.InvalidURL, ValueError) as e:
        raise UnsafeURL(f"Not a valid address: {url[:100]}") from e
    if not req.url.host:
        raise UnsafeURL(f"Not a valid address: {url[:100]}", request=req)
    guard(req)


def client(**kw) -> httpx.Client:
    """An httpx.Client whose every request, redirects included, goes through the guard."""
    t, kw = _transport(httpx.HTTPTransport, _SafeSync, kw)
    return httpx.Client(event_hooks={"request": [guard]}, **({"transport": t} if t else {}), **kw)


def async_client(**kw) -> httpx.AsyncClient:
    t, kw = _transport(httpx.AsyncHTTPTransport, _SafeAsync, kw)
    return httpx.AsyncClient(event_hooks={"request": [aguard]}, **({"transport": t} if t else {}), **kw)
