"""Bootstrap, account administration, groups, and deletion.

The deletion tests carry the most weight. Deleting an account is the one operation that
must be fail-closed: a domain registers a hook to erase what it holds for that person, and
if any hook fails the deletion aborts. The case that made this rule was biometric — a
voiceprint that outlived the account it belonged to — and it is a POPIA obligation rather
than a nicety.
"""

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from simqx.core.config.keys import build_registry
from simqx.core.config.store import ConfigStore
from simqx.core.errors import ConflictError, PermissionDeniedError, ValidationFailedError
from simqx.core.security.tokens import TokenService
from simqx.platform.identity.models import Account, AccountState, Credential, Group, GroupMember, Role
from simqx.platform.identity.permissions import build_permission_registry
from simqx.platform.identity.revocation import RevocationStore
from simqx.platform.identity.services.accounts import AccountService, DeletionHooks
from simqx.platform.identity.services.bootstrap import BootstrapService
from simqx.platform.identity.services.groups import GroupService

pytestmark = pytest.mark.postgres

SECRET = 'b' * 40
PASSWORD = 'a properly long password'


@pytest.fixture
def factory(engine: AsyncEngine, migrated: str):
    from simqx.core.db import create_session_factory

    return create_session_factory(engine)


@pytest.fixture
def hooks() -> DeletionHooks:
    return DeletionHooks()


@pytest.fixture
def accounts(factory, hooks: DeletionHooks) -> AccountService:
    return AccountService(
        factory,
        revocations=RevocationStore(factory),
        permissions=build_permission_registry(),
        hooks=hooks,
    )


@pytest.fixture
def bootstrap(factory) -> BootstrapService:
    return BootstrapService(
        factory,
        config=ConfigStore(factory, build_registry(), secret_key=SECRET),
        tokens=TokenService(secret_key=SECRET, lifetime='7d'),
    )


@pytest.fixture
def groups(factory) -> GroupService:
    return GroupService(factory, permissions=build_permission_registry())


# -- bootstrap ----------------------------------------------------------------


async def test_the_first_account_becomes_the_sysadmin(bootstrap: BootstrapService) -> None:
    account = await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)

    assert account.role is Role.SYSADMIN
    assert account.state is AccountState.ACTIVE


async def test_bootstrap_refuses_once_any_account_exists(bootstrap: BootstrapService, session: AsyncSession) -> None:
    """Not "once a sysadmin exists": any account at all.

    Otherwise a deployment that provisioned ordinary users first could have its
    sysadmin claimed by whoever reached the setup endpoint.
    """
    session.add(Account(email='someone@example.com', display_name='Someone'))
    await session.commit()

    with pytest.raises(ConflictError, match='already'):
        await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)


async def test_bootstrap_is_safe_when_two_starters_race(bootstrap: BootstrapService, factory) -> None:
    """Every worker runs setup at boot, so the loser must lose cleanly.

    The check-then-insert is inverted: insert first, then confirm this really is the only
    account, and roll back if not. A count taken before the insert is a race with a
    window wide enough to lose.
    """
    import asyncio

    results = await asyncio.gather(
        bootstrap.create_sysadmin(email='first@example.com', password=PASSWORD),
        bootstrap.create_sysadmin(email='second@example.com', password=PASSWORD),
        return_exceptions=True,
    )

    created = [result for result in results if isinstance(result, Account)]
    failed = [result for result in results if isinstance(result, BaseException)]

    assert len(created) == 1
    assert len(failed) == 1

    async with factory() as session:
        total = (await session.execute(select(func.count()).select_from(Account))).scalar_one()
    assert total == 1


async def test_recovery_rekeys_the_sysadmin_credential(bootstrap: BootstrapService, accounts: AccountService) -> None:
    """The documented way out of a lockout, and it must exist before it is needed.

    A single sysadmin enforced by the database means losing that password is losing the
    deployment; the recovery path replaces the credential without creating a second one.
    """
    original = await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)

    recovered = await bootstrap.recover_sysadmin(new_password='an entirely new long password')

    assert recovered.id == original.id
    assert recovered.role is Role.SYSADMIN


async def test_recovery_refuses_when_there_is_no_sysadmin(bootstrap: BootstrapService) -> None:
    with pytest.raises(ConflictError):
        await bootstrap.recover_sysadmin(new_password='an entirely new long password')


async def test_recovery_revokes_every_existing_session(bootstrap: BootstrapService, factory) -> None:
    """Recovery is used when control may have been lost, so sessions must not survive."""
    await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)

    await bootstrap.recover_sysadmin(new_password='an entirely new long password')

    async with factory() as session:
        account = (await session.execute(select(Account))).scalar_one()
    assert account.tokens_revoked_before is not None


# -- accounts -----------------------------------------------------------------


async def test_creating_an_account(accounts: AccountService, bootstrap: BootstrapService) -> None:
    sysadmin = await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)

    created = await accounts.create(sysadmin, email='new@example.com', display_name='New', password=PASSWORD)

    assert created.state is AccountState.ACTIVE
    assert created.role is Role.USER


async def test_a_duplicate_email_is_a_conflict_not_a_crash(
    accounts: AccountService, bootstrap: BootstrapService
) -> None:
    sysadmin = await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)
    await accounts.create(sysadmin, email='new@example.com', display_name='New', password=PASSWORD)

    with pytest.raises(ConflictError):
        await accounts.create(sysadmin, email='NEW@example.com', display_name='Again', password=PASSWORD)


async def test_promoting_a_second_sysadmin_is_refused_as_a_conflict(
    accounts: AccountService, bootstrap: BootstrapService
) -> None:
    """The database refuses it; the service turns that into an answer a client can read.

    A 409 explaining the deployment already has a sysadmin is useful; an integrity error
    surfacing as a 500 is not.
    """
    sysadmin = await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)
    other = await accounts.create(sysadmin, email='other@example.com', display_name='Other', password=PASSWORD)

    with pytest.raises(ConflictError, match='sysadmin'):
        await accounts.set_role(sysadmin, other.id, Role.SYSADMIN)


async def test_changing_a_role_revokes_that_account_s_sessions(
    accounts: AccountService, bootstrap: BootstrapService, factory
) -> None:
    """A cached role in a live session would otherwise outlive the change."""
    sysadmin = await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)
    target = await accounts.create(sysadmin, email='target@example.com', display_name='T', password=PASSWORD)

    await accounts.set_role(sysadmin, target.id, Role.SUBADMIN)

    async with factory() as session:
        updated = await session.get(Account, target.id)
    assert updated is not None
    assert updated.role is Role.SUBADMIN
    assert updated.tokens_revoked_before is not None


async def test_disabling_an_account_revokes_its_sessions(
    accounts: AccountService, bootstrap: BootstrapService, factory
) -> None:
    """Suspension has to take effect now, not when a token happens to expire."""
    sysadmin = await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)
    target = await accounts.create(sysadmin, email='target@example.com', display_name='T', password=PASSWORD)

    await accounts.set_state(sysadmin, target.id, AccountState.DISABLED)

    async with factory() as session:
        updated = await session.get(Account, target.id)
    assert updated is not None
    assert updated.tokens_revoked_before is not None


async def test_the_sysadmin_cannot_demote_themselves(accounts: AccountService, bootstrap: BootstrapService) -> None:
    """Otherwise one request leaves a deployment with no sysadmin and no way back."""
    sysadmin = await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)

    with pytest.raises(ConflictError, match='only sysadmin'):
        await accounts.set_role(sysadmin, sysadmin.id, Role.USER)


async def test_the_sysadmin_cannot_delete_themselves(accounts: AccountService, bootstrap: BootstrapService) -> None:
    sysadmin = await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)

    with pytest.raises(ConflictError):
        await accounts.delete(sysadmin, sysadmin.id)


async def test_a_subadmin_cannot_administer_accounts_without_the_section(
    accounts: AccountService, bootstrap: BootstrapService
) -> None:
    sysadmin = await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)
    subadmin = await accounts.create(
        sysadmin, email='sub@example.com', display_name='Sub', password=PASSWORD, role=Role.SUBADMIN
    )

    with pytest.raises(PermissionDeniedError):
        await accounts.create(subadmin, email='another@example.com', display_name='A', password=PASSWORD)


async def test_a_subadmin_with_the_section_may_administer_accounts(
    accounts: AccountService, bootstrap: BootstrapService
) -> None:
    sysadmin = await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)
    subadmin = await accounts.create(
        sysadmin, email='sub@example.com', display_name='Sub', password=PASSWORD, role=Role.SUBADMIN
    )
    await accounts.grant_section(sysadmin, subadmin.id, 'users')

    created = await accounts.create(subadmin, email='another@example.com', display_name='A', password=PASSWORD)

    assert created.email == 'another@example.com'


async def test_only_the_sysadmin_may_grant_a_section(accounts: AccountService, bootstrap: BootstrapService) -> None:
    """A subadmin who could grant sections could grant themselves every section."""
    sysadmin = await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)
    subadmin = await accounts.create(
        sysadmin, email='sub@example.com', display_name='Sub', password=PASSWORD, role=Role.SUBADMIN
    )
    await accounts.grant_section(sysadmin, subadmin.id, 'users')

    with pytest.raises(PermissionDeniedError):
        await accounts.grant_section(subadmin, subadmin.id, 'audit')


# -- deletion, fail-closed ----------------------------------------------------


async def test_deletion_runs_every_registered_hook(
    accounts: AccountService, bootstrap: BootstrapService, hooks: DeletionHooks
) -> None:
    sysadmin = await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)
    target = await accounts.create(sysadmin, email='target@example.com', display_name='T', password=PASSWORD)
    called: list[str] = []

    hooks.register('voiceprints', lambda target_id: called.append(f'voiceprints:{target_id}'))
    hooks.register('chats', lambda target_id: called.append(f'chats:{target_id}'))

    await accounts.delete(sysadmin, target.id)

    assert called == [f'voiceprints:{target.id}', f'chats:{target.id}']


async def test_a_failing_hook_aborts_the_deletion(
    accounts: AccountService, bootstrap: BootstrapService, hooks: DeletionHooks, factory
) -> None:
    """Fail-closed, and the reason is POPIA rather than tidiness.

    The case that made this rule was biometric: a voiceprint is special personal
    information, and if erasing it fails the account must not disappear, because the
    account is what ties the data to a person and to their consent.
    """
    sysadmin = await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)
    target = await accounts.create(sysadmin, email='target@example.com', display_name='T', password=PASSWORD)

    def refuse(account_id) -> None:
        raise RuntimeError('voiceprint store unreachable')

    hooks.register('voiceprints', refuse)

    with pytest.raises(RuntimeError, match='voiceprint'):
        await accounts.delete(sysadmin, target.id)

    async with factory() as session:
        assert await session.get(Account, target.id) is not None


async def test_hooks_run_in_registration_order_and_stop_at_the_failure(
    accounts: AccountService, bootstrap: BootstrapService, hooks: DeletionHooks
) -> None:
    """Order is declared, so a domain can depend on running before another."""

    def _refuse(_: object) -> None:
        raise RuntimeError('no')

    sysadmin = await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)
    target = await accounts.create(sysadmin, email='target@example.com', display_name='T', password=PASSWORD)
    called: list[str] = []

    hooks.register('first', lambda _: called.append('first'))
    hooks.register('second', _refuse)
    hooks.register('third', lambda _: called.append('third'))

    with pytest.raises(RuntimeError):
        await accounts.delete(sysadmin, target.id)

    assert called == ['first']


async def test_deletion_removes_the_credential_and_memberships(
    accounts: AccountService, bootstrap: BootstrapService, groups: GroupService, factory
) -> None:
    sysadmin = await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)
    target = await accounts.create(sysadmin, email='target@example.com', display_name='T', password=PASSWORD)
    group = await groups.create(sysadmin, name='Engineering', description='')
    await groups.add_member(sysadmin, group.id, target.id)

    await accounts.delete(sysadmin, target.id)

    async with factory() as session:
        assert (await session.execute(select(func.count()).select_from(Credential))).scalar_one() == 1
        assert (await session.execute(select(func.count()).select_from(GroupMember))).scalar_one() == 0


# -- groups -------------------------------------------------------------------


async def test_group_permissions_are_validated_on_save(groups: GroupService, bootstrap: BootstrapService) -> None:
    sysadmin = await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)

    group = await groups.create(
        sysadmin, name='Sharers', description='', permissions={'sharing': {'with_groups': True}}
    )
    assert group.permissions == {'sharing': {'with_groups': True}}

    with pytest.raises(ValidationFailedError):
        await groups.create(sysadmin, name='Broken', description='', permissions={'sharing': {'telepathy': True}})


async def test_membership_is_idempotent(
    groups: GroupService, bootstrap: BootstrapService, accounts: AccountService
) -> None:
    sysadmin = await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)
    member = await accounts.create(sysadmin, email='m@example.com', display_name='M', password=PASSWORD)
    group = await groups.create(sysadmin, name='Engineering', description='')

    await groups.add_member(sysadmin, group.id, member.id)
    await groups.add_member(sysadmin, group.id, member.id)  # must not raise

    assert await groups.member_ids(group.id) == {member.id}


async def test_changing_group_permissions_revokes_members_sessions(
    groups: GroupService, bootstrap: BootstrapService, accounts: AccountService, factory
) -> None:
    """A member's effective permissions are resolved at sign-in and cached in a session.

    Changing what a group grants must therefore reach existing sessions, or an
    administrator's change appears to do nothing until people happen to sign in again.
    """
    sysadmin = await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)
    member = await accounts.create(sysadmin, email='m@example.com', display_name='M', password=PASSWORD)
    group = await groups.create(sysadmin, name='Engineering', description='')
    await groups.add_member(sysadmin, group.id, member.id)

    await groups.set_permissions(sysadmin, group.id, {'sharing': {'with_groups': True}})

    async with factory() as session:
        updated = await session.get(Account, member.id)
    assert updated is not None
    assert updated.tokens_revoked_before is not None


async def test_deleting_a_group_removes_its_memberships(
    groups: GroupService, bootstrap: BootstrapService, accounts: AccountService, factory
) -> None:
    sysadmin = await bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)
    member = await accounts.create(sysadmin, email='m@example.com', display_name='M', password=PASSWORD)
    group = await groups.create(sysadmin, name='Engineering', description='')
    await groups.add_member(sysadmin, group.id, member.id)

    await groups.delete(sysadmin, group.id)

    async with factory() as session:
        assert (await session.execute(select(func.count()).select_from(GroupMember))).scalar_one() == 0
        assert (await session.execute(select(func.count()).select_from(Group))).scalar_one() == 0
