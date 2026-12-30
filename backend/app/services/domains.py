import dns.asyncresolver
import dns.exception

from . import ssrf

WELL_KNOWN = "/.well-known/anshapi-verify.txt"


async def dns_txt(name: str) -> list[str]:
    try:
        answer = await dns.asyncresolver.resolve(name, "TXT", lifetime=8)
    except (dns.exception.DNSException, OSError):
        return []
    return [b"".join(r.strings).decode("utf-8", "replace") for r in answer]


async def verify(host: str, token: str, method: str) -> bool:
    expected = f"anshapi-verify={token}"
    if method == "dns":
        return expected in await dns_txt(f"_anshapi.{host}")
    try:
        r = await ssrf.fetch("GET", f"https://{host}{WELL_KNOWN}")
    except (ssrf.Blocked, ssrf.UpstreamError):
        return False
    return r.status == 200 and r.content.decode("utf-8", "replace").strip() == expected
