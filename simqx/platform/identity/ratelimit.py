"""Sign-in rate limiting, in two independent dimensions.

Both dimensions are always recorded, and neither short-circuits the other. That is
the whole design: if reaching the per-email budget stopped the attempt from counting
against the address, an attacker could keep the address budget cold by spreading
attempts across many email addresses, and vice versa.

The two budgets are sized for different attacks. Per email is tight, because ten
attempts on one account in fifteen minutes is already a brute-force attempt. Per
address is loose, because an office behind one address must not lock itself out —
but password spraying across hundreds of accounts still trips it.
"""

import datetime as dt
from collections import deque
from collections.abc import Callable
from typing import Final, Protocol

from simqx.core.errors import RateLimitedError

#: Addresses that are never limited. Loopback is how tests and health checks arrive,
#: and limiting it would make a busy test suite flaky rather than secure.
EXEMPT_ADDRESSES: Final = frozenset({'127.0.0.1', '::1', 'testclient'})


class AttemptCounter(Protocol):
    """Where attempts are counted. P2 supplies a Valkey-backed implementation."""

    def record(self, bucket: str, at: dt.datetime, window: dt.timedelta) -> int:
        """Record an attempt and return how many fall inside the window."""
        ...

    def reset(self, bucket: str) -> None: ...


class InMemoryAttemptCounter:
    """Per-process counting.

    Correct for a single worker and a reasonable degradation for several: each worker
    enforces its own share of the budget, so the effective limit is looser than
    configured but never absent. P2's Valkey counter makes it exact.
    """

    def __init__(self) -> None:
        self._buckets: dict[str, deque[dt.datetime]] = {}

    def record(self, bucket: str, at: dt.datetime, window: dt.timedelta) -> int:
        attempts = self._buckets.setdefault(bucket, deque())
        attempts.append(at)
        cutoff = at - window
        while attempts and attempts[0] < cutoff:
            attempts.popleft()
        return len(attempts)

    def reset(self, bucket: str) -> None:
        self._buckets.pop(bucket, None)


class SigninRateLimiter:
    def __init__(
        self,
        counter: AttemptCounter | None = None,
        *,
        clock: Callable[[], dt.datetime] | None = None,
    ) -> None:
        self._counter = counter or InMemoryAttemptCounter()
        self._now = clock or (lambda: dt.datetime.now(dt.UTC))

    def check(
        self,
        *,
        email: str,
        address: str | None,
        email_limit: int,
        address_limit: int,
        window_seconds: int,
    ) -> None:
        """Record this attempt in both dimensions, then refuse if either is over.

        Recording happens before any decision, deliberately — see the module note.
        """
        now = self._now()
        window = dt.timedelta(seconds=window_seconds)

        email_count = self._counter.record(f'email:{email.strip().lower()}', now, window)
        address_count = (
            self._counter.record(f'address:{address}', now, window)
            if address and address not in EXEMPT_ADDRESSES
            else 0
        )

        if email_count > email_limit or address_count > address_limit:
            # One error for both dimensions: telling the caller which budget they hit
            # tells them how to stay under the other.
            raise RateLimitedError(retry_after=window_seconds)

    def clear(self, *, email: str, address: str | None = None) -> None:
        """Forget an identity's attempts, called after a successful sign-in."""
        self._counter.reset(f'email:{email.strip().lower()}')
        if address:
            self._counter.reset(f'address:{address}')


__all__ = ['EXEMPT_ADDRESSES', 'AttemptCounter', 'InMemoryAttemptCounter', 'SigninRateLimiter']
