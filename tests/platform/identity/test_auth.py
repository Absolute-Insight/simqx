"""Signing in, signing out, revocation, and the authorisation ladder.

The sign-in tests are mostly about what the response does *not* reveal. A login form
is the most probed surface a deployment has, so the interesting assertions are that
an unknown address, a wrong password, a disabled account and a pending account are
indistinguishable from outside.
"""

import datetime as dt

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from simqx.core.config.keys import build_registry
from simqx.core.config.store import ConfigStore
from simqx.core.errors import (
    AuthenticationRequiredError,
    PermissionDeniedError,
    RateLimitedError,
)
from simqx.core.security import passwords
from simqx.core.security.tokens import TokenService
from simqx.platform.identity.models import Account, AccountState, Credential, Role, SubadminSection
from simqx.platform.identity.ratelimit import InMemoryAttemptCounter, SigninRateLimiter
from simqx.platform.identity.revocation import RevocationStore
from simqx.platform.identity.services.auth import (
    AuthService,
    granted_sections,
    require_active,
    require_section,
    require_sysadmin,
)

pytestmark = pytest.mark.postgres

SECRET = 's' * 40
PASSWORD = 'a properly long password'


@pytest.fixture
async def auth(engine: AsyncEngine, migrated: str) -> AuthService:
    from simqx.core.db import create_session_factory

    factory = create_session_factory(engine)
    return AuthService(
        factory,
        tokens=TokenService(secret_key=SECRET, lifetime='7d'),
        revocations=RevocationStore(factory),
        config=ConfigStore(factory, build_registry(), secret_key=SECRET),
        limiter=SigninRateLimiter(InMemoryAttemptCounter()),
    )


async def _create_account(
    session: AsyncSession,
    email: str,
    *,
    password: str | None = PASSWORD,
    role: Role = Role.USER,
    state: AccountState = AccountState.ACTIVE,
) -> Account:
    account = Account(email=email, display_name='Someone', role=role, state=state)
    session.add(account)
    await session.flush()
    if password is not None:
        session.add(Credential(account_id=account.id, password_hash=await passwords.hash_password(password)))
    await session.commit()
    return account


async def test_correct_password_returns_a_session(auth: AuthService, session: AsyncSession) -> None:
    account = await _create_account(session, 'someone@example.com')

    result = await auth.sign_in(email='someone@example.com', password=PASSWORD)

    assert result.account.id == account.id
    assert result.token
    assert result.expires_at is not None


async def test_email_matching_is_case_insensitive(auth: AuthService, session: AsyncSession) -> None:
    await _create_account(session, 'Someone@Example.com')

    result = await auth.sign_in(email='someone@example.com', password=PASSWORD)

    assert result.token


@pytest.mark.parametrize(
    ('email', 'password', 'setup'),
    [
        ('someone@example.com', 'wrong password entirely', 'active'),
        ('nobody@example.com', PASSWORD, 'absent'),
        ('disabled@example.com', PASSWORD, 'disabled'),
        ('pending@example.com', PASSWORD, 'pending'),
        ('nopassword@example.com', PASSWORD, 'no_credential'),
    ],
)
async def test_every_failure_looks_identical(
    auth: AuthService, session: AsyncSession, email: str, password: str, setup: str
) -> None:
    """One message for every cause.

    Distinguishing them turns the form into an oracle: an attacker learns which
    addresses exist, which are suspended, and which are merely wrong.
    """
    if setup == 'active':
        await _create_account(session, email)
    elif setup == 'disabled':
        await _create_account(session, email, state=AccountState.DISABLED)
    elif setup == 'pending':
        await _create_account(session, email, state=AccountState.PENDING)
    elif setup == 'no_credential':
        await _create_account(session, email, password=None)

    with pytest.raises(AuthenticationRequiredError) as caught:
        await auth.sign_in(email=email, password=password)

    assert str(caught.value) == 'Incorrect email address or password.'


async def test_a_signed_out_token_stops_working(auth: AuthService, session: AsyncSession) -> None:
    await _create_account(session, 'someone@example.com')
    result = await auth.sign_in(email='someone@example.com', password=PASSWORD)
    _, claims = await auth.resolve(result.token)

    await auth.sign_out(claims)

    with pytest.raises(AuthenticationRequiredError):
        await auth.resolve(result.token)


async def test_signing_out_one_session_leaves_the_other_alone(auth: AuthService, session: AsyncSession) -> None:
    """Revocation is per token, so a phone stays signed in when a laptop signs out."""
    await _create_account(session, 'someone@example.com')
    laptop = await auth.sign_in(email='someone@example.com', password=PASSWORD)
    phone = await auth.sign_in(email='someone@example.com', password=PASSWORD)
    _, laptop_claims = await auth.resolve(laptop.token)

    await auth.sign_out(laptop_claims)

    with pytest.raises(AuthenticationRequiredError):
        await auth.resolve(laptop.token)
    assert (await auth.resolve(phone.token))[1].token_id


async def test_revoking_an_account_invalidates_every_existing_session(auth: AuthService, session: AsyncSession) -> None:
    """What a role change, a suspension, or a back-channel logout needs.

    None of them know which tokens exist, so they stamp an instant instead of
    enumerating sessions.
    """
    account = await _create_account(session, 'someone@example.com')
    first = await auth.sign_in(email='someone@example.com', password=PASSWORD)
    second = await auth.sign_in(email='someone@example.com', password=PASSWORD)

    await auth.revoke_account_sessions(account.id, reason='role_changed')

    for issued in (first, second):
        with pytest.raises(AuthenticationRequiredError):
            await auth.resolve(issued.token)


async def test_a_token_issued_after_the_revocation_instant_still_works(
    auth: AuthService, session: AsyncSession
) -> None:
    """Otherwise a role change would lock the account out permanently."""
    account = await _create_account(session, 'someone@example.com')
    await auth.revoke_account_sessions(account.id, reason='role_changed')

    fresh = await auth.sign_in(email='someone@example.com', password=PASSWORD)

    assert (await auth.resolve(fresh.token))[0].id == account.id


async def test_a_token_for_a_deleted_account_is_refused(auth: AuthService, session: AsyncSession) -> None:
    account = await _create_account(session, 'someone@example.com')
    result = await auth.sign_in(email='someone@example.com', password=PASSWORD)

    await session.delete(account)
    await session.commit()

    with pytest.raises(AuthenticationRequiredError):
        await auth.resolve(result.token)


async def test_both_rate_limit_dimensions_are_always_recorded(engine: AsyncEngine, migrated: str) -> None:
    """Neither dimension short-circuits the other.

    If hitting the per-email budget stopped the attempt counting against the address,
    an attacker could keep the address budget cold by spreading attempts across many
    addresses — and the reverse. So both are recorded before either is judged.
    """
    counter = InMemoryAttemptCounter()
    limiter = SigninRateLimiter(counter)
    window = 900

    for _ in range(3):
        limiter.check(
            email='one@example.com', address='198.51.100.7', email_limit=99, address_limit=99, window_seconds=window
        )

    now = dt.datetime.now(dt.UTC)
    assert counter.record('email:one@example.com', now, dt.timedelta(seconds=window)) == 4
    assert counter.record('address:198.51.100.7', now, dt.timedelta(seconds=window)) == 4


async def test_the_tight_per_email_budget_trips_first(engine: AsyncEngine, migrated: str) -> None:
    limiter = SigninRateLimiter(InMemoryAttemptCounter())

    for _ in range(3):
        limiter.check(
            email='one@example.com', address='198.51.100.7', email_limit=3, address_limit=100, window_seconds=900
        )

    with pytest.raises(RateLimitedError):
        limiter.check(
            email='one@example.com', address='198.51.100.7', email_limit=3, address_limit=100, window_seconds=900
        )


async def test_spraying_many_addresses_still_trips_the_address_budget(engine: AsyncEngine, migrated: str) -> None:
    """The per-address budget exists for exactly this: one source, many accounts."""
    limiter = SigninRateLimiter(InMemoryAttemptCounter())

    for index in range(5):
        limiter.check(
            email=f'victim{index}@example.com',
            address='198.51.100.7',
            email_limit=10,
            address_limit=5,
            window_seconds=900,
        )

    with pytest.raises(RateLimitedError):
        limiter.check(
            email='victim99@example.com',
            address='198.51.100.7',
            email_limit=10,
            address_limit=5,
            window_seconds=900,
        )


async def test_a_successful_sign_in_clears_the_budget(auth: AuthService, session: AsyncSession) -> None:
    """A user who mistypes twice and then succeeds must not be near a lockout."""
    await _create_account(session, 'someone@example.com')

    for _ in range(2):
        with pytest.raises(AuthenticationRequiredError):
            await auth.sign_in(email='someone@example.com', password='wrong password here')

    await auth.sign_in(email='someone@example.com', password=PASSWORD)
    await auth.sign_in(email='someone@example.com', password=PASSWORD)


async def test_rate_limiting_refuses_before_touching_the_database(auth: AuthService, session: AsyncSession) -> None:
    """A flood must be cheap to refuse: no query, no hash."""
    await auth._config.set('authentication.signin_attempts_per_email', 1)

    with pytest.raises(AuthenticationRequiredError):
        await auth.sign_in(email='nobody@example.com', password=PASSWORD)

    with pytest.raises(RateLimitedError):
        await auth.sign_in(email='nobody@example.com', password=PASSWORD)


# -- the authorisation ladder -------------------------------------------------


def test_require_active_rejects_pending_and_disabled_as_forbidden() -> None:
    """403, not 401: we know who they are, and better credentials would not help."""
    for state in (AccountState.PENDING, AccountState.DISABLED):
        account = Account(email='x@example.com', display_name='x', role=Role.USER, state=state)
        with pytest.raises(PermissionDeniedError):
            require_active(account)


def test_require_sysadmin_refuses_a_subadmin() -> None:
    subadmin = Account(email='s@example.com', display_name='s', role=Role.SUBADMIN, state=AccountState.ACTIVE)

    with pytest.raises(PermissionDeniedError):
        require_sysadmin(subadmin)


def test_require_sysadmin_accepts_the_sysadmin() -> None:
    sysadmin = Account(email='a@example.com', display_name='a', role=Role.SYSADMIN, state=AccountState.ACTIVE)

    assert require_sysadmin(sysadmin) is sysadmin


def test_a_section_admits_the_sysadmin_and_a_granted_subadmin() -> None:
    sysadmin = Account(email='a@example.com', display_name='a', role=Role.SYSADMIN, state=AccountState.ACTIVE)
    subadmin = Account(email='s@example.com', display_name='s', role=Role.SUBADMIN, state=AccountState.ACTIVE)
    user = Account(email='u@example.com', display_name='u', role=Role.USER, state=AccountState.ACTIVE)

    assert require_section(sysadmin, 'users', granted=set()) is sysadmin
    assert require_section(subadmin, 'users', granted={'users'}) is subadmin

    with pytest.raises(PermissionDeniedError):
        require_section(subadmin, 'audit', granted={'users'})
    with pytest.raises(PermissionDeniedError):
        require_section(user, 'users', granted={'users'})


def test_the_denied_permission_is_recorded_but_not_disclosed() -> None:
    """The operator needs to know which check failed; the caller does not."""
    user = Account(email='u@example.com', display_name='u', role=Role.USER, state=AccountState.ACTIVE)

    with pytest.raises(PermissionDeniedError) as caught:
        require_section(user, 'audit', granted=set())

    assert caught.value.permission == 'admin.audit'
    assert 'audit' not in str(caught.value.as_problem())


async def test_sections_come_from_rows_not_from_group_documents(session: AsyncSession, migrated: str) -> None:
    """Deliberate: the permission document merges most-permissively across groups.

    A section expressed there could be handed to a subadmin by adding them to a
    group, so administrative reach is stored where only the sysadmin writes.
    """
    subadmin = await _create_account(session, 'sub@example.com', role=Role.SUBADMIN)
    session.add(SubadminSection(account_id=subadmin.id, section='users'))
    await session.commit()

    assert await granted_sections(session, subadmin) == {'users'}


async def test_the_revocation_boundary_is_sub_second(auth: AuthService, session: AsyncSession) -> None:
    """Both sides of the account-revocation instant, at sub-second distance.

    This pins a bug worth remembering. Token issue times were whole seconds, so a
    token issued a moment *after* a revocation carried an earlier-looking timestamp
    and was refused — changing someone's role locked them out of their very next
    sign-in — while a token issued a fraction of a second *before* one survived.
    """
    account = await _create_account(session, 'someone@example.com')
    before = await auth.sign_in(email='someone@example.com', password=PASSWORD)

    await auth.revoke_account_sessions(account.id, reason='role_changed')
    after = await auth.sign_in(email='someone@example.com', password=PASSWORD)

    with pytest.raises(AuthenticationRequiredError):
        await auth.resolve(before.token)
    assert (await auth.resolve(after.token))[0].id == account.id
