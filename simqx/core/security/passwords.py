"""Password hashing, verification, and policy.

argon2id only. There is no second scheme and no legacy verifier, which is the one
advantage of starting from nothing: no bcrypt path, no per-hash algorithm sniffing,
no 72-byte truncation quirk to work around.

Two properties are security controls rather than implementation details:

**Verification costs the same whether the account exists or not.** A sign-in that
skips hashing when it finds no account answers faster for unknown addresses, turning
the login form into an account-enumeration oracle (CWE-208). Passing ``None`` as the
stored hash verifies against a pre-computed placeholder instead of returning early.

**Hashing never runs on the event loop.** Argon2 is deliberately expensive, so
hashing inline would stall every other request on the worker for the duration of
each sign-in.
"""

import asyncio
import re
from typing import Final

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from simqx.core.errors import ValidationFailedError

MIN_PASSWORD_LENGTH: Final = 12
#: An upper bound exists because the cost of hashing is ours, not the caller's.
MAX_PASSWORD_LENGTH: Final = 1024

_hasher: Final = PasswordHasher()

#: A real hash of a value nothing can match, used to spend the same work on a
#: sign-in for an account that does not exist. Computed once at import.
PLACEHOLDER_HASH: Final = _hasher.hash('placeholder for absent credentials')


def _hash_sync(password: str) -> str:
    return _hasher.hash(password)


def _verify_sync(password: str, stored: str) -> bool:
    try:
        return _hasher.verify(stored, password)
    except VerifyMismatchError, InvalidHashError:
        # A wrong password and a hash from some other system are both simply a
        # failed sign-in. Raising would turn the latter into a 500 that tells an
        # attacker they found something unusual.
        return False


async def hash_password(password: str) -> str:
    return await asyncio.to_thread(_hash_sync, password)


async def verify_password(password: str, stored: str | None) -> bool:
    """Verify a password, spending the same work when there is nothing to verify.

    ``stored=None`` means no account or no credential; the placeholder keeps the
    timing indistinguishable from a wrong password.
    """
    return await asyncio.to_thread(_verify_sync, password, stored or PLACEHOLDER_HASH)


def check_policy(password: str, *, min_length: int = MIN_PASSWORD_LENGTH, pattern: str | None = None) -> None:
    """Raise if the password fails the deployment's policy.

    Separate from hashing so a caller can validate before doing expensive work, and
    so the policy is one place rather than one per call site.
    """
    if len(password) < min_length:
        raise ValidationFailedError(f'Password must be at least {min_length} characters.')
    if len(password) > MAX_PASSWORD_LENGTH:
        raise ValidationFailedError(f'Password must be at most {MAX_PASSWORD_LENGTH} characters.')

    if not pattern:
        return

    try:
        compiled = re.compile(pattern)
    except re.error as exc:
        # Configuration is broken, and saying so is the whole point: the alternative
        # tells every user their password is wrong and nobody why.
        raise ValidationFailedError(f'The configured password policy pattern is invalid: {exc}') from exc

    if not compiled.search(password):
        raise ValidationFailedError('Password does not meet the configured complexity requirements.')


__all__ = [
    'MAX_PASSWORD_LENGTH',
    'MIN_PASSWORD_LENGTH',
    'PLACEHOLDER_HASH',
    'check_policy',
    'hash_password',
    'verify_password',
]
