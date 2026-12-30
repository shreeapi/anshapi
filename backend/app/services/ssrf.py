"""Outbound requests to provider servers. Every hop re-resolves DNS, rejects non-public addresses and
connects to the exact address that was checked, so DNS rebinding cannot swap the target."""
import asyncio
import ipaddress
import socket
import zlib
from dataclasses import dataclass

import httpx

from ..config import get_settings

MAX_REDIRECTS = 3
_NAT64 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))


class Blocked(Exception):
    """The target is not allowed. The message is safe to show to the API's owner only."""


class UpstreamError(Exception):
    pass


@dataclass
class Result:
    status: int
    headers: httpx.Headers
    content: bytes
    ips: list[str]


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if ip.version == 6:
        if ip.ipv4_mapped:
            return is_public(str(ip.ipv4_mapped))
        if ip.sixtofour or ip.teredo or any(ip in n for n in _NAT64):
            return False
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_link_local
                                 or ip.is_loopback or ip.is_unspecified)


async def resolve(host: str) -> list[str]:
    try:
        info = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise Blocked("Host does not resolve.")
    return list(dict.fromkeys(i[4][0] for i in info))


def make_transport() -> httpx.AsyncBaseTransport:
    return httpx.AsyncHTTPTransport(retries=0, trust_env=False)


def parse_url(url: str) -> httpx.URL:
    try:
        u = httpx.URL(url)
        port = u.port
    except (httpx.InvalidURL, ValueError, TypeError):
        raise Blocked("Invalid URL.")
    if u.scheme != "https":
        raise Blocked("Only https URLs are allowed.")
    if u.userinfo or port not in (None, 443):
        raise Blocked("Credentials and custom ports are not allowed.")
    host = u.host.lower()
    if not host or "." not in host or host.endswith((".local", ".internal", ".localhost", ".")):
        raise Blocked("A public domain name is required.")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return u
    raise Blocked("Use a domain name, not an IP address.")


async def check_url(url: str) -> tuple[httpx.URL, list[str]]:
    u = parse_url(url)
    ips = await resolve(u.host)
    if not ips or not all(is_public(ip) for ip in ips):
        raise Blocked("Host resolves to a private or reserved address.")
    return u, ips


def _decode(raw: bytes, encoding: str, limit: int) -> bytes:
    if encoding in ("", "identity"):
        return raw
    if encoding not in ("gzip", "deflate"):
        raise UpstreamError("unsupported encoding")
    try:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS if encoding == "gzip" else zlib.MAX_WBITS)
        out = d.decompress(raw, limit + 1)
    except zlib.error:
        raise UpstreamError("bad compression")
    if len(out) > limit:
        raise UpstreamError("response too large")
    return out


async def fetch(method: str, url: str, headers: dict | None = None, body: bytes = b"") -> Result:
    s = get_settings()
    limit = s.max_response_bytes
    seen_ips: list[str] = []
    try:
        async with asyncio.timeout(s.upstream_timeout_s):
            first_host = None
            for _ in range(MAX_REDIRECTS + 1):
                u, ips = await check_url(url)
                seen_ips += ips
                first_host = first_host or u.host
                if u.host != first_host:  # never carry provider secrets to another host
                    raise Blocked("Redirect to a different host.")
                hdrs = {**(headers or {}), "host": u.host, "accept-encoding": "identity"}
                # A fresh client per hop: a pooled connection must never be reused under another name.
                async with httpx.AsyncClient(transport=make_transport(), trust_env=False) as client:
                    req = client.build_request(method, u.copy_with(host=ips[0]), headers=hdrs, content=body,
                                               extensions={"sni_hostname": u.host})
                    r = await client.send(req, stream=True)
                    try:
                        if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                            url = str(u.join(r.headers["location"]))
                            if r.status_code in (301, 302, 303) and method != "HEAD":
                                method, body = "GET", b""
                            continue
                        raw = bytearray()
                        async for chunk in r.stream:
                            raw += chunk
                            if len(raw) > limit:
                                raise UpstreamError("response too large")
                        content = _decode(bytes(raw), r.headers.get("content-encoding", "").lower(), limit)
                        return Result(r.status_code, r.headers, content, seen_ips)
                    finally:
                        await r.aclose()
            raise UpstreamError("too many redirects")
    except TimeoutError:
        raise UpstreamError("timeout")
    except (httpx.HTTPError, httpx.InvalidURL, OSError):
        raise UpstreamError("connection failed")
