"""Whether an endpoint is provably local — the primitive the force-local locks stand on.

An administrator who turns on force-local OCR or force-local embeddings is saying
that document bytes must not leave the network. Enforcing that by *engine name* is
theatre: a self-hostable engine pointed at a vendor's cloud endpoint ships the
document anyway. So the policy is enforced by destination, and this module is what
decides destinations.

Three rules, in the order they bite:

**Agreement.** The host is extracted by several independent parsers, including the
one the HTTP client will use to build the request. If they do not all read the same
host, the URL is refused. `http://127.0.0.1 /` is a real example: `urlsplit` keeps
the trailing space, httpx escapes it. Which parser is right does not matter — a URL
two parsers read two ways must not be dialled.

**Embedded addresses count.** An IPv6 literal can carry an IPv4 address inside it.
`2002:0808:0808::` is reported by the standard library as private and not global,
because the 6to4 prefix is in its private list — while the address embeds 8.8.8.8
and is routed to a relay to reach it. So every address a literal denotes, outer and
embedded, must be non-global; one global address anywhere refuses the whole thing.

**Everything that is not proof is refusal.** No endpoint configured, a name that
does not resolve, an empty answer, one public record among private ones, a parse
failure: all not-local. "Cannot prove locality" is the same verdict as "is not
local", because the alternative is a document leaving on the strength of a lookup
that failed.

Verdicts are cached briefly and per host. Long enough to keep a per-call check
cheap, short enough that a stale "local" cannot outlive a DNS change by much — the
stale-local direction is the dangerous one. DNS-rebinding between the check and the
request is out of scope and documented as such: closing it needs the resolved
address pinned into the connection, which is a transport concern.

The cache and its lock live on the instance, not the module (§4), and resolution
runs in a thread because `getaddrinfo` blocks.
"""

import asyncio
import datetime as dt
import ipaddress
import socket
import threading
import urllib.parse
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final

import httpx

from simqx.core.logging import get_logger

logger = get_logger(__name__)

#: How long a verdict is trusted. Short deliberately: a stale "local" verdict
#: outliving a DNS change is the failure that costs data, not a repeated lookup.
CACHE_TTL: Final = dt.timedelta(seconds=60)

#: Characters that have no business in a host. Percent-encoding is the interesting
#: one: `127%2e0%2e0%2e1` is not a literal until something decodes it, and whether
#: anything does is exactly the sort of disagreement this module refuses to bet on.
FORBIDDEN_IN_HOST: Final = ('%', '\\', ' ', '\t', '\n', '\r', '\x00', '@')

type Resolver = Callable[[str], Sequence[str]]
type Clock = Callable[[], dt.datetime]


@dataclass(frozen=True, slots=True)
class Verdict:
    """A classification and the reason for it.

    The reason is not decoration: a refusal reaches an administrator as an error on
    an upload or an ingest, and "endpoint is not configured" and "host resolves to a
    public address" call for different fixes.
    """

    is_local: bool
    host: str | None
    reason: str


def _default_resolve(host: str) -> Sequence[str]:
    """Every address the host answers with, A and AAAA alike.

    Blocking, by nature. Callers reach it through a thread.
    """
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    # sockaddr[0] is the address for both families — AF_INET is (host, port) and AF_INET6
    # is (host, port, flowinfo, scope_id) — but the union types it `str | int`, so state it.
    return [str(info[4][0]) for info in infos]


def _hosts_from_parsers(url: str) -> tuple[set[str], str | None]:
    """Read the host with each parser. Returns the distinct answers, and one of them.

    A parser that raises contributes a distinct failure marker, so a URL that one
    parser accepts and another rejects can never look like agreement.
    """
    readings: set[str] = set()
    sample: str | None = None

    for parse in (
        lambda raw: urllib.parse.urlsplit(raw).hostname,
        lambda raw: httpx.URL(raw).host,
        lambda raw: httpx.Request('GET', raw).url.host,
    ):
        try:
            host = parse(url)
        except Exception as exc:
            readings.add(f'<{type(exc).__name__}>')
            continue

        if not host:
            readings.add('<empty>')
            continue

        host = host.strip('[]').lower()
        readings.add(host)
        sample = host

    return readings, sample


def _addresses_of(literal: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address] | None:
    """Every address a literal denotes: itself, plus anything embedded in it.

    `None` when the string is not a literal at all — the caller then treats it as a
    name and resolves it, which is how hex and dotless spellings get classified.
    """
    try:
        address = ipaddress.ip_address(literal)
    except ValueError:
        return None

    found: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [address]
    if isinstance(address, ipaddress.IPv6Address):
        for embedded in (address.ipv4_mapped, address.sixtofour):
            if embedded is not None:
                found.append(embedded)
        if address.teredo is not None:
            found.extend(address.teredo)

    return found


def _reject_reason(addresses: Sequence[ipaddress.IPv4Address | ipaddress.IPv6Address]) -> str | None:
    """Why these addresses are not a usable local destination, if they are not.

    Non-global is the test for locality. Multicast and the unspecified address pass
    that test while not being an endpoint at all, so they are refused first, before
    anything is allowed.

    The order of the remaining two checks matters. `::1` is *both* loopback and, in
    the standard library's model, reserved — the IPv6 loopback sits inside a reserved
    block — so a reserved-refusing rule placed first refuses the most legitimate
    local endpoint there is. Loopback, private and link-local are decided before
    reserved for exactly that reason.

    What falls through to the end is non-global space that is none of those, such as
    carrier-grade NAT: allowed, because the rule the requirement states is
    non-global, and narrowing it further would refuse real deployments.
    """
    if not addresses:
        return 'resolved to no address'

    for address in addresses:
        if address.is_global:
            return f'{address} is in global address space'
        if address.is_multicast or address.is_unspecified:
            return f'{address} is not a usable endpoint address'
        if address.is_loopback or address.is_private or address.is_link_local:
            continue
        if address.is_reserved:
            return f'{address} is not a usable endpoint address'

    return None


class Classifier:
    """Classifies endpoints, caching each host's verdict briefly."""

    def __init__(self, *, resolve: Resolver | None = None, clock: Clock | None = None) -> None:
        self._resolve = resolve or _default_resolve
        self._now = clock or (lambda: dt.datetime.now(dt.UTC))
        # A plain dict behind an explicit lock: the classification is idempotent, so
        # two callers racing the same host both resolving is a wasted lookup and not
        # a correctness problem — which is why there is no per-key lock here.
        self._cache: dict[str, tuple[Verdict, dt.datetime]] = {}
        self._lock = threading.Lock()

    async def classify(self, url: str | None) -> Verdict:
        """Whether the URL's destination is provably local."""
        if not url:
            return Verdict(is_local=False, host=None, reason='endpoint is not configured, so locality cannot be proven')

        readings, host = _hosts_from_parsers(url)
        if len(readings) != 1 or host is None:
            logger.warning('endpoint_parsers_disagree', readings=sorted(readings))
            return Verdict(is_local=False, host=None, reason=f'parsers disagree about the host: {sorted(readings)}')

        if any(character in host for character in FORBIDDEN_IN_HOST):
            return Verdict(is_local=False, host=host, reason='host contains characters that need decoding to read')

        literal = _addresses_of(host)
        if literal is not None:
            reason = _reject_reason(literal)
            return Verdict(is_local=reason is None, host=host, reason=reason or f'{host} is a private literal')

        return await self._classify_name(host)

    async def _classify_name(self, host: str) -> Verdict:
        cached = self._cached(host)
        if cached is not None:
            return cached

        try:
            answers = await asyncio.to_thread(self._resolve, host)
        except Exception as exc:
            # Refuse rather than fail: an unresolvable endpoint is a policy answer,
            # not a server error, and an upload must not 500 because DNS blinked.
            verdict = Verdict(is_local=False, host=host, reason=f'{host} did not resolve ({type(exc).__name__})')
            self._remember(host, verdict)
            return verdict

        addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
        for answer in answers:
            for address in _addresses_of(answer) or ():
                addresses.append(address)

        reason = _reject_reason(addresses)
        verdict = Verdict(
            is_local=reason is None,
            host=host,
            reason=reason or f'{host} resolves only within private address space',
        )
        self._remember(host, verdict)
        return verdict

    def _cached(self, host: str) -> Verdict | None:
        with self._lock:
            entry = self._cache.get(host)
            if entry is None:
                return None
            verdict, expires_at = entry
            if self._now() >= expires_at:
                del self._cache[host]
                return None
            return verdict

    def _remember(self, host: str, verdict: Verdict) -> None:
        with self._lock:
            self._cache[host] = (verdict, self._now() + CACHE_TTL)

    def forget(self) -> None:
        """Drop every verdict. For an administrator who has just fixed DNS."""
        with self._lock:
            self._cache.clear()


__all__ = ['CACHE_TTL', 'FORBIDDEN_IN_HOST', 'Classifier', 'Verdict']
