"""Session tokens.

A token is a signed statement that a particular account authenticated at a
particular moment, named by an identifier so it can be revoked individually. Three
claims are therefore mandatory rather than conventional — subject, identifier, and
issue time — and a token missing any of them is refused. The inherited system
tolerated missing identifiers and then had to special-case them during back-channel
logout, which is the shape of a rule that was not a rule.

The algorithm is pinned on the verifying side. A verifier that trusts the header's
`alg` accepts `none`, which is the oldest JWT attack there is.

Revocation is not decided here: this module answers "is this token well-formed,
signed, and unexpired". Whether it has been revoked is a question for the store in
``simqx.platform.identity``, which owns the durable answer.
"""

import datetime as dt
import re
import secrets
import uuid
from typing import Final

import jwt
import msgspec

from simqx.core.errors import AuthenticationRequiredError, ValidationFailedError

ALGORITHM: Final = 'HS256'
LIFETIME_PATTERN: Final = re.compile(r'^(\d+)(s|m|h|d|w)$')
_UNITS: Final = {'s': 'seconds', 'm': 'minutes', 'h': 'hours', 'd': 'days', 'w': 'weeks'}
#: Values meaning "no expiry". Kept explicit so an empty or malformed setting is an
#: error rather than an accidental eternal session.
NEVER_EXPIRES: Final = frozenset({'-1', '0'})


class TokenClaims(msgspec.Struct, frozen=True):
    """The verified contents of a token."""

    account_id: uuid.UUID
    token_id: str
    issued_at: dt.datetime
    expires_at: dt.datetime | None


def parse_lifetime(spec: str) -> dt.timedelta | None:
    """Parse a lifetime setting, or refuse it.

    Refusal happens where the setting is saved, so an administrator learns about a
    typo immediately rather than discovering later that sessions never expire.
    """
    value = (spec or '').strip()
    if value in NEVER_EXPIRES:
        return None

    match = LIFETIME_PATTERN.match(value)
    if match is None:
        raise ValidationFailedError(
            f'Invalid session lifetime {spec!r}: expected a count and a unit such as "30m", "12h" or "7d", '
            'or "-1" for no expiry.'
        )

    amount, unit = match.groups()
    return dt.timedelta(**{_UNITS[unit]: int(amount)})


class TokenService:
    """Issues and verifies session tokens.

    Deliberately usable outside the HTTP dependency chain: the realtime gateway
    resolves a raw token during a WebSocket handshake, and it must apply exactly
    these rules rather than a second, similar implementation.
    """

    def __init__(self, *, secret_key: str, lifetime: str) -> None:
        self._secret = secret_key
        self._lifetime = parse_lifetime(lifetime)

    @property
    def lifetime(self) -> dt.timedelta | None:
        return self._lifetime

    def issue(self, account_id: uuid.UUID, *, issued_at: dt.datetime | None = None) -> str:
        issued = issued_at or dt.datetime.now(dt.UTC)
        claims: dict[str, object] = {
            'sub': str(account_id),
            # Random rather than derived: a predictable identifier would let anyone
            # revoke anyone else's session by guessing it.
            'jti': secrets.token_urlsafe(24),
            # Sub-second, deliberately. Account-level revocation refuses every token
            # issued at or before an instant, and truncating to whole seconds made
            # that comparison wrong in both directions: a token issued just after a
            # revocation was refused (so changing a role locked the account out of
            # its very next sign-in), while a token issued a fraction of a second
            # before one survived. NumericDate permits a fraction, and we are the
            # only verifier.
            'iat': issued.timestamp(),
        }
        if self._lifetime is not None:
            claims['exp'] = int((issued + self._lifetime).timestamp())

        return jwt.encode(claims, self._secret, algorithm=ALGORITHM)

    def decode(self, token: str) -> TokenClaims:
        """Verify a token and return its claims, or raise.

        Every failure — malformed, unsigned, wrongly signed, expired, incomplete —
        becomes the same authentication error. Distinguishing them for the caller
        would tell an attacker which part of a forgery to fix next.
        """
        try:
            payload = jwt.decode(
                token,
                self._secret,
                # Pinned, not read from the token's own header.
                algorithms=[ALGORITHM],
                options={'require': ['sub', 'jti', 'iat']},
            )
        except jwt.PyJWTError as exc:
            raise AuthenticationRequiredError() from exc

        try:
            account_id = uuid.UUID(str(payload['sub']))
        except (ValueError, KeyError) as exc:
            raise AuthenticationRequiredError() from exc

        expires_at = dt.datetime.fromtimestamp(payload['exp'], dt.UTC) if payload.get('exp') is not None else None

        return TokenClaims(
            account_id=account_id,
            token_id=str(payload['jti']),
            issued_at=dt.datetime.fromtimestamp(payload['iat'], dt.UTC),
            expires_at=expires_at,
        )


__all__ = ['ALGORITHM', 'LIFETIME_PATTERN', 'NEVER_EXPIRES', 'TokenClaims', 'TokenService', 'parse_lifetime']
