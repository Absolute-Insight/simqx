"""Session tokens: issuing, verifying, and revoking.

The verification tests are deliberately adversarial. A token service that only
proves the happy path is a token service that accepts `alg: none`.
"""

import datetime as dt
import uuid

import jwt
import pytest

from simqx.core.errors import AuthenticationRequiredError, ValidationFailedError
from simqx.core.security.tokens import (
    ALGORITHM,
    TokenService,
    parse_lifetime,
)

SECRET = 'a' * 40


@pytest.fixture
def service() -> TokenService:
    return TokenService(secret_key=SECRET, lifetime='7d')


@pytest.mark.parametrize(
    ('spec', 'expected'),
    [
        ('30s', dt.timedelta(seconds=30)),
        ('15m', dt.timedelta(minutes=15)),
        ('12h', dt.timedelta(hours=12)),
        ('7d', dt.timedelta(days=7)),
        ('2w', dt.timedelta(weeks=2)),
        ('-1', None),
        ('0', None),
    ],
)
def test_lifetime_grammar(spec: str, expected: dt.timedelta | None) -> None:
    assert parse_lifetime(spec) == expected


@pytest.mark.parametrize('spec', ['', 'soon', '7', '7y', 'd7', '-5m', '1.5h'])
def test_invalid_lifetime_is_rejected_at_parse_time(spec: str) -> None:
    """Refuse the setting when it is saved, not when a token is issued.

    The inherited system accepted whatever string an administrator typed and only
    discovered the problem later; a rejected save is a corrected typo.
    """
    with pytest.raises(ValidationFailedError, match='lifetime'):
        parse_lifetime(spec)


def test_issued_token_carries_subject_token_id_and_issued_at(service: TokenService) -> None:
    account_id = uuid.uuid7()

    token = service.issue(account_id)
    claims = service.decode(token)

    assert claims.account_id == account_id
    assert claims.token_id
    assert claims.issued_at <= dt.datetime.now(dt.UTC)
    assert claims.expires_at is not None


def test_each_token_has_its_own_identifier(service: TokenService) -> None:
    """Revocation is per token, so two sessions must be distinguishable.

    Without a distinct identifier, signing out of one device signs out of all of
    them — or none.
    """
    account_id = uuid.uuid7()

    first = service.decode(service.issue(account_id))
    second = service.decode(service.issue(account_id))

    assert first.token_id != second.token_id


def test_a_lifetime_of_minus_one_issues_a_token_without_expiry(service: TokenService) -> None:
    unbounded = TokenService(secret_key=SECRET, lifetime='-1')

    claims = unbounded.decode(unbounded.issue(uuid.uuid7()))

    assert claims.expires_at is None


def test_an_expired_token_is_refused(service: TokenService) -> None:
    short = TokenService(secret_key=SECRET, lifetime='30s')
    token = short.issue(uuid.uuid7(), issued_at=dt.datetime.now(dt.UTC) - dt.timedelta(minutes=5))

    with pytest.raises(AuthenticationRequiredError):
        short.decode(token)


def test_a_token_signed_with_another_key_is_refused(service: TokenService) -> None:
    other = TokenService(secret_key='b' * 40, lifetime='7d')
    token = other.issue(uuid.uuid7())

    with pytest.raises(AuthenticationRequiredError):
        service.decode(token)


def test_an_unsigned_token_is_refused(service: TokenService) -> None:
    """`alg: none` is the oldest JWT attack, and it works whenever a verifier
    trusts the header's algorithm instead of pinning its own."""
    forged = jwt.encode(
        {'sub': str(uuid.uuid7()), 'jti': 'forged', 'iat': int(dt.datetime.now(dt.UTC).timestamp())},
        key='',
        algorithm='none',
    )

    with pytest.raises(AuthenticationRequiredError):
        service.decode(forged)


def test_a_tampered_payload_is_refused(service: TokenService) -> None:
    token = service.issue(uuid.uuid7())
    header, payload, signature = token.split('.')
    tampered = f'{header}.{payload[:-4]}AAAA.{signature}'

    with pytest.raises(AuthenticationRequiredError):
        service.decode(tampered)


def test_a_token_without_a_subject_is_refused(service: TokenService) -> None:
    malformed = jwt.encode({'jti': 'x', 'iat': 1}, key=SECRET, algorithm=ALGORITHM)

    with pytest.raises(AuthenticationRequiredError):
        service.decode(malformed)


def test_a_token_without_an_identifier_is_refused(service: TokenService) -> None:
    """A token that cannot be named cannot be revoked, so it is not acceptable.

    The inherited system tolerated missing identifiers and had to special-case them
    during back-channel logout.
    """
    malformed = jwt.encode({'sub': str(uuid.uuid7()), 'iat': 1}, key=SECRET, algorithm=ALGORITHM)

    with pytest.raises(AuthenticationRequiredError):
        service.decode(malformed)


def test_a_token_without_an_issued_at_is_refused(service: TokenService) -> None:
    """Revoke-before-timestamp comparisons need an issue time to compare against."""
    malformed = jwt.encode({'sub': str(uuid.uuid7()), 'jti': 'x'}, key=SECRET, algorithm=ALGORITHM)

    with pytest.raises(AuthenticationRequiredError):
        service.decode(malformed)


def test_garbage_is_refused_as_authentication_not_as_a_crash(service: TokenService) -> None:
    for value in ['', 'not.a.token', 'Bearer something', '...']:
        with pytest.raises(AuthenticationRequiredError):
            service.decode(value)
