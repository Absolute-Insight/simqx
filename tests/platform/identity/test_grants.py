"""The access-grant service, and the filter every resource controller must use.

Each rule in the filter closed a real hole in the inherited system, and the cases here
are that list. Two are worth reading before changing anything:

An editor's autosave replays the *whole* grant set, so a filter that simply drops what
the caller may not create turns an ordinary edit into silent unsharing. Pre-existing
grants are therefore always preserved.

A writer could formerly grant any group access to any resource. Group grants must come
from the caller's own groups, and the audience of a group grant is whoever is in that
group *later* — which is why the permission is off by default.
"""

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from simqx.core.errors import PermissionDeniedError
from simqx.platform.identity.grants import GrantRequest, GrantService
from simqx.platform.identity.models import (
    AccessGrant,
    Account,
    AccountState,
    GrantedPermission,
    Group,
    GroupMember,
    PrincipalType,
    Role,
)
from simqx.platform.identity.permissions import build_permission_registry

pytestmark = pytest.mark.postgres

RESOURCE_TYPE = 'note'


@pytest.fixture
def service(engine: AsyncEngine, migrated: str) -> GrantService:
    from simqx.core.db import create_session_factory

    return GrantService(create_session_factory(engine), permissions=build_permission_registry())


async def _account(session: AsyncSession, email: str, role: Role = Role.USER) -> Account:
    account = Account(email=email, display_name=email.split('@')[0], role=role, state=AccountState.ACTIVE)
    session.add(account)
    await session.commit()
    return account


async def _group(session: AsyncSession, name: str, *members: Account, **permissions: bool) -> Group:
    document: dict = {}
    for path, value in permissions.items():
        family, _, leaf = path.replace('__', '.').partition('.')
        document.setdefault(family, {})[leaf] = value
    group = Group(name=name, description='', permissions=document)
    session.add(group)
    await session.flush()
    for member in members:
        session.add(GroupMember(group_id=group.id, account_id=member.id))
    await session.commit()
    return group


def _read(principal_type: PrincipalType, principal_id: uuid.UUID | None) -> GrantRequest:
    return GrantRequest(principal_type=principal_type, principal_id=principal_id, permission=GrantedPermission.READ)


# -- reading access -----------------------------------------------------------


async def test_an_owner_needs_no_grant(service: GrantService, session: AsyncSession) -> None:
    """Absence of grants means owner-only, so ownership is never a row.

    A "private" grant would be a row that could be deleted, and deleting it would make
    the resource unreachable by its own owner.
    """
    owner = await _account(session, 'owner@example.com')
    resource = uuid.uuid7()

    assert await service.can_read(owner, RESOURCE_TYPE, resource, owner_id=owner.id) is True
    assert await service.can_write(owner, RESOURCE_TYPE, resource, owner_id=owner.id) is True


async def test_a_stranger_has_no_access_without_a_grant(service: GrantService, session: AsyncSession) -> None:
    owner = await _account(session, 'owner@example.com')
    stranger = await _account(session, 'stranger@example.com')
    resource = uuid.uuid7()

    assert await service.can_read(stranger, RESOURCE_TYPE, resource, owner_id=owner.id) is False


async def test_a_user_grant_admits_that_user_only(service: GrantService, session: AsyncSession) -> None:
    owner = await _account(session, 'owner@example.com')
    invited = await _account(session, 'invited@example.com')
    other = await _account(session, 'other@example.com')
    resource = uuid.uuid7()

    await service.replace(
        owner, RESOURCE_TYPE, resource, owner_id=owner.id, requested=[_read(PrincipalType.USER, invited.id)]
    )

    assert await service.can_read(invited, RESOURCE_TYPE, resource, owner_id=owner.id) is True
    assert await service.can_read(other, RESOURCE_TYPE, resource, owner_id=owner.id) is False
    assert await service.can_write(invited, RESOURCE_TYPE, resource, owner_id=owner.id) is False


async def test_a_group_grant_admits_every_member(service: GrantService, session: AsyncSession) -> None:
    owner = await _account(session, 'owner@example.com')
    member = await _account(session, 'member@example.com')
    outsider = await _account(session, 'outsider@example.com')
    group = await _group(session, 'Engineering', owner, member, sharing__with_groups=True)
    resource = uuid.uuid7()

    await service.replace(
        owner, RESOURCE_TYPE, resource, owner_id=owner.id, requested=[_read(PrincipalType.GROUP, group.id)]
    )

    assert await service.can_read(member, RESOURCE_TYPE, resource, owner_id=owner.id) is True
    assert await service.can_read(outsider, RESOURCE_TYPE, resource, owner_id=owner.id) is False


async def test_a_public_grant_admits_anyone_signed_in(service: GrantService, session: AsyncSession) -> None:
    owner = await _account(session, 'owner@example.com')
    anyone = await _account(session, 'anyone@example.com')
    await _group(session, 'Sharers', owner, sharing__publicly=True)
    resource = uuid.uuid7()

    await service.replace(
        owner, RESOURCE_TYPE, resource, owner_id=owner.id, requested=[_read(PrincipalType.PUBLIC, None)]
    )

    assert await service.can_read(anyone, RESOURCE_TYPE, resource, owner_id=owner.id) is True


async def test_write_implies_read(service: GrantService, session: AsyncSession) -> None:
    """Otherwise every caller has to check both, and one day one of them will not."""
    owner = await _account(session, 'owner@example.com')
    editor = await _account(session, 'editor@example.com')
    resource = uuid.uuid7()

    await service.replace(
        owner,
        RESOURCE_TYPE,
        resource,
        owner_id=owner.id,
        requested=[
            GrantRequest(
                principal_type=PrincipalType.USER,
                principal_id=editor.id,
                permission=GrantedPermission.WRITE,
            )
        ],
    )

    assert await service.can_write(editor, RESOURCE_TYPE, resource, owner_id=owner.id) is True
    assert await service.can_read(editor, RESOURCE_TYPE, resource, owner_id=owner.id) is True


async def test_readable_ids_answers_for_many_resources_in_one_query(
    service: GrantService, session: AsyncSession
) -> None:
    """Listing must not be one query per row.

    Every list endpoint in the inherited system was retrofitted for this; starting
    batched costs nothing.
    """
    owner = await _account(session, 'owner@example.com')
    reader = await _account(session, 'reader@example.com')
    shared, private = uuid.uuid7(), uuid.uuid7()

    await service.replace(
        owner, RESOURCE_TYPE, shared, owner_id=owner.id, requested=[_read(PrincipalType.USER, reader.id)]
    )

    readable = await service.readable_ids(reader, RESOURCE_TYPE, [shared, private])

    assert readable == {shared}


# -- the filter ---------------------------------------------------------------


async def test_a_caller_without_the_group_permission_cannot_add_a_group_grant(
    service: GrantService, session: AsyncSession
) -> None:
    owner = await _account(session, 'owner@example.com')
    group = await _group(session, 'Engineering', owner)  # no sharing.with_groups
    resource = uuid.uuid7()

    stored = await service.replace(
        owner, RESOURCE_TYPE, resource, owner_id=owner.id, requested=[_read(PrincipalType.GROUP, group.id)]
    )

    assert stored == []


async def test_a_caller_cannot_grant_to_a_group_they_have_no_relationship_with(
    service: GrantService, session: AsyncSession
) -> None:
    """The hole this closed: any writer could grant any group access to any resource.

    The group must come from the caller's own groups — the same set the picker offers,
    so the interface and the API cannot drift apart.
    """
    owner = await _account(session, 'owner@example.com')
    await _group(session, 'Mine', owner, sharing__with_groups=True)
    foreign = await _group(session, 'Theirs')
    resource = uuid.uuid7()

    stored = await service.replace(
        owner, RESOURCE_TYPE, resource, owner_id=owner.id, requested=[_read(PrincipalType.GROUP, foreign.id)]
    )

    assert stored == []


async def test_a_caller_without_the_public_permission_cannot_publish(
    service: GrantService, session: AsyncSession
) -> None:
    owner = await _account(session, 'owner@example.com')
    resource = uuid.uuid7()

    stored = await service.replace(
        owner, RESOURCE_TYPE, resource, owner_id=owner.id, requested=[_read(PrincipalType.PUBLIC, None)]
    )

    assert stored == []


async def test_autosave_replay_does_not_silently_unshare(service: GrantService, session: AsyncSession) -> None:
    """The subtle one, and the reason the filter distinguishes adding from keeping.

    An editor replays the whole grant set on every save. If the filter simply dropped
    what the caller may not create, an ordinary edit by someone who has since lost the
    sharing permission would quietly revoke the grants already on the resource.
    """
    sysadmin = await _account(session, 'admin@example.com', role=Role.SYSADMIN)
    owner = await _account(session, 'owner@example.com')
    reader = await _account(session, 'reader@example.com')
    resource = uuid.uuid7()

    # The sysadmin shares it publicly; the owner has no such permission.
    await service.replace(
        sysadmin,
        RESOURCE_TYPE,
        resource,
        owner_id=owner.id,
        requested=[_read(PrincipalType.PUBLIC, None), _read(PrincipalType.USER, reader.id)],
    )

    # The owner saves the resource, replaying the grants their editor was shown.
    stored = await service.replace(
        owner,
        RESOURCE_TYPE,
        resource,
        owner_id=owner.id,
        requested=[_read(PrincipalType.PUBLIC, None), _read(PrincipalType.USER, reader.id)],
    )

    kinds = {(grant.principal_type, grant.permission) for grant in stored}
    assert (PrincipalType.PUBLIC, GrantedPermission.READ) in kinds
    assert await service.can_read(reader, RESOURCE_TYPE, resource, owner_id=owner.id) is True


async def test_an_explicit_removal_still_works(service: GrantService, session: AsyncSession) -> None:
    """Preserving pre-existing grants must not make them permanent.

    Omitting a grant from the replacement set removes it — the endpoint is destructive
    by design, so write access implies the power to unshare.
    """
    owner = await _account(session, 'owner@example.com')
    reader = await _account(session, 'reader@example.com')
    resource = uuid.uuid7()

    await service.replace(
        owner, RESOURCE_TYPE, resource, owner_id=owner.id, requested=[_read(PrincipalType.USER, reader.id)]
    )
    stored = await service.replace(owner, RESOURCE_TYPE, resource, owner_id=owner.id, requested=[])

    assert stored == []
    assert await service.can_read(reader, RESOURCE_TYPE, resource, owner_id=owner.id) is False


async def test_the_sysadmin_is_not_filtered(service: GrantService, session: AsyncSession) -> None:
    owner = await _account(session, 'owner@example.com')
    sysadmin = await _account(session, 'admin@example.com', role=Role.SYSADMIN)
    foreign = await _group(session, 'Theirs')
    resource = uuid.uuid7()

    stored = await service.replace(
        sysadmin,
        RESOURCE_TYPE,
        resource,
        owner_id=owner.id,
        requested=[_read(PrincipalType.GROUP, foreign.id), _read(PrincipalType.PUBLIC, None)],
    )

    assert len(stored) == 2


async def test_only_the_owner_a_writer_or_the_sysadmin_may_change_grants(
    service: GrantService, session: AsyncSession
) -> None:
    owner = await _account(session, 'owner@example.com')
    stranger = await _account(session, 'stranger@example.com')
    resource = uuid.uuid7()

    with pytest.raises(PermissionDeniedError):
        await service.replace(stranger, RESOURCE_TYPE, resource, owner_id=owner.id, requested=[])


async def test_duplicate_and_malformed_requests_are_normalised(service: GrantService, session: AsyncSession) -> None:
    """The same grant twice is one grant; a public grant naming a principal is malformed.

    Duplicates would make revocation ambiguous — removing one would leave access intact.
    """
    owner = await _account(session, 'owner@example.com')
    reader = await _account(session, 'reader@example.com')
    resource = uuid.uuid7()

    stored = await service.replace(
        owner,
        RESOURCE_TYPE,
        resource,
        owner_id=owner.id,
        requested=[
            _read(PrincipalType.USER, reader.id),
            _read(PrincipalType.USER, reader.id),
            _read(PrincipalType.USER, None),  # a user grant naming nobody
        ],
    )

    assert len(stored) == 1


async def test_revoking_everything_leaves_no_rows(service: GrantService, session: AsyncSession) -> None:
    """Used when a resource is deleted or unshared, so nothing outlives it."""
    from sqlalchemy import func, select

    owner = await _account(session, 'owner@example.com')
    reader = await _account(session, 'reader@example.com')
    resource = uuid.uuid7()
    await service.replace(
        owner, RESOURCE_TYPE, resource, owner_id=owner.id, requested=[_read(PrincipalType.USER, reader.id)]
    )

    await service.revoke_all(RESOURCE_TYPE, resource)

    remaining = (
        await session.execute(select(func.count()).select_from(AccessGrant).where(AccessGrant.resource_id == resource))
    ).scalar_one()
    assert remaining == 0
