"""Safe outbound fetching for URLs that visitors control (their feeds and the pages those feeds link to).

Anyone with a workspace can add a feed URL, so the server must never be tricked into requesting its own
network (localhost, cloud metadata, private ranges). Every hop, including redirects, is checked, and
responses are size-capped. Each hop resolves the name once and connects to the exact address that was
checked (the original name still goes in the Host header and TLS SNI), so a hostile DNS server cannot
answer with a public address for the check and a private one for the connection (DNS rebinding).
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx

ALLOWED_PORTS = {None, 80, 443, 8080, 8443}  # None means the scheme's default port
MAX_REDIRECTS = 4  # hops followed before giving up


class UnsafeURL(ValueError):
    """The URL is not a public http(s) address."""


def check_url(url: str) -> None:
    """Raise UnsafeURL unless `url` is http(s) on a normal port and every address it resolves to is public."""
    resolve_public(url)


def resolve_public(url: str) -> str:
    """Check `url` like :func:`check_url` and return one of the public addresses it resolved to."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise UnsafeURL("Only public http(s) URLs are allowed")
    try:
        port = parsed.port
    except ValueError:
        raise UnsafeURL("Invalid port") from None
    if port not in ALLOWED_PORTS:
        raise UnsafeURL("That port is not allowed")
    try:
        infos = socket.getaddrinfo(parsed.hostname, port or 443, proto=socket.IPPROTO_TCP)
    except OSError:
        raise UnsafeURL("That host could not be resolved") from None
    # Take each resolved IP from the sockaddr tuple, stripping any IPv6 zone id ("%eth0").
    addresses = {info[4][0].split("%")[0] for info in infos}
    if not addresses or not all(ipaddress.ip_address(a).is_global for a in addresses):
        raise UnsafeURL("That address is not public")
    return sorted(addresses)[0]


def _pinned(url: str, address: str) -> tuple[str, str]:
    """`url` with its host swapped for the checked `address`, and the Host header value for the original name."""
    parsed = urlparse(url)
    host = f"[{address}]" if ":" in address else address
    netloc = f"{host}:{parsed.port}" if parsed.port else host
    host_header = f"{parsed.hostname}:{parsed.port}" if parsed.port else parsed.hostname
    return parsed._replace(netloc=netloc).geturl(), host_header


def fetch(url: str, *, headers: dict | None = None, timeout: float = 12.0, max_bytes: int = 3_000_000) -> httpx.Response:
    """GET `url`, validating the URL and every redirect hop, and reading at most `max_bytes`."""
    # trust_env=False: a proxy from the environment would look the name up again itself.
    with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as client:
        # The first request plus up to MAX_REDIRECTS hops, each re-checked before it is requested.
        for _ in range(MAX_REDIRECTS + 1):
            target, host_header = _pinned(url, resolve_public(url))
            request = client.build_request("GET", target, headers={**(headers or {}), "Host": host_header},
                                           extensions={"sni_hostname": urlparse(url).hostname})
            resp = client.send(request, stream=True)
            try:
                if resp.is_redirect and resp.headers.get("location"):
                    url = urljoin(url, resp.headers["location"])  # relative to the name, not the pinned address
                    continue
                body = bytearray()
                # Stream the body and stop reading once it passes the size cap.
                for chunk in resp.iter_bytes():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        break
                # iter_bytes() already decoded compressed bodies, so drop the old length/encoding headers
                # before building the response; keeping them would try to decode the bytes twice.
                headers = httpx.Headers(resp.headers)
                for header in ("content-encoding", "content-length", "transfer-encoding"):
                    headers.pop(header, None)
                return httpx.Response(resp.status_code, headers=headers, content=bytes(body[:max_bytes]),
                                      request=httpx.Request("GET", url))
            finally:
                resp.close()
    raise UnsafeURL("Too many redirects")
