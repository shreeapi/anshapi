"""Remove every trace of the provider's domain (and secrets) from what a buyer receives."""
import json
import re
from functools import lru_cache
from urllib.parse import urlsplit

from publicsuffixlist import PublicSuffixList

from ..config import get_settings

KEEP_HEADERS = ("content-type", "cache-control", "content-language", "content-disposition", "etag",
                "last-modified")
TEXTUAL = ("text/", "json", "xml", "javascript", "yaml", "csv", "x-www-form-urlencoded", "svg")


LABEL = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")


class Leak(Exception):
    """A binary response contains something that cannot be rewritten."""


@lru_cache
def _psl() -> PublicSuffixList:
    return PublicSuffixList()


def registrable(host: str) -> str:
    return _psl().privatesuffix(host) or host


class Rewriter:
    def __init__(self, base_url: str, gateway_base: str, secrets: list[str] = (), ips: list[str] = ()):
        parts = urlsplit(base_url)
        self.host = parts.hostname.lower()
        self.domain = registrable(self.host)
        self.gateway = gateway_base
        self.public_host = urlsplit(get_settings().public_url).hostname
        path = parts.path.rstrip("/")
        self.base_re = re.compile(r"(?:https?:)?//" + re.escape(self.host) + r"(?::443)?" + re.escape(path)
                                  + r"(?=[/?#\"'\s<>)]|$)", re.I)
        # Literal search only; subdomains are picked up by walking left. A leading "(...)*" regex is quadratic.
        self.domain_re = re.compile(re.escape(self.domain) + r"(?![a-z0-9-])", re.I)
        # "Bearer abc123" must also hide a bare "abc123" echoed back by the provider.
        parts_of = {p for s in secrets for p in (s, s.split()[-1] if s.split() else "")}
        self.hidden = sorted({s for s in parts_of if len(s) >= 6}, key=len, reverse=True)
        self.ips = sorted(set(ips), key=len, reverse=True)

    def _hide_hosts(self, value: str) -> str:
        out, done = [], 0
        for m in self.domain_re.finditer(value):
            start = m.start()
            while start - 1 > done and value[start - 1] == ".":
                label = start - 1
                while label > done and value[label - 1] in LABEL:
                    label -= 1
                if label == start - 1:
                    break
                start = label
            out += [value[done:start], self.public_host]
            done = m.end()
        return "".join(out) + value[done:] if out else value

    def text(self, value: str) -> str:
        value = self.base_re.sub(lambda _: self.gateway, value)
        value = self._hide_hosts(value)
        for secret in self.hidden:
            value = value.replace(secret, "[redacted]")
        for ip in self.ips:
            value = re.sub(r"(?<![0-9a-f.:])" + re.escape(ip) + r"(?![0-9a-f.:]*[0-9a-f])", "0.0.0.0", value, flags=re.I)
        return value

    def walk(self, node):
        if isinstance(node, str):
            return self.text(node)
        if isinstance(node, list):
            return [self.walk(v) for v in node]
        if isinstance(node, dict):
            return {self.text(k): self.walk(v) for k, v in node.items()}
        return node

    def body(self, content: bytes, content_type: str) -> tuple[bytes, str]:
        ctype = content_type.lower()
        if "json" in ctype:
            try:  # parsing first also defeats \/ and \uXXXX escaping
                data = json.loads(content)
                return json.dumps(self.walk(data), ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace"), content_type
            except (ValueError, RecursionError):
                pass
        if any(t in ctype for t in TEXTUAL):
            match = re.search(r"charset=([\w-]+)", ctype)
            try:
                decoded = content.decode(match.group(1) if match else "utf-8")
                return self.text(decoded).encode(), ctype.split(";")[0] + "; charset=utf-8"
            except (UnicodeDecodeError, LookupError):
                pass
        lowered = content.lower()
        needles = [self.domain.encode(), self.domain.encode("utf-16-le")] + [s.lower().encode() for s in self.hidden]
        if any(n in lowered for n in needles):
            raise Leak()
        return content, content_type

    def headers(self, upstream) -> dict:
        """Allowlist only: Server, X-Powered-By, Via, Set-Cookie and friends never pass."""
        return {h: self.text(upstream[h]) for h in KEEP_HEADERS if h in upstream}
