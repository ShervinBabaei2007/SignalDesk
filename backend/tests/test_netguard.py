"""netguard.fetch connects to the address it checked, so a DNS answer that changes cannot reach a private host."""

import socket

import httpx
import pytest

from app import netguard

PUBLIC = "93.184.215.14"


def answers(*ips):
    """A fake getaddrinfo that gives each lookup the next address in `ips` (the last one repeats)."""
    calls = []

    def getaddrinfo(host, port, *args, **kwargs):
        ip = ips[min(len(calls), len(ips) - 1)]
        calls.append(host)
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        return [(family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, port))]

    return getaddrinfo, calls


@pytest.fixture
def seen(monkeypatch):
    """Route every client netguard opens through a mock transport, and record the requests it would send."""
    requests = []
    replies = {}

    def handler(request):
        requests.append(request)
        return replies.get(request.url.path, httpx.Response(200, content=b"<rss/>"))

    real_client = httpx.Client
    monkeypatch.setattr(netguard.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    return requests, replies


def test_rebinding_resolver_cannot_redirect_the_connection(monkeypatch, seen):
    """A resolver that answers public for the check and loopback afterwards still only gets the public address used."""
    requests, _ = seen
    getaddrinfo, calls = answers(PUBLIC, "127.0.0.1")
    monkeypatch.setattr(netguard.socket, "getaddrinfo", getaddrinfo)

    resp = netguard.fetch("http://feeds.example.com/rss")

    assert resp.content == b"<rss/>"
    assert calls == ["feeds.example.com"]  # one lookup, no second chance to answer differently
    assert requests[0].url.host == PUBLIC
    assert requests[0].headers["host"] == "feeds.example.com"
    assert str(resp.url) == "http://feeds.example.com/rss"


def test_each_redirect_is_checked_and_pinned(monkeypatch, seen):
    """A redirect to a name that now resolves to a private address is refused before it is requested."""
    requests, replies = seen
    replies["/rss"] = httpx.Response(302, headers={"location": "http://inner.example.com/admin"})
    getaddrinfo, _ = answers(PUBLIC, "10.0.0.5")
    monkeypatch.setattr(netguard.socket, "getaddrinfo", getaddrinfo)

    with pytest.raises(netguard.UnsafeURL):
        netguard.fetch("http://feeds.example.com/rss")
    assert [r.url.host for r in requests] == [PUBLIC]


def test_https_keeps_the_name_for_tls_and_ipv6_is_bracketed(monkeypatch, seen):
    """TLS still verifies the certificate against the name (SNI), and an IPv6 address becomes a valid URL host."""
    requests, _ = seen
    getaddrinfo, _ = answers("2606:2800:21f:cb07:6820:80da:af6b:8b2c")
    monkeypatch.setattr(netguard.socket, "getaddrinfo", getaddrinfo)

    netguard.fetch("https://feeds.example.com:8443/rss")

    assert requests[0].url.host == "2606:2800:21f:cb07:6820:80da:af6b:8b2c"
    assert requests[0].url.port == 8443
    assert requests[0].headers["host"] == "feeds.example.com:8443"
    assert requests[0].extensions["sni_hostname"] == "feeds.example.com"
