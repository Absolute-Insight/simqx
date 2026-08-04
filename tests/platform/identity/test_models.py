"""The identity schema, tested at the database level.

These tests deliberately bypass the service layer and write rows directly. P0's
verification list asks that *the database* reject a second sysadmin, not that
application code remember to check — an invariant enforced in Python holds until
someone writes a migration, a maintenance script, or a second code path.
"""

import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from simqx.platform.identity.models import (
    AccessGrant,
    Account,
    AccountState,
    ApiKey,
    Credential,
    GrantedPermission,
    Group,
    GroupMember,
    PrincipalType,
    Role,
    SessionRevocation,
    SubadminSection,
)

pytestmark = pytest.mark.postgres


def _account(email: str, role: Role = Role.USER, state: AccountState = AccountState.ACTIVE) -> Account:
    return Account(email=email, display_name=email.split('@')[0], role=role, state=state)


async def test_an_account_round_trips(session: AsyncSession, migrated: str) -> None:
    session.add(_account('someone@example.com'))
    await session.commit()

    found = (await session.execute(select(Account))).scalar_one()

    assert found.email == 'someone@example.com'
    assert found.role is Role.USER
    assert found.state is AccountState.ACTIVE
    assert found.id.version == 7
    assert found.created_at is not None


async def test_email_is_unique_case_insensitively(session: AsyncSession, migrated: str) -> None:
    """Two accounts differing only in case are one person, and one login.

    Without this the second registration succeeds and then neither can log in
    predictably, because lookups lowercase but the rows do not.
    """
    session.add(_account('Someone@Example.com'))
    await session.commit()

    session.add(_account('someone@example.com'))
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_the_database_refuses_a_second_sysadmin(session: AsyncSession, migrated: str) -> None:
    """P0 verification check 4, and the reason it is phrased that way.

    A partial unique index means no code path — not a migration, not a script, not
    a future service — can produce two.
    """
    session.add(_account('first@example.com', role=Role.SYSADMIN))
    await session.commit()

    session.add(_account('second@example.com', role=Role.SYSADMIN))
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_many_subadmins_and_users_are_allowed(session: AsyncSession, migrated: str) -> None:
    """The index is partial: only the sysadmin row is constrained."""
    session.add_all(
        [
            _account('sub1@example.com', role=Role.SUBADMIN),
            _account('sub2@example.com', role=Role.SUBADMIN),
            _account('user1@example.com'),
            _account('user2@example.com'),
        ]
    )
    await session.commit()

    count = (await session.execute(text('SELECT count(*) FROM account'))).scalar_one()
    assert count == 4


async def test_the_sysadmin_slot_frees_when_the_role_changes(session: AsyncSession, migrated: str) -> None:
    """Handing over must be possible without deleting the account."""
    first = _account('first@example.com', role=Role.SYSADMIN)
    session.add(first)
    await session.commit()

    first.role = Role.SUBADMIN
    await session.commit()

    session.add(_account('second@example.com', role=Role.SYSADMIN))
    await session.commit()  # must not raise

    sysadmins = (await session.execute(select(Account).where(Account.role == Role.SYSADMIN))).scalars().all()
    assert [a.email for a in sysadmins] == ['second@example.com']


async def test_role_and_state_are_independent(session: AsyncSession, migrated: str) -> None:
    """A suspended sysadmin is still the sysadmin.

    The inherited model conflated the two by making `pending` a role, so an
    unverified account had no role at all and every check had to special-case it.
    """
    session.add(_account('held@example.com', role=Role.SYSADMIN, state=AccountState.DISABLED))
    await session.commit()

    found = (await session.execute(select(Account))).scalar_one()

    assert found.role is Role.SYSADMIN
    assert found.state is AccountState.DISABLED


async def test_credential_is_deleted_with_its_account(session: AsyncSession, migrated: str) -> None:
    account = _account('someone@example.com')
    session.add(account)
    await session.flush()
    session.add(Credential(account_id=account.id, password_hash='$argon2id$dummy'))
    await session.commit()

    await session.delete(account)
    await session.commit()

    remaining = (await session.execute(text('SELECT count(*) FROM credential'))).scalar_one()
    assert remaining == 0


async def test_an_account_has_at_most_one_credential(session: AsyncSession, migrated: str) -> None:
    account = _account('someone@example.com')
    session.add(account)
    await session.flush()
    session.add(Credential(account_id=account.id, password_hash='$argon2id$one'))
    await session.commit()

    session.add(Credential(account_id=account.id, password_hash='$argon2id$two'))
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_api_keys_are_stored_as_hashes_with_a_lookup_prefix(session: AsyncSession, migrated: str) -> None:
    """The inherited design stored the key in plaintext and served it back.

    A secret that can be retrieved is a secret that leaks; the prefix exists so a
    presented key can be found without storing the key itself.
    """
    account = _account('someone@example.com')
    session.add(account)
    await session.flush()
    session.add(ApiKey(account_id=account.id, name='ci', key_prefix='sqx_abcd1234', key_hash='$argon2id$hash'))
    await session.commit()

    key = (await session.execute(select(ApiKey))).scalar_one()

    assert key.key_prefix == 'sqx_abcd1234'
    assert key.expires_at is None
    assert key.last_used_at is None
    assert key.revoked is False
    assert not hasattr(key, 'key')  # nowhere to keep a retrievable secret


async def test_api_key_prefix_is_unique(session: AsyncSession, migrated: str) -> None:
    account = _account('someone@example.com')
    session.add(account)
    await session.flush()
    session.add(ApiKey(account_id=account.id, name='a', key_prefix='sqx_dup', key_hash='$h1'))
    await session.commit()

    session.add(ApiKey(account_id=account.id, name='b', key_prefix='sqx_dup', key_hash='$h2'))
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_group_membership_is_unique_and_cascades(session: AsyncSession, migrated: str) -> None:
    account = _account('someone@example.com')
    group = Group(name='Engineering', description='')
    session.add_all([account, group])
    await session.flush()
    session.add(GroupMember(group_id=group.id, account_id=account.id))
    await session.commit()

    session.add(GroupMember(group_id=group.id, account_id=account.id))
    with pytest.raises(IntegrityError):
        await session.commit()
    await session.rollback()

    await session.delete(group)
    await session.commit()

    remaining = (await session.execute(text('SELECT count(*) FROM group_member'))).scalar_one()
    assert remaining == 0


async def test_group_name_is_unique(session: AsyncSession, migrated: str) -> None:
    session.add(Group(name='Engineering', description=''))
    await session.commit()

    session.add(Group(name='Engineering', description=''))
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_access_grant_tuple_is_unique(session: AsyncSession, migrated: str) -> None:
    """The same principal cannot hold the same permission on the same resource twice.

    Duplicate grants make revocation ambiguous: removing one leaves access intact.
    """
    resource = uuid.uuid7()
    account = _account('someone@example.com')
    session.add(account)
    await session.flush()

    grant = AccessGrant(
        resource_type='note',
        resource_id=resource,
        principal_type=PrincipalType.USER,
        principal_id=account.id,
        permission=GrantedPermission.READ,
    )
    session.add(grant)
    await session.commit()

    session.add(
        AccessGrant(
            resource_type='note',
            resource_id=resource,
            principal_type=PrincipalType.USER,
            principal_id=account.id,
            permission=GrantedPermission.READ,
        )
    )
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_public_grants_carry_no_principal_id(session: AsyncSession, migrated: str) -> None:
    """A public grant names no principal, and two of them are still one grant."""
    resource = uuid.uuid7()
    session.add(
        AccessGrant(
            resource_type='note',
            resource_id=resource,
            principal_type=PrincipalType.PUBLIC,
            principal_id=None,
            permission=GrantedPermission.READ,
        )
    )
    await session.commit()

    session.add(
        AccessGrant(
            resource_type='note',
            resource_id=resource,
            principal_type=PrincipalType.PUBLIC,
            principal_id=None,
            permission=GrantedPermission.READ,
        )
    )
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_subadmin_sections_are_unique_per_account_and_cascade(session: AsyncSession, migrated: str) -> None:
    """Sections are rows, not permission-document leaves.

    Deliberate: the permission document merges most-permissively across groups, so
    a section expressed there could be granted to a subadmin by adding them to a
    group. Only the sysadmin writes these rows.
    """
    account = _account('sub@example.com', role=Role.SUBADMIN)
    session.add(account)
    await session.flush()
    session.add(SubadminSection(account_id=account.id, section='users'))
    await session.commit()

    session.add(SubadminSection(account_id=account.id, section='users'))
    with pytest.raises(IntegrityError):
        await session.commit()
    await session.rollback()

    await session.delete(account)
    await session.commit()

    remaining = (await session.execute(text('SELECT count(*) FROM subadmin_section'))).scalar_one()
    assert remaining == 0


async def test_session_revocation_is_keyed_by_token_id(session: AsyncSession, migrated: str) -> None:
    """Revocation lives in Postgres, not only in Valkey.

    The inherited system kept it in its cache alone and degraded silently without it,
    which means a signed-out token stayed valid until expiry and nothing said so.
    """
    account = _account('someone@example.com')
    session.add(account)
    await session.flush()
    session.add(SessionRevocation(token_id='jti-1', account_id=account.id, reason='signout'))
    await session.commit()

    session.add(SessionRevocation(token_id='jti-1', account_id=account.id, reason='signout'))
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_every_foreign_key_declares_ondelete_and_a_relationship() -> None:
    """The schema-discipline rules from ENGINEERING.md §5, over the real models."""
    from simqx.core.db import foreign_keys_without_ondelete, foreign_keys_without_relationships

    models = [
        Account,
        Credential,
        ApiKey,
        Group,
        GroupMember,
        AccessGrant,
        SubadminSection,
        SessionRevocation,
    ]

    assert foreign_keys_without_ondelete(models) == []
    assert foreign_keys_without_relationships(models) == []


async def _insert_raw_account(session: AsyncSession, email: str, role: str, state: str) -> None:
    """Insert bypassing the ORM, so only the database's own rules apply."""
    await session.execute(
        text(
            'INSERT INTO account (id, email, display_name, role, state, preferences) '
            "VALUES (gen_random_uuid(), :email, 'name', :role, :state, '{}')"
        ),
        {'email': email, 'role': role, 'state': state},
    )
    await session.commit()


@pytest.mark.parametrize(('role', 'state'), [('root', 'active'), ('user', 'zombie')])
async def test_the_database_rejects_values_outside_the_enums(
    session: AsyncSession, migrated: str, role: str, state: str
) -> None:
    """The enums are CHECK constraints, so a bad value cannot be written at all.

    Same reasoning as the single-sysadmin index. This test earned its place: the
    constraint was missing at first, because SQLAlchemy stopped emitting it by default
    in 1.4, and a non-native enum without `create_constraint` is just a VARCHAR that
    happens to have a Python type attached.
    """
    with pytest.raises(IntegrityError):
        await _insert_raw_account(session, f'{role}-{state}@example.com', role, state)
