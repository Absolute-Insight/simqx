"""Password hashing and verification.

Two properties here are security controls rather than conveniences, and both are
tested for that reason: verification takes the same work whether or not the account
exists, and hashing never runs on the event loop.
"""

import asyncio

import pytest

from simqx.core.errors import ValidationFailedError
from simqx.core.security import passwords


async def test_hash_and_verify_round_trip() -> None:
    stored = await passwords.hash_password('correct horse battery staple')

    assert await passwords.verify_password('correct horse battery staple', stored) is True
    assert await passwords.verify_password('wrong password entirely', stored) is False


async def test_hashes_are_salted() -> None:
    """The same password twice must not produce the same hash.

    Identical hashes would tell anyone with read access which accounts share a
    password.
    """
    first = await passwords.hash_password('same password')
    second = await passwords.hash_password('same password')

    assert first != second
    assert await passwords.verify_password('same password', first)
    assert await passwords.verify_password('same password', second)


async def test_hashes_are_argon2id() -> None:
    stored = await passwords.hash_password('whatever')

    assert stored.startswith('$argon2id$')


async def test_verify_against_a_missing_account_still_does_the_work() -> None:
    """CWE-208: response timing must not reveal whether an account exists.

    A sign-in path that skips verification when it finds no account answers faster
    for unknown addresses, which turns the login form into an account-enumeration
    oracle. `verify_password(None)` runs against a pre-computed placeholder instead.
    """
    calls: list[tuple[str, str]] = []
    original = passwords._verify_sync

    def recording(password: str, stored: str) -> bool:
        calls.append((password, stored))
        return original(password, stored)

    passwords._verify_sync = recording  # type: ignore[assignment]
    try:
        result = await passwords.verify_password('anything', None)
    finally:
        passwords._verify_sync = original  # type: ignore[assignment]

    assert result is False
    assert len(calls) == 1, 'verification must run even with no stored hash'
    assert calls[0][1] == passwords.PLACEHOLDER_HASH


async def test_hashing_runs_off_the_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    """ENGINEERING.md §4: no blocking call on the event loop.

    Argon2 is deliberately expensive — tens of milliseconds — so hashing inline
    would stall every other request on the worker for the duration of each sign-in.
    """
    delegated: list[str] = []
    original = asyncio.to_thread

    async def recording(func, /, *args, **kwargs):
        delegated.append(getattr(func, '__name__', repr(func)))
        return await original(func, *args, **kwargs)

    monkeypatch.setattr(asyncio, 'to_thread', recording)

    await passwords.hash_password('some password')
    await passwords.verify_password('some password', passwords.PLACEHOLDER_HASH)

    assert delegated == ['_hash_sync', '_verify_sync']


async def test_a_hash_from_an_unknown_scheme_is_rejected_not_crashed() -> None:
    """A row written by another system must fail closed, not raise.

    Verification returning False is a failed sign-in; an exception is a 500 that
    tells an attacker they found something unusual.
    """
    assert await passwords.verify_password('anything', '$unknown$scheme$data') is False
    assert await passwords.verify_password('anything', '') is False


@pytest.mark.parametrize('password', ['', 'short', 'seven77'])
def test_policy_rejects_passwords_below_the_minimum(password: str) -> None:
    with pytest.raises(ValidationFailedError, match='at least'):
        passwords.check_policy(password, min_length=8)


def test_policy_accepts_a_long_enough_password() -> None:
    passwords.check_policy('long enough to pass', min_length=8)


def test_policy_rejects_an_absurdly_long_password() -> None:
    """An unbounded password is a denial-of-service vector: the cost is ours.

    Argon2 has no 72-byte truncation quirk to work around, but hashing a megabyte
    still costs a thread for as long as it takes.
    """
    with pytest.raises(ValidationFailedError, match='at most'):
        passwords.check_policy('x' * (passwords.MAX_PASSWORD_LENGTH + 1), min_length=8)


def test_policy_can_require_a_pattern() -> None:
    with pytest.raises(ValidationFailedError, match='requirements'):
        passwords.check_policy('alllowercase', min_length=8, pattern=r'(?=.*[A-Z])(?=.*\d)')

    passwords.check_policy('HasUpper1', min_length=8, pattern=r'(?=.*[A-Z])(?=.*\d)')


def test_an_unusable_policy_pattern_is_reported_as_configuration() -> None:
    """A broken pattern must name itself as configuration, not reject the password.

    Otherwise every user is told their password is wrong and no one is told why.
    """
    with pytest.raises(ValidationFailedError, match='policy pattern'):
        passwords.check_policy('anything at all', min_length=8, pattern='([')
