"""Permission resolution.

The merge rule is one line — booleans OR across a member's groups, most-permissive
wins — and getting it subtly wrong is easy, so the invariants are property-tested
rather than sampled.

The rule's consequence is stated as an invariant rather than discovered later: a group
can only ever *grant*. There is no group document that takes a permission away. That is
why administrative reach is not expressible here at all, and lives in rows the sysadmin
alone writes.
"""

import pytest

from simqx.core.errors import ValidationFailedError
from simqx.platform.identity.permissions import (
    Permission,
    PermissionRegistry,
    build_permission_registry,
    check,
    resolve,
)


@pytest.fixture
def registry() -> PermissionRegistry:
    registry = PermissionRegistry()
    registry.register(Permission('features.notes', default=True, description='Use notes.'))
    registry.register(Permission('features.api_keys', default=False, description='Hold API keys.'))
    registry.register(Permission('sharing.notes', default=False, description='Share notes.'))
    registry.register(Permission('sharing.public_links', default=False, description='Create public links.'))
    return registry


def test_defaults_document_is_nested_from_dotted_declarations(registry: PermissionRegistry) -> None:
    assert registry.defaults() == {
        'features': {'notes': True, 'api_keys': False},
        'sharing': {'notes': False, 'public_links': False},
    }


def test_an_unregistered_permission_cannot_be_checked(registry: PermissionRegistry) -> None:
    with pytest.raises(ValidationFailedError, match='not registered'):
        registry.get('features.telepathy')


def test_duplicate_registration_is_refused(registry: PermissionRegistry) -> None:
    with pytest.raises(ValidationFailedError, match='already registered'):
        registry.register(Permission('features.notes', default=False, description='Again.'))


@pytest.mark.parametrize('path', ['Features.Notes', 'features', 'features..notes', '', 'features-notes'])
def test_permission_names_are_validated(registry: PermissionRegistry, path: str) -> None:
    """A single segment is rejected too: every permission belongs to a family, so a
    bare name has nowhere to live in the document."""
    with pytest.raises(ValidationFailedError):
        registry.register(Permission(path, default=False, description='Bad.'))


def test_with_no_groups_the_defaults_apply(registry: PermissionRegistry) -> None:
    resolved = resolve(registry, group_documents=[])

    assert check(resolved, 'features.notes') is True
    assert check(resolved, 'features.api_keys') is False


def test_a_group_grants_what_the_defaults_withhold(registry: PermissionRegistry) -> None:
    resolved = resolve(registry, group_documents=[{'features': {'api_keys': True}}])

    assert check(resolved, 'features.api_keys') is True


def test_a_group_cannot_take_a_permission_away(registry: PermissionRegistry) -> None:
    """The invariant, stated as a test.

    A group document with a permission set to false does not remove it. Administrators
    rely on this: membership is additive, so adding someone to a group can never
    silently reduce what they could already do.
    """
    resolved = resolve(registry, group_documents=[{'features': {'notes': False}}])

    assert check(resolved, 'features.notes') is True


def test_the_most_permissive_group_wins(registry: PermissionRegistry) -> None:
    resolved = resolve(
        registry,
        group_documents=[
            {'sharing': {'notes': False, 'public_links': False}},
            {'sharing': {'notes': True, 'public_links': False}},
        ],
    )

    assert check(resolved, 'sharing.notes') is True
    assert check(resolved, 'sharing.public_links') is False


def test_the_resolved_document_always_contains_every_registered_key(registry: PermissionRegistry) -> None:
    """A missing key would otherwise read as a denial by accident.

    The inherited system had a section absent from one response model, and the effect
    was a permission that silently could not be granted.
    """
    resolved = resolve(registry, group_documents=[{'features': {'api_keys': True}}])

    assert set(resolved) == {'features', 'sharing'}
    assert set(resolved['features']) == {'notes', 'api_keys'}
    assert set(resolved['sharing']) == {'notes', 'public_links'}


def test_an_unknown_path_is_denied_rather_than_raising(registry: PermissionRegistry) -> None:
    """Checking is on the request path; a typo must not become a 500.

    Denying is also the safe direction: a check nobody registered should not pass.
    """
    resolved = resolve(registry, group_documents=[])

    assert check(resolved, 'features.telepathy') is False
    assert check(resolved, 'nonsense') is False
    assert check(resolved, '') is False


def test_junk_in_a_group_document_is_ignored_not_fatal(registry: PermissionRegistry) -> None:
    """Documents outlive the code that wrote them.

    A renamed or removed permission leaves stale keys in stored group documents, and
    every member's authorisation must keep working.
    """
    resolved = resolve(
        registry,
        group_documents=[
            {'features': {'api_keys': True, 'removed_feature': True}},
            {'no_such_family': {'anything': True}},
            {'features': 'not even a mapping'},  # type: ignore[dict-item]
        ],
    )

    assert check(resolved, 'features.api_keys') is True
    assert 'no_such_family' not in resolved
    assert 'removed_feature' not in resolved['features']


def test_group_documents_are_validated_when_saved(registry: PermissionRegistry) -> None:
    """Refuse a typo where it is written, not silently at every later read."""
    registry.validate_document({'features': {'api_keys': True}})

    with pytest.raises(ValidationFailedError, match=r'features\.telepathy'):
        registry.validate_document({'features': {'telepathy': True}})

    with pytest.raises(ValidationFailedError, match='api_keys'):
        registry.validate_document({'features': {'api_keys': 'yes'}})


# -- properties ---------------------------------------------------------------

ALL_PATHS = ['features.notes', 'features.api_keys', 'sharing.notes', 'sharing.public_links']


def _document(granted: set[str]) -> dict:
    document: dict = {}
    for path in granted:
        family, _, leaf = path.partition('.')
        document.setdefault(family, {})[leaf] = True
    return document


@pytest.mark.parametrize(
    'grants',
    [
        [],
        [{'features.api_keys'}],
        [{'features.api_keys'}, {'sharing.notes'}],
        [{'sharing.notes', 'sharing.public_links'}],
        [set(ALL_PATHS)],
        [{'features.notes'}, {'features.notes'}, {'features.api_keys'}],
    ],
)
def test_adding_a_group_never_removes_a_permission(registry: PermissionRegistry, grants: list[set[str]]) -> None:
    """Monotonicity: more groups can only mean more permissions.

    This is the property the whole model rests on, so it is checked over
    combinations rather than one example.
    """
    documents = [_document(granted) for granted in grants]

    before = resolve(registry, group_documents=documents)
    after = resolve(registry, group_documents=[*documents, _document({'sharing.public_links'})])

    for path in ALL_PATHS:
        if check(before, path):
            assert check(after, path), f'{path} was lost by adding a group'
    assert check(after, 'sharing.public_links') is True


def test_merge_order_does_not_matter(registry: PermissionRegistry) -> None:
    """OR is commutative, and the implementation must be too.

    Group membership arrives in whatever order a query returns it, so an
    order-dependent merge would make authorisation intermittent.
    """
    first = _document({'features.api_keys'})
    second = _document({'sharing.notes'})
    third = _document({'sharing.public_links'})

    forward = resolve(registry, group_documents=[first, second, third])
    backward = resolve(registry, group_documents=[third, second, first])

    assert forward == backward


def test_resolution_does_not_mutate_its_inputs(registry: PermissionRegistry) -> None:
    """The defaults are shared; a merge that wrote into them would leak across users."""
    document = {'features': {'api_keys': True}}
    snapshot = {'features': {'api_keys': True}}

    resolve(registry, group_documents=[document])
    resolve(registry, group_documents=[document])

    assert document == snapshot
    assert registry.defaults()['features']['api_keys'] is False


def test_the_real_registry_declares_only_what_p1_enforces() -> None:
    """No permission for a feature that does not exist yet.

    A declared permission with nothing enforcing it is worse than none, because an
    administrator will believe switching it does something. Later sub-projects register
    their own families as the features arrive.
    """
    registry = build_permission_registry()

    assert check(resolve(registry, group_documents=[]), 'features.api_keys') is False
    assert {permission.family for permission in registry} == {'features', 'sharing'}
    assert [permission.path for permission in registry] == sorted(permission.path for permission in registry), (
        'declaration order should be stable and sorted for predictable documents'
    )
