"""The configuration registry: what every key is, declared once.

The inherited system spread this knowledge across a defaults dictionary, response
models, a code-level fallback constant and roughly thirty hand-written
form-to-key mapping tables, with a comment asking future authors to keep them in
sync. They drifted, and an entire admin section went missing from one API model.

Here a key is declared once — name, type, default, section, secret flag, lock class
— and everything else is derived: validation, the defaults document, the admin API
surface, and the policy the frontend uses to disable locked fields before an
administrator edits them.
"""

import re
from collections.abc import Iterator
from enum import StrEnum
from typing import Any, Final

import msgspec

from simqx.core.errors import ValidationFailedError

KEY_NAME_PATTERN: Final = re.compile(r'^[a-z0-9]+(?:_[a-z0-9]+)*(?:\.[a-z0-9]+(?:_[a-z0-9]+)*)+$')
MAX_KEY_LENGTH: Final = 200


class Section(StrEnum):
    """Administrative grouping. Drives the admin UI and the subadmin sections."""

    GENERAL = 'general'
    AUTHENTICATION = 'authentication'
    IDENTITY = 'identity'
    INFERENCE = 'inference'
    KNOWLEDGE = 'knowledge'
    PRIVACY = 'privacy'
    CONVERSATION = 'conversation'
    STORAGE = 'storage'
    OBSERVABILITY = 'observability'
    #: Outbound integration: event webhooks now, and whatever else publishes to a system
    #: outside this one. Distinct from `general` because an operator who is looking for
    #: "why did that endpoint stop firing" should not have to read past the deployment name.
    INTEGRATION = 'integration'


class LockClass(StrEnum):
    """How a deployment profile may constrain a key (enforced in P8).

    Classification is by *shape*, not by a list of key names: the inherited system
    maintained a blocklist against roughly 430 keys and it rotted. A key declares
    what kind of thing it holds, and the profile decides what that means.
    """

    NONE = 'none'
    #: Selects an engine or provider. An offline profile pins these to their
    #: environment defaults and stops resolving them from the database, so a
    #: converted installation cannot keep honouring a stale cloud row.
    ENGINE_SELECTOR = 'engine_selector'
    #: Holds a URL. Writable under any profile, but an offline profile validates
    #: that the address is private and refuses a public one.
    ENDPOINT = 'endpoint'
    #: Holds a credential. Never locked — local LDAP and OIDC legitimately hold
    #: secrets offline — but reported by the boot audit so their presence is visible.
    CREDENTIAL = 'credential'


class ConfigKey[T]:
    """A single declared configuration key."""

    __slots__ = ('default', 'description', 'lock_class', 'name', 'secret', 'section', 'type')

    def __init__(
        self,
        name: str,
        *,
        type: type[T] | Any,  # noqa: A002 — 'type' reads correctly in a declaration
        default: T,
        section: Section,
        secret: bool = False,
        lock_class: LockClass = LockClass.NONE,
        description: str = '',
    ) -> None:
        self.name = name
        self.type = type
        self.default = default
        self.section = section
        self.secret = secret
        self.lock_class = lock_class
        self.description = description

    def __repr__(self) -> str:
        # The default is omitted for secret keys: a declaration carrying a real
        # credential would otherwise reach logs through a repr.
        default = '<redacted>' if self.secret else repr(self.default)
        return f'ConfigKey({self.name!r}, section={self.section.value!r}, default={default})'


class Registry:
    """Every declared key, and the operations derived from the declarations.

    Not a module-level singleton by construction (ENGINEERING.md §4 forbids
    module-global mutable state): the application builds one and provides it
    through dependency injection, and tests build their own.
    """

    def __init__(self) -> None:
        self._keys: dict[str, ConfigKey[Any]] = {}

    def register[T](self, key: ConfigKey[T]) -> ConfigKey[T]:
        if not KEY_NAME_PATTERN.match(key.name) or len(key.name) > MAX_KEY_LENGTH:
            raise ValidationFailedError(
                f'invalid key name {key.name!r}: expected lowercase dotted segments, '
                f'e.g. "authentication.session_lifetime" (max {MAX_KEY_LENGTH} characters).'
            )
        if key.name in self._keys:
            raise ValidationFailedError(f'{key.name} is already registered.')

        # A default that does not satisfy its own declared type is a bug that would
        # otherwise surface only when someone writes the key for the first time.
        try:
            msgspec.convert(_to_builtins(key.default), key.type, strict=False)
        except (msgspec.ValidationError, TypeError) as exc:
            raise ValidationFailedError(f'{key.name}: default does not satisfy the declared type: {exc}') from exc

        self._keys[key.name] = key
        return key

    def get(self, name: str) -> ConfigKey[Any]:
        try:
            return self._keys[name]
        except KeyError:
            raise ValidationFailedError(f'{name} is not registered.') from None

    def validate(self, name: str, value: Any) -> Any:
        """Coerce a value onto the key's declared type, or refuse it.

        Coercion is deliberate: values arrive from JSON, where an integer may be a
        string and a struct is a dict.
        """
        key = self.get(name)
        try:
            return msgspec.convert(_to_builtins(value), key.type, strict=False)
        except (msgspec.ValidationError, TypeError) as exc:
            raise ValidationFailedError(f'{name}: {exc}') from exc

    def defaults(self) -> dict[str, Any]:
        return {name: key.default for name, key in self._keys.items()}

    def by_section(self, section: Section) -> list[ConfigKey[Any]]:
        return [key for key in self._keys.values() if key.section is section]

    def by_namespace(self, prefix: str) -> list[ConfigKey[Any]]:
        scoped = f'{prefix}.'
        return [key for name, key in self._keys.items() if name.startswith(scoped)]

    def by_lock_class(self, lock_class: LockClass) -> list[ConfigKey[Any]]:
        return [key for key in self._keys.values() if key.lock_class is lock_class]

    def secrets(self) -> list[ConfigKey[Any]]:
        return [key for key in self._keys.values() if key.secret]

    def __contains__(self, name: object) -> bool:
        return name in self._keys

    def __iter__(self) -> Iterator[ConfigKey[Any]]:
        return iter(self._keys.values())

    def __len__(self) -> int:
        return len(self._keys)


def _to_builtins(value: Any) -> Any:
    """Render a value as plain builtins so msgspec can convert it.

    Values reach the registry both as Python objects (a struct default) and as
    decoded JSON (a write from the API); normalising first means one validation
    path rather than two.
    """
    if isinstance(value, msgspec.Struct):
        return msgspec.to_builtins(value)
    return value


__all__ = ['KEY_NAME_PATTERN', 'MAX_KEY_LENGTH', 'ConfigKey', 'LockClass', 'Registry', 'Section']
