"""Is this endpoint provably local? The corpus that decides it.

This classifier is what makes force-local OCR and force-local embeddings mean
anything: the policy is enforced *by destination*, so an engine is allowed only
when every address its endpoint resolves to is outside global address space. Two
properties matter more than tidiness.

**It fails closed.** A parse failure, a resolution failure, a disagreement between
parsers, or an unconfigured endpoint all mean *not local*. "Cannot prove locality"
and "is not local" are the same answer, because the alternative is a document
leaving the country on the strength of a hostname nobody could resolve.

**It classifies the host that will actually be dialled**, not the one a reader
would guess. `http://127.0.0.1\\@evil.example/` looks local to a naive check and
dials `evil.example`; every parser here agrees on `evil.example`, so that is what
gets classified and refused.

Tests inject their own resolver: real DNS in a test suite is a flake, and the
interesting cases (a single-label name delegated to a public address, a name with
one private and one public record) are not reproducible against the internet.
"""

import asyncio
import datetime as dt
from collections.abc import Sequence

import pytest

from simqx.core.security.netloc import CACHE_TTL, Classifier


def _classifier(records: dict[str, Sequence[str]] | None = None, *, calls: list[str] | None = None) -> Classifier:
    table = records or {}

    def resolve(host: str) -> list[str]:
        if calls is not None:
            calls.append(host)
        if host not in table:
            raise OSError(f'name or service not known: {host}')
        return list(table[host])

    return Classifier(resolve=resolve)


# -- literals ------------------------------------------------------------------


@pytest.mark.parametrize(
    'url',
    [
        'http://127.0.0.1:11434/api',
        'http://10.0.0.5/',
        'https://192.168.1.10:8443/',
        'http://172.16.0.1/',
        'http://[::1]:8080/',
        'http://[fd00::1]/',
    ],
)
async def test_a_private_literal_is_local(url: str) -> None:
    verdict = await _classifier().classify(url)

    assert verdict.is_local is True


@pytest.mark.parametrize('url', ['http://8.8.8.8/', 'https://1.1.1.1/', 'http://[2606:4700::1111]/'])
async def test_a_global_literal_is_not_local(url: str) -> None:
    verdict = await _classifier().classify(url)

    assert verdict.is_local is False


async def test_an_ipv4_mapped_loopback_is_local() -> None:
    """`::ffff:127.0.0.1` is the loopback wearing an IPv6 hat."""
    assert (await _classifier().classify('http://[::ffff:127.0.0.1]/')).is_local is True


async def test_an_ipv4_mapped_public_address_is_not_local() -> None:
    assert (await _classifier().classify('http://[::ffff:8.8.8.8]/')).is_local is False


async def test_a_6to4_address_embedding_loopback_is_local() -> None:
    assert (await _classifier().classify('http://[2002:7f00:0001::]/')).is_local is True


async def test_a_6to4_address_embedding_a_public_address_is_not_local() -> None:
    """The case that makes unwrapping mandatory rather than thorough.

    Python reports `2002:0808:0808::` as private and not global — the 6to4 prefix
    sits in its private list — while the address embeds 8.8.8.8 and is routed to a
    6to4 relay to get there. Checking only the outer address would call a public
    resolver "local" and hand it the document.
    """
    verdict = await _classifier().classify('http://[2002:0808:0808::]/')

    assert verdict.is_local is False


async def test_a_teredo_address_embedding_a_public_address_is_not_local() -> None:
    """Same shape as 6to4: the outer prefix is private, the destination is not."""
    verdict = await _classifier().classify('http://[2001:0:4136:e378:8000:63bf:fefe:fefe]/')

    assert verdict.is_local is False


async def test_multicast_and_unspecified_addresses_are_refused() -> None:
    """Not global, but not an endpoint either — refuse rather than call it local."""
    assert (await _classifier().classify('http://224.0.0.1/')).is_local is False
    assert (await _classifier().classify('http://0.0.0.0/')).is_local is False


# -- parser disagreement and malformed input -----------------------------------


async def test_whitespace_in_the_authority_is_refused() -> None:
    """A real differential: `urlsplit` keeps the space, httpx escapes it to `%20`.

    Two parsers reading one URL two ways is the signal; which of them is right does
    not matter, because a URL nobody agrees about must not be dialled.
    """
    verdict = await _classifier({'127.0.0.1': ['127.0.0.1']}).classify('http://127.0.0.1 /')

    assert verdict.is_local is False


async def test_a_leading_tab_is_refused() -> None:
    """`urlsplit` strips it and resolves to loopback; httpx refuses the URL."""
    assert (await _classifier().classify('http://\t127.0.0.1/')).is_local is False


async def test_percent_encoded_dots_are_refused() -> None:
    """`127%2e0%2e0%2e1` is not a literal until something decodes it — so refuse."""
    assert (await _classifier().classify('http://127%2e0%2e0%2e1/')).is_local is False


async def test_a_nul_truncation_attempt_is_refused() -> None:
    assert (await _classifier().classify('http://127.0.0.1%00.evil.example/')).is_local is False


async def test_a_backslash_authority_is_classified_by_the_host_actually_dialled() -> None:
    """The trick that fools a naive check: it reads 127.0.0.1, the client dials evil.

    All three parsers agree the host is `evil.example`, which resolves globally and
    is refused. The check works precisely because it classifies the dialled host.

    The corpus uses genuinely routable addresses throughout: the RFC 5737
    documentation ranges are not global in the standard library's model, so
    `203.0.113.1` would have tested the wrong thing while looking public.
    """
    verdict = await _classifier({'evil.example': ['93.184.216.34']}).classify('http://127.0.0.1\\@evil.example/')

    assert verdict.is_local is False
    assert verdict.host == 'evil.example'


async def test_credentials_do_not_disguise_the_host() -> None:
    verdict = await _classifier({'evil.example': ['93.184.216.34']}).classify('http://127.0.0.1@evil.example/')

    assert verdict.is_local is False
    assert verdict.host == 'evil.example'


@pytest.mark.parametrize('url', ['http://[::1', 'http:///nohost', 'not a url at all', '', 'http://', 'ftp://'])
async def test_unusable_input_is_refused(url: str) -> None:
    assert (await _classifier().classify(url)).is_local is False


async def test_an_unconfigured_endpoint_cannot_prove_locality() -> None:
    """`None` is the case that matters: an engine with no endpoint configured.

    The requirement is explicit — an unconfigured endpoint cannot be shown to be
    local, so it is refused rather than assumed to be a loopback default.
    """
    verdict = await _classifier().classify(None)

    assert verdict.is_local is False
    assert 'not configured' in verdict.reason


# -- resolution ----------------------------------------------------------------


async def test_a_hostname_resolving_only_to_private_addresses_is_local() -> None:
    """A private-network FQDN is the normal case this must not break."""
    verdict = await _classifier({'ollama.internal.corp': ['10.1.2.3', '10.1.2.4']}).classify(
        'http://ollama.internal.corp:11434/'
    )

    assert verdict.is_local is True


async def test_a_single_label_name_delegated_publicly_is_not_local() -> None:
    """`http://ai/` looks like a LAN name and can resolve to the public internet."""
    verdict = await _classifier({'ai': ['93.184.216.34']}).classify('http://ai/')

    assert verdict.is_local is False


async def test_one_public_record_among_private_ones_refuses_the_host() -> None:
    """All addresses, not any: a split-horizon name that also answers publicly is
    a document leaving on whichever record the client happens to pick.
    """
    verdict = await _classifier({'mixed.example': ['10.0.0.1', '8.8.8.8']}).classify('http://mixed.example/')

    assert verdict.is_local is False


async def test_a_name_that_does_not_resolve_is_refused() -> None:
    assert (await _classifier().classify('http://nowhere.invalid/')).is_local is False


async def test_a_name_resolving_to_nothing_is_refused() -> None:
    """An empty answer is not a local answer."""
    assert (await _classifier({'empty.example': []}).classify('http://empty.example/')).is_local is False


async def test_a_hex_literal_resolving_to_loopback_is_local() -> None:
    """`0x7f000001` is not a valid literal, so it is treated as a name and resolved.

    Resolution is what classifies it, which is the point of the rule: the same path
    catches `0x08080808`, where the answer is global.
    """
    verdict = await _classifier({'0x7f000001': ['127.0.0.1']}).classify('http://0x7f000001/')

    assert verdict.is_local is True


async def test_a_dotless_decimal_resolving_globally_is_not_local() -> None:
    verdict = await _classifier({'134744072': ['8.8.8.8']}).classify('http://134744072/')

    assert verdict.is_local is False


# -- caching and the event loop ------------------------------------------------


async def test_a_verdict_is_cached_per_host() -> None:
    calls: list[str] = []
    classifier = _classifier({'host.internal': ['10.0.0.1']}, calls=calls)

    for _ in range(3):
        assert (await classifier.classify('http://host.internal/')).is_local is True

    assert calls == ['host.internal']


async def test_two_urls_on_one_host_share_the_verdict() -> None:
    calls: list[str] = []
    classifier = _classifier({'host.internal': ['10.0.0.1']}, calls=calls)

    await classifier.classify('http://host.internal/embeddings')
    await classifier.classify('http://host.internal:8080/ocr')

    assert calls == ['host.internal']


async def test_a_verdict_expires_so_it_cannot_outlive_a_dns_change() -> None:
    """A stale "local" verdict is the dangerous direction, so the TTL is short."""
    calls: list[str] = []
    now = dt.datetime(2026, 8, 4, 12, 0, tzinfo=dt.UTC)
    table = {'host.internal': ['10.0.0.1']}

    def resolve(host: str) -> list[str]:
        calls.append(host)
        return list(table[host])

    classifier = Classifier(resolve=resolve, clock=lambda: now)

    assert (await classifier.classify('http://host.internal/')).is_local is True

    now = now + CACHE_TTL + dt.timedelta(seconds=1)
    table['host.internal'] = ['8.8.8.8']

    assert (await classifier.classify('http://host.internal/')).is_local is False
    assert calls == ['host.internal', 'host.internal']


async def test_resolution_does_not_run_on_the_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    """`getaddrinfo` blocks, and §4 forbids blocking the loop.

    Asserted by observing the dispatch rather than by timing, which would be a
    flake: the classifier must hand the call to a thread, whatever it resolves to.
    """
    dispatched: list[object] = []
    real_to_thread = asyncio.to_thread

    async def spy(fn: object, /, *args: object, **kwargs: object) -> object:
        dispatched.append(fn)
        return await real_to_thread(fn, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(asyncio, 'to_thread', spy)

    await _classifier({'host.internal': ['10.0.0.1']}).classify('http://host.internal/')

    assert dispatched, 'resolution was not dispatched to a thread'


async def test_the_default_resolver_uses_dns() -> None:
    """The injected resolver is a test seam, not the product's behaviour.

    Localhost is the one name safe to resolve in a sandbox with no network, and it
    proves the wiring end to end: real resolution, real classification, no stub.
    """
    verdict = await Classifier().classify('http://localhost/')

    assert verdict.is_local is True
