import httpx
import pytest

from app.services import ssrf


@pytest.mark.parametrize("ip", [
    "127.0.0.1", "10.0.0.5", "172.16.1.1", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1",
    "::1", "fd00::1", "fe80::1", "fe80::1%eth0", "::ffff:127.0.0.1", "::ffff:169.254.169.254", "64:ff9b::a9fe:a9fe",
    "2002:7f00:1::", "fd00:ec2::254",
])
def test_non_public_addresses(ip):
    assert not ssrf.is_public(ip)


@pytest.mark.parametrize("url", [
    "http://example.com", "https://127.0.0.1/", "https://[::1]/", "https://user:pw@example.com",
    "https://example.com:8080", "https://localhost/", "https://metadata.internal/", "file:///etc/passwd",
    "https://2130706433/", "https://example.com./",
])
def test_bad_urls(url):
    with pytest.raises(ssrf.Blocked):
        ssrf.parse_url(url)


def fake_dns(monkeypatch, table):
    async def resolve(host):
        value = table[host]
        return value.pop(0) if value and isinstance(value[0], list) else value
    monkeypatch.setattr(ssrf, "resolve", resolve)


def fake_transport(monkeypatch, handler):
    monkeypatch.setattr(ssrf, "make_transport", lambda: httpx.MockTransport(handler))


async def test_one_private_record_blocks_the_host(monkeypatch):
    fake_dns(monkeypatch, {"a.example.com": ["93.184.216.34", "10.0.0.1"]})
    with pytest.raises(ssrf.Blocked):
        await ssrf.fetch("GET", "https://a.example.com/")


async def test_connects_to_checked_ip_and_rechecks_dns_each_call(monkeypatch):
    seen = []

    def handler(req):
        seen.append((req.url.host, req.headers["host"], req.extensions["sni_hostname"]))
        return httpx.Response(200, stream=httpx.ByteStream(b"ok"))
    fake_dns(monkeypatch, {"a.example.com": [["93.184.216.34"], ["127.0.0.1"]]})
    fake_transport(monkeypatch, handler)
    assert (await ssrf.fetch("GET", "https://a.example.com/")).content == b"ok"
    assert seen == [("93.184.216.34", "a.example.com", "a.example.com")]
    with pytest.raises(ssrf.Blocked):  # rebinding on the second call
        await ssrf.fetch("GET", "https://a.example.com/")


@pytest.mark.parametrize("target", ["https://169.254.169.254/latest", "http://a.example.com/x",
                                    "https://other.example.org/x"])
async def test_unsafe_redirects(monkeypatch, target):
    fake_dns(monkeypatch, {"a.example.com": ["93.184.216.34"], "other.example.org": ["93.184.216.35"]})
    fake_transport(monkeypatch, lambda r: httpx.Response(302, headers={"location": target}))
    with pytest.raises(ssrf.Blocked):
        await ssrf.fetch("GET", "https://a.example.com/")


async def test_redirect_loop_and_size_limit(monkeypatch):
    fake_dns(monkeypatch, {"a.example.com": ["93.184.216.34"]})
    fake_transport(monkeypatch, lambda r: httpx.Response(302, headers={"location": "/again"}))
    with pytest.raises(ssrf.UpstreamError, match="redirects"):
        await ssrf.fetch("GET", "https://a.example.com/")
    fake_transport(monkeypatch, lambda r: httpx.Response(200, stream=httpx.ByteStream(b"x" * 5_000_001)))
    with pytest.raises(ssrf.UpstreamError, match="large"):
        await ssrf.fetch("GET", "https://a.example.com/")
    import gzip
    fake_transport(monkeypatch, lambda r: httpx.Response(
        200, headers={"content-encoding": "gzip"}, stream=httpx.ByteStream(gzip.compress(b"0" * 8_000_000))))
    with pytest.raises(ssrf.UpstreamError, match="large"):
        await ssrf.fetch("GET", "https://a.example.com/")
