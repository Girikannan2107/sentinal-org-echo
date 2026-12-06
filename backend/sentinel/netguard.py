"""SSRF-safe URL import (WeKnora: safe outbound requests with an allowlist mode).

Only http(s); the host must resolve to public addresses only; redirects are followed by hand and each
hop is checked again; responses are capped in size. With URL_IMPORT_ALLOWLIST set, only those hosts.
"""
from __future__ import annotations

import ipaddress
import socket
from typing import Tuple
from urllib.parse import urljoin, urlparse

import httpx

from .config import get_settings

MAX_BYTES = 5 * 1024 * 1024


class BlockedURL(ValueError):
    pass


def check(url: str) -> str:
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise BlockedURL("only http and https links can be imported")
    allow = [h.strip().lower() for h in get_settings().url_import_allowlist.split(",") if h.strip()]
    if allow and p.hostname.lower() not in allow:
        raise BlockedURL("this host is not on the import allowlist")
    try:
        infos = socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80))
    except socket.gaierror:
        raise BlockedURL("the host name cannot be found") from None
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            raise BlockedURL("links to private or local network addresses are not allowed")
    return url


def fetch(url: str) -> Tuple[str, bytes, str]:
    """Returns (final url, body, content type)."""
    for _ in range(5):
        check(url)
        with httpx.stream("GET", url, timeout=20, follow_redirects=False,
                          headers={"User-Agent": "SentinelEcho-import/1.0"}) as r:
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                url = urljoin(url, r.headers["location"])
                continue
            if r.status_code >= 400:
                raise BlockedURL(f"the page answered HTTP {r.status_code}")
            body = b""
            for chunk in r.iter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    raise BlockedURL("the page is larger than 5 MB")
            return url, body, r.headers.get("content-type", "")
    raise BlockedURL("too many redirects")
