"""SCIM provisioning.

The filter tests come first because the filter is where the inherited implementation went
wrong in the most dangerous way: a filter it could not parse became no filter at all, so a
provisioning system asking for one user received the entire directory. A parser that refuses
what it cannot evaluate is the fix, and these tests are what hold it in place.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from simqx.core.config.keys import build_registry
from simqx.core.config.store import ConfigStore
from simqx.core.errors import (
    AuthenticationRequiredError,
    ConflictError,
    FeatureDisabledError,
    NotFoundError,
)
from simqx.platform.identity.models import Account, AccountState, Role
from simqx.platform.identity.scim import filters
from simqx.platform.identity.scim.service import MAX_PAGE_SIZE, ScimService
from simqx.platform.identity.services.accounts import DeletionHooks

SECRET = 'e' * 40
TOKEN = 'a-provisioning-token'


# -- the filter grammar -------------------------------------------------------


def test_equality_parses() -> None:
    assert filters.parse('userName eq "someone@example.com"') == filters.Equals(
        attribute='userName', value='someone@example.com'
    )


def test_conjunctions_and_parentheses_parse() -> None:
    node = filters.parse('(userName eq "a" or userName eq "b") and externalId eq "x"')

    assert isinstance(node, filters.And)
    assert filters.attributes(node) == {'userName', 'externalId'}


def test_a_quoted_value_may_contain_spaces_and_escapes() -> None:
    node = filters.parse('displayName eq "Someone \\"Sam\\" Else"')

    assert node == filters.Equals(attribute='displayName', value='Someone "Sam" Else')


@pytest.mark.parametrize('expression', ['userName co "x"', 'userName sw "x"', 'userName pr', 'age gt "3"'])
def test_unsupported_operators_are_refused_by_name(expression: str) -> None:
    """Refused, and the message says which operator — so a provider can adjust.

    Silently returning everything is the failure this replaces.
    """
    with pytest.raises(filters.InvalidFilterError) as caught:
        filters.parse(expression)

    assert 'not supported' in str(caught.value) or 'Expected' in str(caught.value)


@pytest.mark.parametrize(
    'expression',
    ['', '   ', 'userName', 'userName eq', 'userName eq unquoted', '(userName eq "a"', 'userName eq "a")'],
)
def test_malformed_filters_are_refused(expression: str) -> None:
    with pytest.raises(filters.InvalidFilterError):
        filters.parse(expression)


# -- the service --------------------------------------------------------------

pytestmark = pytest.mark.postgres


@pytest.fixture
def hooks() -> DeletionHooks:
    return DeletionHooks()


@pytest.fixture
async def scim(engine: AsyncEngine, migrated: str, hooks: DeletionHooks) -> ScimService:
    from simqx.core.db import create_session_factory

    factory = create_session_factory(engine)
    config = ConfigStore(factory, build_registry(), secret_key=SECRET)
    await config.set('identity.scim_enabled', True)
    await config.set('identity.scim_token', TOKEN)

    return ScimService(factory, config=config, hooks=hooks)


async def test_the_token_is_required(scim: ScimService) -> None:
    await scim.authenticate(TOKEN)

    with pytest.raises(AuthenticationRequiredError):
        await scim.authenticate('the-wrong-token')
    with pytest.raises(AuthenticationRequiredError):
        await scim.authenticate(None)


async def test_provisioning_is_absent_when_disabled(engine: AsyncEngine, migrated: str) -> None:
    """404 rather than 403: a deployment that does not provision does not advertise that it could."""
    from simqx.core.db import create_session_factory

    factory = create_session_factory(engine)
    service = ScimService(factory, config=ConfigStore(factory, build_registry(), secret_key=SECRET))

    with pytest.raises(FeatureDisabledError):
        await service.authenticate(TOKEN)


async def test_enabled_without_a_token_refuses_everyone(engine: AsyncEngine, migrated: str) -> None:
    """Otherwise switching the feature on would mean "anyone may provision"."""
    from simqx.core.db import create_session_factory

    factory = create_session_factory(engine)
    config = ConfigStore(factory, build_registry(), secret_key=SECRET)
    await config.set('identity.scim_enabled', True)
    service = ScimService(factory, config=config)

    with pytest.raises(AuthenticationRequiredError):
        await service.authenticate('anything')


async def test_creating_a_user(scim: ScimService) -> None:
    account = await scim.create_user(user_name='Someone@Example.com', display_name='Someone', external_id='idp-1')

    assert account.email == 'someone@example.com'
    assert account.role is Role.USER
    assert account.state is AccountState.ACTIVE
    assert account.scim_external_id == 'idp-1'


async def test_creating_an_inactive_user_leaves_it_pending(scim: ScimService) -> None:
    account = await scim.create_user(user_name='someone@example.com', active=False)

    assert account.state is AccountState.PENDING


async def test_a_duplicate_is_a_conflict(scim: ScimService) -> None:
    await scim.create_user(user_name='someone@example.com', external_id='idp-1')

    with pytest.raises(ConflictError):
        await scim.create_user(user_name='someone@example.com', external_id='idp-2')
    with pytest.raises(ConflictError):
        await scim.create_user(user_name='other@example.com', external_id='idp-1')


async def test_listing_filters_on_username_and_external_id(scim: ScimService) -> None:
    await scim.create_user(user_name='first@example.com', external_id='idp-1')
    await scim.create_user(user_name='second@example.com', external_id='idp-2')

    by_name = await scim.list_users(filter_expression='userName eq "second@example.com"')
    by_external = await scim.list_users(filter_expression='externalId eq "idp-1"')

    assert by_name.total == 1
    assert by_name.resources[0].email == 'second@example.com'
    assert by_external.total == 1
    assert by_external.resources[0].scim_external_id == 'idp-1'


async def test_an_unsupported_filter_attribute_is_refused_not_ignored(scim: ScimService) -> None:
    """The dangerous case, stated plainly.

    An ignored filter returns the whole directory to a system that asked for one record.
    """
    await scim.create_user(user_name='someone@example.com')

    with pytest.raises(filters.InvalidFilterError, match='Cannot filter on'):
        await scim.list_users(filter_expression='nickName eq "sam"')


async def test_paging_is_clamped(scim: ScimService) -> None:
    for index in range(3):
        await scim.create_user(user_name=f'user{index}@example.com')

    from_zero = await scim.list_users(start_index=0, count=2)
    oversized = await scim.list_users(count=MAX_PAGE_SIZE + 500)

    assert from_zero.start_index == 1
    assert from_zero.items_per_page == 2
    assert from_zero.total == 3
    assert oversized.items_per_page == 3


async def test_replacing_a_user(scim: ScimService) -> None:
    account = await scim.create_user(user_name='someone@example.com', display_name='Old')

    updated = await scim.replace_user(account.id, display_name='New', active=False)

    assert updated.display_name == 'New'
    assert updated.state is AccountState.PENDING


async def test_patching_the_active_flag_deactivates_and_ends_sessions(scim: ScimService, session: AsyncSession) -> None:
    """Deactivation must take effect now, not when a token happens to expire."""
    account = await scim.create_user(user_name='someone@example.com')

    await scim.patch_user(account.id, [{'op': 'replace', 'path': 'active', 'value': False}])

    stored = await session.get(Account, account.id)
    assert stored is not None
    await session.refresh(stored)
    assert stored.state is AccountState.PENDING
    assert stored.tokens_revoked_before is not None


@pytest.mark.parametrize('value', [False, 'false', 'False'])
async def test_the_active_flag_is_accepted_as_a_boolean_or_its_spelling(scim: ScimService, value: object) -> None:
    """Providers differ, and both spellings are in the wild."""
    account = await scim.create_user(user_name='someone@example.com')

    updated = await scim.patch_user(account.id, [{'op': 'replace', 'path': 'active', 'value': value}])

    assert updated.state is AccountState.PENDING


async def test_an_unsupported_patch_path_is_refused(scim: ScimService) -> None:
    """A provider that believes it changed something needs to hear that it did not."""
    account = await scim.create_user(user_name='someone@example.com')

    with pytest.raises(ConflictError, match='not supported'):
        await scim.patch_user(account.id, [{'op': 'replace', 'path': 'title', 'value': 'Manager'}])


async def test_deactivation_never_touches_an_administrator(scim: ScimService, session: AsyncSession) -> None:
    """The guard that matters most in this whole module.

    A routine directory sync must not be able to strip an administrator. The inherited
    system added exactly this after a sync locked an instance out of its own
    administration — and the account stays active, because a provisioning system's view of
    who works here should not decide who administers the deployment.
    """
    subadmin = Account(email='sub@example.com', display_name='Sub', role=Role.SUBADMIN, state=AccountState.ACTIVE)
    session.add(subadmin)
    await session.commit()

    await scim.patch_user(subadmin.id, [{'op': 'replace', 'path': 'active', 'value': False}])

    await session.refresh(subadmin)
    assert subadmin.role is Role.SUBADMIN
    assert subadmin.state is AccountState.ACTIVE


async def test_provisioning_cannot_grant_a_role(scim: ScimService) -> None:
    """There is no path from a directory record to authority; roles come from a person."""
    account = await scim.create_user(user_name='someone@example.com')

    with pytest.raises(ConflictError):
        await scim.patch_user(account.id, [{'op': 'replace', 'path': 'roles', 'value': ['sysadmin']}])

    assert account.role is Role.USER


async def test_deprovisioning_runs_the_deletion_hooks(
    scim: ScimService, hooks: DeletionHooks, session: AsyncSession
) -> None:
    """The same fail-closed path as any other deletion.

    A provider removing a user must not leave that person's data behind, so the hooks that
    erase it run first and a failure aborts.
    """
    account = await scim.create_user(user_name='someone@example.com')
    called: list[str] = []
    hooks.register('voiceprints', lambda _: called.append('voiceprints'))

    await scim.delete_user(account.id)

    assert called == ['voiceprints']
    assert await session.get(Account, account.id) is None


async def test_a_failing_hook_aborts_deprovisioning(
    scim: ScimService, hooks: DeletionHooks, session: AsyncSession
) -> None:
    account = await scim.create_user(user_name='someone@example.com')

    def refuse(_: object) -> None:
        raise RuntimeError('voiceprint store unreachable')

    hooks.register('voiceprints', refuse)

    with pytest.raises(RuntimeError):
        await scim.delete_user(account.id)

    assert await session.get(Account, account.id) is not None


async def test_the_sysadmin_cannot_be_deprovisioned(scim: ScimService, session: AsyncSession) -> None:
    sysadmin = Account(email='owner@example.com', display_name='Owner', role=Role.SYSADMIN, state=AccountState.ACTIVE)
    session.add(sysadmin)
    await session.commit()

    with pytest.raises(ConflictError):
        await scim.delete_user(sysadmin.id)


async def test_a_missing_user_is_not_found(scim: ScimService) -> None:
    """404, because the inherited implementation answered 400 here and callers adapted."""
    import uuid

    with pytest.raises(NotFoundError):
        await scim.get_user(uuid.uuid7())


# -- groups -------------------------------------------------------------------


async def test_creating_a_group_with_members(scim: ScimService) -> None:
    first = await scim.create_user(user_name='first@example.com')
    second = await scim.create_user(user_name='second@example.com')

    group = await scim.create_group(display_name='Engineering', member_ids=[first.id, second.id])

    assert group.name == 'Engineering'


async def test_replacing_group_members_diffs_both_ways(scim: ScimService, session: AsyncSession) -> None:
    """Both directions: what the provider added, and what it dropped."""
    from sqlalchemy import select

    from simqx.platform.identity.models import GroupMember

    first = await scim.create_user(user_name='first@example.com')
    second = await scim.create_user(user_name='second@example.com')
    third = await scim.create_user(user_name='third@example.com')
    group = await scim.create_group(display_name='Engineering', member_ids=[first.id, second.id])

    await scim.set_group_members(group.id, [second.id, third.id])

    members = set(
        (await session.execute(select(GroupMember.account_id).where(GroupMember.group_id == group.id))).scalars()
    )
    assert members == {second.id, third.id}


async def test_groups_filter_on_display_name(scim: ScimService) -> None:
    await scim.create_group(display_name='Engineering')
    await scim.create_group(display_name='Finance')

    page = await scim.list_groups(filter_expression='displayName eq "Finance"')

    assert page.total == 1
    assert page.resources[0].name == 'Finance'
