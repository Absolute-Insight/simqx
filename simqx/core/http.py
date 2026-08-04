"""The one outbound HTTP client, per P0 §4.

Every outbound call in the product shares this pool: OIDC discovery and JWKS,
webhook delivery, provider requests in P3, document fetching in P5. One client
means one timeout policy, one place to add instrumentation, and connection reuse
that a per-call client throws away.

Two defaults are decisions, not conveniences:

**Redirects are not followed.** The endpoint classifier vets the URL a caller
passes; a redirect is precisely how a vetted destination becomes an unvetted one,
and following one silently would undo the check. Callers that legitimately need
to follow a hop re-classify the new location and issue a second request.

**Every request has a deadline.** An upstream that accepts a connection and never
answers is an outage that spreads through a worker pool; the read timeout is the
thing that stops it.

The client is created per container rather than per module, so nothing here is a
process-wide singleton (§4) and tests build their own.
"""

from typing import Final

import httpx

#: Long enough for a TLS handshake over a slow link, short enough that an
#: unreachable host fails while the caller still cares.
CONNECT_TIMEOUT: Final = 5.0

#: The ceiling on a single response. Deliberately below the redaction budget's
#: ~8 s so an external call cannot be the reason a fail-closed check times out.
READ_TIMEOUT: Final = 6.0

WRITE_TIMEOUT: Final = 6.0

#: Waiting for a free connection. A caller queued longer than this is better off
#: failing than adding to a backlog nobody is draining.
POOL_TIMEOUT: Final = 3.0

MAX_CONNECTIONS: Final = 100
MAX_KEEPALIVE_CONNECTIONS: Final = 20


def create_http_client() -> httpx.AsyncClient:
    """Build the process client. Closed by `Container.stop`."""
    return httpx.AsyncClient(
        timeout=httpx.Timeout(
            connect=CONNECT_TIMEOUT,
            read=READ_TIMEOUT,
            write=WRITE_TIMEOUT,
            pool=POOL_TIMEOUT,
        ),
        limits=httpx.Limits(
            max_connections=MAX_CONNECTIONS,
            max_keepalive_connections=MAX_KEEPALIVE_CONNECTIONS,
        ),
        follow_redirects=False,
    )


__all__ = [
    'CONNECT_TIMEOUT',
    'MAX_CONNECTIONS',
    'MAX_KEEPALIVE_CONNECTIONS',
    'POOL_TIMEOUT',
    'READ_TIMEOUT',
    'WRITE_TIMEOUT',
    'create_http_client',
]
