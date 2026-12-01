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


def client(**kw) -> httpx.Client:
    """An httpx.Client whose every request, redirects included, goes through the guard."""
    return httpx.Client(event_hooks={"request": [guard]}, **kw)


def async_client(**kw) -> httpx.AsyncClient:
    return httpx.AsyncClient(event_hooks={"request": [aguard]}, **kw)
