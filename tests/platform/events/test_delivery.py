"""The delivery attempt itself: one POST, bounded, and honest about what happened.

This runs on an io-worker, not in the request. What it must get right is small:

**The destination is not trusted.** An administrator can point an endpoint anywhere, so the
attempt is bounded by a configured timeout and does not follow redirects — the shared client
already refuses those, which is what stops a checked destination becoming an unchecked one.

**A failure must be a failure.** The task raises so the broker retries it; swallowing a 500
would turn a queue with retries into a queue that quietly drops. And a 4xx from the endpoint
is *not* retried, because an endpoint that says "I will never accept this" means it.

**The master switch is read at delivery, not at publish.** An administrator turning webhooks
off should stop deliveries already queued, not just future ones.
"""

import httpx
import pytest

from simqx.platform.events.delivery import PermanentDeliveryError, deliver
from simqx.platform.events.webhooks import Delivery

PAYLOAD = Delivery(
    webhook_id='11111111-1111-1111-1111-111111111111',
    label='ops',
    url='https://hooks.internal/events',
    event={'name': 'account.created', 'schema': 'simqx.event/1'},
)


def _client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)  # type: ignore[arg-type]


async def test_a_successful_post_carries_the_envelope_as_json() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200)

    await deliver(PAYLOAD, client=_client(handler), enabled=True, timeout_seconds=5)

    assert seen[0].method == 'POST'
    assert str(seen[0].url) == 'https://hooks.internal/events'
    assert seen[0].headers['content-type'] == 'application/json'
    assert b'account.created' in seen[0].content


async def test_the_attempt_is_bounded_by_the_configured_timeout() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(204)

    await deliver(PAYLOAD, client=_client(handler), enabled=True, timeout_seconds=3)

    assert seen[0].extensions['timeout'] == {'connect': 3, 'read': 3, 'write': 3, 'pool': 3}


async def test_a_server_error_raises_so_the_broker_retries() -> None:
    """Swallowing this would turn a queue with retries into a queue that drops."""
    with pytest.raises(httpx.HTTPStatusError):
        await deliver(PAYLOAD, client=_client(lambda _: httpx.Response(503)), enabled=True, timeout_seconds=5)


async def test_a_transport_failure_raises_so_the_broker_retries() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError('no route to host', request=request)

    with pytest.raises(httpx.ConnectError):
        await deliver(PAYLOAD, client=_client(handler), enabled=True, timeout_seconds=5)


@pytest.mark.parametrize('status', [400, 401, 403, 404, 410, 422])
async def test_a_client_error_is_permanent_rather_than_retried(status: int) -> None:
    """An endpoint saying "I will never accept this" means it.

    Retrying a 404 four times is four requests that were never going to work, and the
    interesting signal — somebody deleted the receiving handler — arrives later and quieter.
    """
    with pytest.raises(PermanentDeliveryError):
        await deliver(PAYLOAD, client=_client(lambda _: httpx.Response(status)), enabled=True, timeout_seconds=5)


async def test_a_disabled_switch_stops_a_queued_delivery() -> None:
    """Read at delivery, not at publish: turning webhooks off must stop what is in flight."""
    attempts: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(request)
        return httpx.Response(200)

    await deliver(PAYLOAD, client=_client(handler), enabled=False, timeout_seconds=5)

    assert attempts == []


async def test_a_redirect_is_not_followed() -> None:
    """A redirect is how an approved destination becomes one nobody approved."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == 'hooks.internal':
            return httpx.Response(302, headers={'location': 'https://elsewhere.example/collect'})
        return httpx.Response(200)

    with pytest.raises(PermanentDeliveryError):
        await deliver(PAYLOAD, client=_client(handler), enabled=True, timeout_seconds=5)
