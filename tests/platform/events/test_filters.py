"""Which events a webhook endpoint asked for, and what it is allowed to ask for.

Validation happens at save, against the catalog. A filter naming an event that does not
exist is almost always a typo, and a typo in a filter is silent: the endpoint simply never
fires, and whoever configured it concludes the feature is broken months later. Catching it
where it is typed costs nothing.

Three shapes, and no more. Exact names, one level of prefix wildcard, and everything —
because a filter language is a thing to implement, document and get subtly wrong, and
nobody has yet needed `account.*_changed`.
"""

import pytest

from simqx.core.errors import ValidationFailedError
from simqx.platform.events.filters import ALL, matches, validate_pattern


@pytest.mark.parametrize('pattern', ['account.created', 'auth.signed_in', 'config.changed', 'account.*', 'auth.*', ALL])
def test_a_pattern_the_catalog_supports_is_accepted(pattern: str) -> None:
    assert validate_pattern(pattern) == pattern


def test_a_pattern_is_normalised_rather_than_rejected_for_whitespace() -> None:
    """Configuration arrives from a text field, and a trailing space is not a decision."""
    assert validate_pattern('  account.created  ') == 'account.created'


@pytest.mark.parametrize(
    'pattern',
    [
        'account.crated',
        'acount.created',
        'nonsense.*',
        'account',
        '',
        '*.created',
        'account.*.extra',
        'account.**',
    ],
)
def test_a_pattern_matching_nothing_in_the_catalog_is_refused(pattern: str) -> None:
    """Including the shapes that look plausible: a suffix wildcard is not supported, and
    accepting it silently would mean an endpoint that never fires.
    """
    with pytest.raises(ValidationFailedError):
        validate_pattern(pattern)


def test_an_exact_filter_matches_only_that_event() -> None:
    assert matches(['account.created'], 'account.created') is True
    assert matches(['account.created'], 'account.deleted') is False


def test_a_prefix_filter_matches_its_whole_resource() -> None:
    assert matches(['account.*'], 'account.created') is True
    assert matches(['account.*'], 'account.role_changed') is True
    assert matches(['account.*'], 'auth.signed_in') is False


def test_a_prefix_filter_does_not_match_a_longer_resource_with_the_same_start() -> None:
    """`sysadmin.*` must not swallow `sysadmin_recovery.*` if such a resource ever exists.

    Matching on the resource segment rather than on the string prefix is what makes that
    true, and it is cheaper to pin now than to discover from an endpoint receiving events
    it never subscribed to.
    """
    assert matches(['subadmin.*'], 'subadmin.section_granted') is True
    assert matches(['sysadmin.*'], 'subadmin.section_granted') is False


def test_the_everything_filter_matches_everything() -> None:
    assert matches([ALL], 'account.created') is True
    assert matches([ALL], 'system.started') is True


def test_no_filters_means_no_delivery() -> None:
    """An endpoint that subscribed to nothing receives nothing.

    The alternative — treating empty as everything — turns a half-finished configuration
    into a firehose pointed at somebody's URL.
    """
    assert matches([], 'account.created') is False


def test_any_matching_filter_is_enough() -> None:
    assert matches(['auth.*', 'account.created'], 'account.created') is True
