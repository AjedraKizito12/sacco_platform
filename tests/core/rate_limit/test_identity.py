from types import SimpleNamespace

import pytest

from app.core.rate_limit.identity import _map_audience, client_ip, derive_identity
from app.modules.iam.refusals import visitor_ip


def test_map_audience():
    assert _map_audience("platform") == "platform"
    assert _map_audience("tenant:acme") == "tenant"
    assert _map_audience("member:acme") == "member"


def test_map_audience_unknown_falls_back_to_anonymous():
    assert _map_audience("bogus") == "anonymous"
    assert _map_audience("") == "anonymous"


def test_client_ip_prefers_xff_when_trusted():
    class R:
        headers = {"x-forwarded-for": "9.9.9.9, 10.0.0.1"}

        class client:
            host = "172.17.0.1"

    assert client_ip(R(), trusted_proxy=True) == "9.9.9.9"
    assert client_ip(R(), trusted_proxy=False) == "172.17.0.1"


def test_client_ip_falls_back_when_no_xff_header():
    class R:
        headers: dict[str, str] = {}

        class client:
            host = "172.17.0.1"

    assert client_ip(R(), trusted_proxy=True) == "172.17.0.1"


def test_client_ip_returns_unknown_when_client_is_none_and_no_xff():
    # Request.client is Address | None; None in real deployments (unix
    # sockets, some proxy/ASGI setups). Must not raise.
    class R:
        headers: dict[str, str] = {}
        client = None

    assert client_ip(R(), trusted_proxy=True) == "unknown"
    assert client_ip(R(), trusted_proxy=False) == "unknown"


def test_client_ip_uses_xff_even_when_client_is_none():
    class R:
        headers = {"x-forwarded-for": "9.9.9.9, 10.0.0.1"}
        client = None

    assert client_ip(R(), trusted_proxy=True) == "9.9.9.9"


SAME_ADDRESS = [
    "172.19.0.1",
    "::ffff:172.19.0.1",
    "::ffff:ac13:1",
    "::FFFF:AC13:0001",
    "0:0:0:0:0:ffff:ac13:1",
    "0000:0000:0000:0000:0000:ffff:172.19.0.1",
    " ::ffff:ac13:1%eth0 ",
]


def _request(xff: str | None = None, host: str = "10.0.0.9") -> SimpleNamespace:
    return SimpleNamespace(
        headers={} if xff is None else {"x-forwarded-for": xff},
        client=SimpleNamespace(host=host),
    )


@pytest.mark.parametrize("spelling", SAME_ADDRESS)
async def test_every_spelling_of_an_ipv4_address_is_the_same_visitor(spelling: str) -> None:
    for request in (_request(xff=f"{spelling}, 10.0.0.1"), _request(host=spelling)):
        assert client_ip(request, trusted_proxy=True) == "172.19.0.1"
        assert visitor_ip(request) == "172.19.0.1"
        identity = await derive_identity(request, redis=None, session_factory=None)
        assert identity.key == "ip:172.19.0.1"


@pytest.mark.parametrize(
    ("raw", "saved"),
    [
        ("2001:DB8:0:0::1", "2001:db8::1"),
        ("2001:db8::1%anything-at-all", "2001:db8::1"),
        ("::1", "::1"),
        ("64:ff9b::ac13:1", "64:ff9b::ac13:1"),  # NAT64, a real IPv6 address
    ],
)
def test_ipv6_stays_ipv6(raw: str, saved: str) -> None:
    assert client_ip(_request(raw), trusted_proxy=True) == saved
    assert visitor_ip(_request(raw)) == saved


@pytest.mark.parametrize(
    "rubbish",
    ["unknown", "::ffff:", "::ffff:999.1.1.1", "1.2.3.4:80", "[::1]", "%", ",", "\x00", "é" * 5000],
)
def test_rubbish_is_not_an_address_and_never_raises(rubbish: str) -> None:
    client_ip(_request(rubbish), trusted_proxy=True)
    client_ip(_request(host=rubbish), trusted_proxy=True)
    assert visitor_ip(_request(rubbish)) is None
