"""The catalog's new surface, after moving out of `platform/audit`.

The move itself is proven by P1's audit tests continuing to pass unchanged — they walk every
declaration for value-bearing field names and refuse an undeclared event, and they were
repointed at the new location without another edit. What is new here is what a second
consumer needs: the `resource.operation` split, a derived human message, and the
`projectable` flag Task 2.4 routes on.
"""

import pytest

from simqx.core.errors import ValidationFailedError
from simqx.platform.events import catalog


def test_every_declaration_splits_into_resource_and_operation() -> None:
    """Dot-namespaced `resource.operation` is the shape webhook filters match on."""
    for event in catalog.CATALOG.values():
        assert event.resource, event.name
        assert event.operation, event.name
        assert f'{event.resource}.{event.operation}' == event.name


@pytest.mark.parametrize(
    ('name', 'expected'),
    [
        ('account.created', 'account created'),
        ('account.role_changed', 'account role changed'),
        ('config.locked_write_refused', 'config locked write refused'),
        ('oidc.backchannel_logout', 'oidc backchannel logout'),
    ],
)
def test_the_message_is_derived_from_the_name(name: str, expected: str) -> None:
    """Derived, so there is no second field to update and forget."""
    assert catalog.get(name).message == expected


def test_nothing_in_p1s_families_is_projectable() -> None:
    """The read model P2 builds is for P7's sales entities; identity events do not feed it.

    Asserted rather than assumed, because marking an event projectable changes where it is
    written — into the publishing transaction rather than to a sink afterwards — and doing
    that accidentally to every auth event would put the outbox on the sign-in path.
    """
    projectable = [event.name for event in catalog.CATALOG.values() if event.projectable]

    assert projectable == []


def test_an_undeclared_name_is_refused_with_guidance() -> None:
    with pytest.raises(ValidationFailedError, match='not a declared'):
        catalog.get('account.invented_at_a_call_site')


def test_declarations_are_frozen() -> None:
    """A declaration edited at runtime is a contract that means nothing."""
    event = catalog.get('account.created')

    with pytest.raises(AttributeError):
        event.name = 'account.something_else'  # type: ignore[misc]
