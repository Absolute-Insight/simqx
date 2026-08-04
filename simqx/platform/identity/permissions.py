"""What an ordinary account may do.

An instance-wide default document sets the baseline; each group may carry an override;
a member's effective permissions are the defaults merged with every group document,
booleans OR-ed, most-permissive winning.

**A group can only ever grant.** There is no group document that takes a permission
away, and that is an invariant rather than a side effect of the merge: administrators
rely on membership being additive, so adding someone to a group can never quietly reduce
what they could already do. It is also why administrative reach is not expressible here
at all — a subadmin's sections are rows the sysadmin alone writes, because a section
expressed in this document could be granted by adding someone to a group.

Every permission is declared once, in one registry, and the default document is rendered
from those declarations. The inherited system kept the same knowledge in a defaults
dictionary, response models and a code-level fallback constant with a comment asking
future authors to keep them in step; they drifted, and a whole section went missing from
one API model — which meant a permission that silently could not be granted.
"""

import re
from collections.abc import Iterator, Mapping, Sequence
from typing import Any, Final

from simqx.core.errors import ValidationFailedError

PATH_PATTERN: Final = re.compile(r'^[a-z0-9]+(?:_[a-z0-9]+)*(?:\.[a-z0-9]+(?:_[a-z0-9]+)*)+$')


class Permission:
    """A single declared, boolean permission."""

    __slots__ = ('default', 'description', 'path')

    def __init__(self, path: str, *, default: bool, description: str) -> None:
        self.path = path
        self.default = default
        self.description = description

    @property
    def family(self) -> str:
        return self.path.partition('.')[0]

    @property
    def leaf(self) -> str:
        return self.path.partition('.')[2]

    def __repr__(self) -> str:
        return f'Permission({self.path!r}, default={self.default!r})'


class PermissionRegistry:
    """Every declared permission.

    Built and injected rather than module-global (ENGINEERING.md §4), so later
    sub-projects add their own families and tests build their own.
    """

    def __init__(self) -> None:
        self._permissions: dict[str, Permission] = {}

    def register(self, permission: Permission) -> Permission:
        if not PATH_PATTERN.match(permission.path):
            raise ValidationFailedError(
                f'Invalid permission path {permission.path!r}: expected lowercase dotted segments, '
                'for example "features.api_keys".'
            )
        if permission.path in self._permissions:
            raise ValidationFailedError(f'{permission.path} is already registered.')
        self._permissions[permission.path] = permission
        return permission

    def get(self, path: str) -> Permission:
        try:
            return self._permissions[path]
        except KeyError:
            raise ValidationFailedError(f'{path} is not registered.') from None

    def defaults(self) -> dict[str, Any]:
        """The instance default document, rendered from the declarations."""
        document: dict[str, Any] = {}
        for permission in self._permissions.values():
            document.setdefault(permission.family, {})[permission.leaf] = permission.default
        return document

    def validate_document(self, document: Mapping[str, Any]) -> None:
        """Refuse a document containing anything unregistered or non-boolean.

        Validation happens where a document is saved. A typo caught here is a corrected
        form; the same typo caught nowhere is a permission an administrator believes
        they granted.
        """
        for family, leaves in document.items():
            if not isinstance(leaves, Mapping):
                raise ValidationFailedError(f'{family}: expected a mapping of permissions.')
            for leaf, value in leaves.items():
                path = f'{family}.{leaf}'
                if path not in self._permissions:
                    raise ValidationFailedError(f'{path} is not a known permission.')
                if not isinstance(value, bool):
                    raise ValidationFailedError(f'{path}: expected true or false, got {value!r}.')

    def __contains__(self, path: object) -> bool:
        return path in self._permissions

    def __iter__(self) -> Iterator[Permission]:
        return iter(sorted(self._permissions.values(), key=lambda permission: permission.path))

    def __len__(self) -> int:
        return len(self._permissions)


def resolve(registry: PermissionRegistry, *, group_documents: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The effective document for a member of these groups.

    `defaults()` renders a fresh document on every call, so a merge cannot write into the
    shared declarations and leak one member's permissions into everyone else's; the test
    for that property is what keeps it true if this ever becomes a cached value.

    Unregistered keys in stored documents are ignored rather than fatal, because
    documents outlive the code that wrote them: a renamed permission must not break
    authorisation for every member of a group that still mentions the old name.
    """
    resolved = registry.defaults()

    for document in group_documents:
        if not isinstance(document, Mapping):
            continue
        for family, leaves in document.items():
            if family not in resolved or not isinstance(leaves, Mapping):
                continue
            for leaf, value in leaves.items():
                if leaf not in resolved[family]:
                    continue
                # OR, so a group grants and never revokes.
                resolved[family][leaf] = bool(resolved[family][leaf]) or bool(value)

    return resolved


def check(document: Mapping[str, Any], path: str) -> bool:
    """Whether a resolved document grants a dotted permission.

    A path nobody registered is denied rather than raising: this runs on the request
    path, so a typo must not become a 500 — and denying is the safe direction anyway.
    """
    family, _, leaf = path.partition('.')
    if not leaf:
        return False
    leaves = document.get(family)
    if not isinstance(leaves, Mapping):
        return False
    return bool(leaves.get(leaf, False))


def build_permission_registry() -> PermissionRegistry:
    """The permissions P1 declares.

    Deliberately short. Later sub-projects register their own families as they arrive,
    rather than P1 declaring permissions for features that do not exist — a declared
    permission with nothing enforcing it is worse than none, because an administrator
    will believe it does something.
    """
    registry = PermissionRegistry()
    registry.register(
        Permission(
            'features.api_keys',
            default=False,
            description='Create and use personal API keys. Off by default: a key is a '
            'long-lived credential, so holding one is a decision rather than an assumption.',
        )
    )
    registry.register(
        Permission(
            'sharing.with_users',
            default=True,
            description='Share a resource with named individuals.',
        )
    )
    registry.register(
        Permission(
            'sharing.with_groups',
            default=False,
            description='Share a resource with a group. Off by default: the audience of a '
            'group grant is whoever is in the group later, not only who is in it now.',
        )
    )
    registry.register(
        Permission(
            'sharing.publicly',
            default=False,
            description='Make a resource readable by anyone who can reach the deployment.',
        )
    )
    return registry


__all__ = [
    'PATH_PATTERN',
    'Permission',
    'PermissionRegistry',
    'build_permission_registry',
    'check',
    'resolve',
]
