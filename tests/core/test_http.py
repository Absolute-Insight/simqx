"""One HTTP client per process, with the defaults that make it safe to share.

P0 §4 asks for exactly one async HTTP client. P1 did not build it — the OIDC
service constructed its own per call — so every outbound feature P2 adds would
otherwise arrive with its own timeout policy and its own connection pool.

Two defaults are load-bearing rather than tidy. Redirects are not followed,
because a redirect is how a checked destination becomes an unchecked one: the
endpoint classifier vets the URL it is given, and an automatic hop moves the
request somewhere nobody vetted. And every request has a timeout, because a
hung upstream with no deadline is an outage that spreads.
"""

import httpx

from simqx.core.http import CONNECT_TIMEOUT, READ_TIMEOUT, create_http_client


def test_redirects_are_not_followed() -> None:
    """An automatic hop leaves the destination the classifier approved."""
    client = create_http_client()

    assert client.follow_redirects is False


def test_every_request_carries_a_deadline() -> None:
    client = create_http_client()

    assert client.timeout.connect == CONNECT_TIMEOUT
    assert client.timeout.read == READ_TIMEOUT
    assert client.timeout.write is not None
    assert client.timeout.pool is not None


def test_the_client_is_reusable_rather_than_per_call() -> None:
    """The point of the shared client is the pool; a closed one is a bug elsewhere."""
    client = create_http_client()

    assert isinstance(client, httpx.AsyncClient)
    assert client.is_closed is False


async def test_closing_is_idempotent() -> None:
    """Shutdown paths overlap, and a second close must not raise."""
    client = create_http_client()

    await client.aclose()
    await client.aclose()

    assert client.is_closed is True
