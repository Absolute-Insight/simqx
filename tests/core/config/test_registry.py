"""The configuration registry.

The registry is the single source of truth for what a configuration key *is*: its
type, default, section, whether it holds a secret, and whether a deployment profile
may lock it. The inherited system spread that knowledge across a defaults
dictionary, response models, a code-level fallback constant and roughly thirty
hand-written form-to-key mapping tables, with a comment asking future authors to
keep them in sync. They did not, and a whole admin section went missing from one
API model.
"""

import msgspec
import pytest

from simqx.core.config.registry import ConfigKey, LockClass, Registry, Section
from simqx.core.errors import ValidationFailedError


@pytest.fixture
def registry() -> Registry:
    return Registry()


def test_registering_and_reading_back_a_key(registry: Registry) -> None:
    key = registry.register(ConfigKey('auth.session_lifetime', type=str, default='7d', section=Section.AUTHENTICATION))

    assert registry.get('auth.session_lifetime') is key
    assert key.default == '7d'
    assert key.section is Section.AUTHENTICATION
    assert key.secret is False
    assert key.lock_class is LockClass.NONE


def test_unregistered_keys_are_unknown(registry: Registry) -> None:
    with pytest.raises(ValidationFailedError, match='not registered'):
        registry.get('auth.nonexistent')


def test_duplicate_registration_is_refused(registry: Registry) -> None:
    registry.register(ConfigKey('auth.thing', type=bool, default=False, section=Section.AUTHENTICATION))

    with pytest.raises(ValidationFailedError, match='already registered'):
        registry.register(ConfigKey('auth.thing', type=bool, default=True, section=Section.AUTHENTICATION))


@pytest.mark.parametrize('name', ['Auth.Thing', 'auth thing', 'auth..thing', '.auth', 'auth.', 'auth-thing', ''])
def test_key_names_must_be_lowercase_dotted(registry: Registry, name: str) -> None:
    with pytest.raises(ValidationFailedError, match='key name'):
        registry.register(ConfigKey(name, type=bool, default=False, section=Section.GENERAL))


def test_default_must_satisfy_the_declared_type(registry: Registry) -> None:
    with pytest.raises(ValidationFailedError, match='default'):
        registry.register(ConfigKey('general.count', type=int, default='seven', section=Section.GENERAL))


def test_validate_coerces_and_rejects(registry: Registry) -> None:
    registry.register(ConfigKey('general.count', type=int, default=1, section=Section.GENERAL))

    assert registry.validate('general.count', 5) == 5

    with pytest.raises(ValidationFailedError, match=r'general\.count'):
        registry.validate('general.count', 'many')


def test_structured_values_are_validated_against_their_struct(registry: Registry) -> None:
    class Retention(msgspec.Struct, frozen=True):
        days: int
        enabled: bool = True

    registry.register(
        ConfigKey('privacy.retention', type=Retention, default=Retention(days=30), section=Section.PRIVACY)
    )

    coerced = registry.validate('privacy.retention', {'days': 90, 'enabled': False})
    assert coerced == Retention(days=90, enabled=False)

    with pytest.raises(ValidationFailedError):
        registry.validate('privacy.retention', {'days': 'ninety'})


def test_secret_keys_are_declared_not_guessed(registry: Registry) -> None:
    """Name-based secret detection guesses; the registry states it.

    A key called `oauth.client_secret` is obviously a secret, but
    `ldap.bind_credentials` is not obviously anything, and guessing wrongly either
    leaks a value or encrypts one that then cannot be searched.
    """
    plain = registry.register(ConfigKey('ldap.host', type=str, default='', section=Section.AUTHENTICATION))
    secret = registry.register(
        ConfigKey('ldap.bind_password', type=str, default='', section=Section.AUTHENTICATION, secret=True)
    )

    assert plain.secret is False
    assert secret.secret is True
    assert [key.name for key in registry.secrets()] == ['ldap.bind_password']


def test_keys_can_be_listed_by_section(registry: Registry) -> None:
    registry.register(ConfigKey('auth.a', type=bool, default=False, section=Section.AUTHENTICATION))
    registry.register(ConfigKey('auth.b', type=bool, default=False, section=Section.AUTHENTICATION))
    registry.register(ConfigKey('privacy.c', type=bool, default=False, section=Section.PRIVACY))

    assert [key.name for key in registry.by_section(Section.AUTHENTICATION)] == ['auth.a', 'auth.b']
    assert [key.name for key in registry.by_section(Section.PRIVACY)] == ['privacy.c']


def test_namespace_listing_is_prefix_scoped(registry: Registry) -> None:
    registry.register(ConfigKey('privacy.redaction.enabled', type=bool, default=False, section=Section.PRIVACY))
    registry.register(ConfigKey('privacy.redaction.threshold', type=float, default=0.5, section=Section.PRIVACY))
    registry.register(ConfigKey('privacy.audit.days', type=int, default=30, section=Section.PRIVACY))

    names = [key.name for key in registry.by_namespace('privacy.redaction')]

    assert names == ['privacy.redaction.enabled', 'privacy.redaction.threshold']


def test_defaults_document_is_built_from_the_registry(registry: Registry) -> None:
    """One source of truth, rendered — never a second dictionary to maintain."""
    registry.register(ConfigKey('general.name', type=str, default='SIMQX', section=Section.GENERAL))
    registry.register(ConfigKey('general.count', type=int, default=3, section=Section.GENERAL))

    assert registry.defaults() == {'general.name': 'SIMQX', 'general.count': 3}


def test_lock_class_is_declared_per_key(registry: Registry) -> None:
    """Deployment profiles (P8) enforce locks; the registry declares them now.

    Shape-based classification rather than a key blocklist: the inherited system
    tried to maintain a list against ~430 keys and it rotted.
    """
    engine = registry.register(
        ConfigKey(
            'inference.engine',
            type=str,
            default='local',
            section=Section.INFERENCE,
            lock_class=LockClass.ENGINE_SELECTOR,
        )
    )
    endpoint = registry.register(
        ConfigKey(
            'inference.base_url',
            type=str,
            default='',
            section=Section.INFERENCE,
            lock_class=LockClass.ENDPOINT,
        )
    )

    assert engine.lock_class is LockClass.ENGINE_SELECTOR
    assert endpoint.lock_class is LockClass.ENDPOINT
    assert {key.name for key in registry.by_lock_class(LockClass.ENDPOINT)} == {'inference.base_url'}


def test_registry_is_iterable_and_sized(registry: Registry) -> None:
    registry.register(ConfigKey('general.a', type=bool, default=False, section=Section.GENERAL))
    registry.register(ConfigKey('general.b', type=bool, default=False, section=Section.GENERAL))

    assert len(registry) == 2
    assert sorted(key.name for key in registry) == ['general.a', 'general.b']
