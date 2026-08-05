"""Event filters for webhook endpoints: three shapes, validated against the catalog.

Validation happens at save. A filter naming an event that does not exist is almost always a
typo, and the failure it causes is silent — the endpoint never fires, and whoever configured
it concludes the feature is broken, months later, if ever. Checking it where it is typed
costs one catalog lookup.

Three shapes and no more: an exact name, one level of prefix wildcard, and everything. A
filter language is a thing to implement, document, and get subtly wrong; nobody has yet
needed `account.*_changed`, and the day someone does is the day to design it rather than to
have half of it already.

Matching is on the resource segment, not the string prefix, so `sysadmin.*` cannot swallow a
future `sysadmin_recovery.something`.
"""

from collections.abc import Iterable
from typing import Final

from simqx.core.errors import ValidationFailedError
from simqx.platform.events import catalog

#: Subscribe to the whole catalog.
ALL: Final = '*'

#: What a prefix filter ends with.
WILDCARD_SUFFIX: Final = '.*'


def validate_pattern(pattern: str) -> str:
    """Normalise a filter, or refuse it with the reason.

    Refusing is the point: an unmatched filter is indistinguishable, from the outside, from
    a webhook that does not work.
    """
    candidate = pattern.strip()

    if candidate == ALL:
        return candidate

    if candidate.endswith(WILDCARD_SUFFIX):
        resource = candidate[: -len(WILDCARD_SUFFIX)]
        if resource and '.' not in resource and '*' not in resource:
            if any(event.resource == resource for event in catalog.CATALOG.values()):
                return candidate
            raise ValidationFailedError(
                f'No declared event has the resource {resource!r}, so the filter {pattern!r} would never match.'
            )
        raise ValidationFailedError(
            f'{pattern!r} is not a supported filter. Use an exact event name, one prefix '
            f'wildcard such as "account.*", or "{ALL}" for everything.'
        )

    if candidate in catalog.CATALOG:
        return candidate

    raise ValidationFailedError(
        f'{pattern!r} is not a declared event, so the filter would never match. Use an exact '
        f'event name, a prefix wildcard such as "account.*", or "{ALL}".'
    )


def matches(patterns: Iterable[str], name: str) -> bool:
    """Whether any of these filters selects this event.

    An endpoint with no filters receives nothing. Treating empty as everything would turn a
    half-finished configuration into a firehose pointed at somebody's URL.
    """
    resource = name.split('.', 1)[0]

    for pattern in patterns:
        if pattern in (ALL, name):
            return True
        if pattern.endswith(WILDCARD_SUFFIX) and pattern[: -len(WILDCARD_SUFFIX)] == resource:
            return True

    return False


__all__ = ['ALL', 'WILDCARD_SUFFIX', 'matches', 'validate_pattern']
