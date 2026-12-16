"""The render browser's egress proxy: it connects only to addresses ``safe_url`` checked."""

import asyncio

import httpx
import pytest
from tsp.crawl.egress_proxy import EgressProxy

PUBLIC = "93.184.216.34"


class Origin:
    """A stand-in for the sites: an HTTP server that records what reached it, and an echo
    server for CONNECT tunnels."""

    def __init__(self):
        self.heads: list[str] = []
        self.dialled: list[tuple[str, int]] = []

    async def http(self, reader, writer):
        head = (await reader.readuntil(b"\r\n\r\n")).decode()
        self.heads.append(head)
        body = b"hello from the origin"
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(body), body))
        await writer.drain()
        writer.close()

    async def echo(self, reader, writer):
        while data := await reader.read(1024):
            writer.write(data.upper())
            await writer.drain()
        writer.close()

    async def __aenter__(self):
        self._http = await asyncio.start_server(self.http, "127.0.0.1", 0)
        self._echo = await asyncio.start_server(self.echo, "127.0.0.1", 0)
        return self

    async def __aexit__(self, *exc):
        for s in (self._http, self._echo):
            s.close()

    async def open(self, ip, port):
        """Stands in for the network: the checked public address reaches these local servers."""
        self.dialled.append((ip, port))
        assert ip == PUBLIC, f"the proxy dialled {ip}, not the address it checked"
        server = self._http if port == 80 else self._echo
        return await asyncio.open_connection("127.0.0.1", server.sockets[0].getsockname()[1])


def resolver(answers):
    """``answers`` maps a host to a list of answers, used one per lookup (a rebinding name)."""

    async def resolve(host):
        if host not in answers:
            raise OSError("no such host")
        seq = answers[host]
        return seq.pop(0) if len(seq) > 1 else seq[0]

    return resolve


HOSTS = {"site.test": [[PUBLIC]], "inside.test": [["10.0.0.7"]]}


def make(origin, answers=None):
    names = {k: [list(a) for a in v] for k, v in (answers or HOSTS).items()}
    return EgressProxy(resolver(names), opener=origin.open, idle_timeout=5)


async def connect(proxy, target):
    reader, writer = await asyncio.open_connection("127.0.0.1", proxy.port)
    writer.write(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
    await writer.drain()
    status = (await reader.readuntil(b"\r\n\r\n")).split(b"\r\n")[0].decode()
    return status, reader, writer


async def test_plain_http_goes_to_the_checked_address_in_origin_form():
    async with Origin() as origin, make(origin) as proxy:
        async with httpx.AsyncClient(proxy=proxy.url, trust_env=False) as c:
            r = await c.get("http://site.test/page?q=1", headers={"X-Kept": "yes"})
    assert r.status_code == 200 and r.text == "hello from the origin"
    head = origin.heads[0]
    assert head.startswith("GET /page?q=1 HTTP/1.1\r\n")
    assert "Host: site.test\r\n" in head and "X-Kept: yes" in head
    assert "Connection: close" in head and "proxy-connection" not in head.lower()
    assert origin.dialled == [(PUBLIC, 80)]


async def test_a_tunnel_goes_to_the_checked_address():
    async with Origin() as origin, make(origin) as proxy:
        status, reader, writer = await connect(proxy, "site.test:443")
        assert status == "HTTP/1.1 200 Connection Established"
        writer.write(b"tls bytes")
        await writer.drain()
        assert await reader.readexactly(9) == b"TLS BYTES"
        writer.close()
    assert origin.dialled == [(PUBLIC, 443)]


@pytest.mark.parametrize(
    "target",
    [
        "169.254.169.254:443",  # the cloud metadata address
        "inside.test:443",  # resolves to a private address
        "127.0.0.1:443",
        "localhost:443",
        "site.test:22",  # a port outside the allowed list
        "nowhere.test:443",  # does not resolve
    ],
)
async def test_tunnels_to_private_addresses_and_other_ports_are_refused(target):
    async with Origin() as origin, make(origin) as proxy:
        status, _, writer = await connect(proxy, target)
        writer.close()
    assert status.startswith("HTTP/1.1 403")
    assert proxy.blocked == [target] and origin.dialled == []


async def test_plain_http_to_a_private_address_is_refused():
    async with Origin() as origin, make(origin) as proxy:
        async with httpx.AsyncClient(proxy=proxy.url, trust_env=False) as c:
            r = await c.get("http://inside.test/admin")
            r2 = await c.get("http://169.254.169.254/latest/meta-data/")
    assert (r.status_code, r2.status_code) == (403, 403) and origin.dialled == []


async def test_a_rebinding_name_cannot_reach_a_private_address():
    """The name answers public, then private. The proxy looks it up once per request and dials
    the address it checked; the browser never looks it up."""
    rebinding = {"rebind.test": [[PUBLIC], ["127.0.0.1"]]}
    async with Origin() as origin, make(origin, rebinding) as proxy:
        ok, _, w1 = await connect(proxy, "rebind.test:443")
        w1.close()
        refused, _, w2 = await connect(proxy, "rebind.test:443")
        w2.close()
    assert ok.endswith("200 Connection Established") and refused.startswith("HTTP/1.1 403")
    assert origin.dialled == [(PUBLIC, 443)]


async def test_malformed_requests_are_refused():
    async with Origin() as origin, make(origin) as proxy:
        for raw in (
            b"NONSENSE\r\n\r\n",
            b"GET /relative HTTP/1.1\r\n\r\n",
            b"CONNECT nohost HTTP/1.1\r\n\r\n",
        ):
            reader, writer = await asyncio.open_connection("127.0.0.1", proxy.port)
            writer.write(raw)
            await writer.drain()
            status = (await reader.readuntil(b"\r\n")).decode()
            assert status.startswith("HTTP/1.1 400"), (raw, status)
            writer.close()
    assert origin.dialled == []


async def test_the_browser_is_told_to_send_everything_through_the_proxy():
    async with EgressProxy() as proxy:
        args = proxy.chromium_args()
        assert f"--proxy-server=http://127.0.0.1:{proxy.port}" in args
    assert "--proxy-bypass-list=<-loopback>" in args
    assert "--disable-quic" in args
    assert "--force-webrtc-ip-handling-policy=disable_non_proxied_udp" in args
