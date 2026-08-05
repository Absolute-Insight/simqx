"""SIMQX's declared configuration keys.

Every key the product reads is declared here, once. Adding a setting means adding a
line to this module; nothing else — no form-to-key table, no response model field,
no defaults dictionary — has to be kept in step, which is the failure the registry
exists to prevent.

Later sub-projects extend this by calling `register_*` from their own modules; the
application composes them at startup.
"""

from simqx.core.config.registry import ConfigKey, LockClass, Registry, Section
from simqx.core.security.passwords import MIN_PASSWORD_LENGTH


def register_core_keys(registry: Registry) -> Registry:
    """General deployment identity and behaviour."""
    registry.register(
        ConfigKey(
            'general.deployment_name',
            type=str,
            default='SIMQX',
            section=Section.GENERAL,
            description='Name shown in the interface and in notifications.',
        )
    )
    registry.register(
        ConfigKey(
            'general.support_email',
            type=str,
            default='',
            section=Section.GENERAL,
            description='Address offered to users who cannot sign in.',
        )
    )
    return registry


def register_authentication_keys(registry: Registry) -> Registry:
    """Sign-in behaviour, session lifetime, and the password policy.

    Signup is deliberately absent: SIMQX has no public self-registration surface at
    all, so there is no switch that could accidentally enable one. Accounts arrive
    from the sysadmin, from SCIM, or from OIDC just-in-time provisioning, each
    switchable in its own right.
    """
    registry.register(
        ConfigKey(
            'authentication.session_lifetime',
            type=str,
            default='7d',
            section=Section.AUTHENTICATION,
            description='How long a session token stays valid: a count and a unit such as "12h" or "7d", '
            'or "-1" for no expiry. Rejected on save if malformed.',
        )
    )
    registry.register(
        ConfigKey(
            'authentication.password_min_length',
            type=int,
            default=MIN_PASSWORD_LENGTH,
            section=Section.AUTHENTICATION,
            description='Minimum password length.',
        )
    )
    registry.register(
        ConfigKey(
            'authentication.password_pattern',
            type=str,
            default='',
            section=Section.AUTHENTICATION,
            description='Optional regular expression every password must match. Empty means no pattern.',
        )
    )
    registry.register(
        ConfigKey(
            'authentication.password_pattern_hint',
            type=str,
            default='',
            section=Section.AUTHENTICATION,
            description='Human-readable description of the pattern, shown when a password is rejected.',
        )
    )
    registry.register(
        ConfigKey(
            'authentication.signin_attempts_per_email',
            type=int,
            default=10,
            section=Section.AUTHENTICATION,
            description='Sign-in attempts allowed per email address within the window, '
            'sized against brute force on one account.',
        )
    )
    registry.register(
        ConfigKey(
            'authentication.signin_attempts_per_address',
            type=int,
            default=200,
            section=Section.AUTHENTICATION,
            description='Sign-in attempts allowed per client address within the window. Deliberately loose: '
            'an office behind one address must not lock itself out, while password spraying still trips it.',
        )
    )
    registry.register(
        ConfigKey(
            'authentication.signin_attempt_window_seconds',
            type=int,
            default=900,
            section=Section.AUTHENTICATION,
            description='Window over which sign-in attempts are counted.',
        )
    )
    registry.register(
        ConfigKey(
            'authentication.oidc_enabled',
            type=bool,
            default=False,
            section=Section.AUTHENTICATION,
            lock_class=LockClass.ENGINE_SELECTOR,
            description='Whether single sign-on is offered.',
        )
    )
    registry.register(
        ConfigKey(
            'authentication.oidc_issuer',
            type=str,
            default='',
            section=Section.AUTHENTICATION,
            lock_class=LockClass.ENDPOINT,
            description='OpenID Provider issuer URL.',
        )
    )
    registry.register(
        ConfigKey(
            'authentication.oidc_client_id',
            type=str,
            default='',
            section=Section.AUTHENTICATION,
            description='OAuth client identifier.',
        )
    )
    registry.register(
        ConfigKey(
            'authentication.oidc_client_secret',
            type=str,
            default='',
            section=Section.AUTHENTICATION,
            secret=True,
            lock_class=LockClass.CREDENTIAL,
            description='OAuth client secret.',
        )
    )
    return registry


def register_identity_keys(registry: Registry) -> Registry:
    registry.register(
        ConfigKey(
            'identity.api_keys_enabled',
            type=bool,
            default=True,
            section=Section.IDENTITY,
            description='Whether users may hold API keys at all. Turning this off stops existing keys '
            'working immediately, because the switch is checked on every request.',
        )
    )
    registry.register(
        ConfigKey(
            'identity.scim_enabled',
            type=bool,
            default=False,
            section=Section.IDENTITY,
            description='Whether an identity provider may provision accounts over SCIM. '
            'Off by default, and a deployment with it off does not advertise that it could.',
        )
    )
    registry.register(
        ConfigKey(
            'identity.scim_token',
            type=str,
            default='',
            section=Section.IDENTITY,
            secret=True,
            lock_class=LockClass.CREDENTIAL,
            description='Bearer token the provisioning system presents. Compared in constant time.',
        )
    )
    registry.register(
        ConfigKey(
            'identity.default_group',
            type=str,
            default='',
            section=Section.IDENTITY,
            description='Group new accounts join automatically. Empty means none.',
        )
    )
    return registry


def register_observability_keys(registry: Registry) -> Registry:
    registry.register(
        ConfigKey(
            'observability.audit_level',
            type=str,
            default='metadata',
            section=Section.OBSERVABILITY,
            description='How much of each mutating request the audit trail records: '
            '"none", "metadata", "request", or "request_response".',
        )
    )
    return registry


def register_integration_keys(registry: Registry) -> Registry:
    """Event webhooks: the master switch, and the budget one delivery may spend.

    The endpoints themselves are rows, not settings — they have filters, an audience and a
    lifecycle, which a key cannot express. What lives here is what applies to all of them.
    """
    registry.register(
        ConfigKey(
            'integration.webhooks_enabled',
            type=bool,
            default=False,
            section=Section.INTEGRATION,
            description=(
                'Whether configured endpoints receive events. Off by default: a deployment '
                'that has not decided where its events go should not be sending them anywhere.'
            ),
        )
    )
    registry.register(
        ConfigKey(
            'integration.webhook_timeout_seconds',
            type=int,
            default=10,
            section=Section.INTEGRATION,
            description=(
                'How long one delivery attempt may take. A slow endpoint is retried by the '
                'worker rather than waited on, so this bounds the attempt and not the event.'
            ),
        )
    )
    return registry


def build_registry() -> Registry:
    """The registry the application runs with."""
    registry = Registry()
    register_core_keys(registry)
    register_authentication_keys(registry)
    register_identity_keys(registry)
    register_integration_keys(registry)
    register_observability_keys(registry)
    return registry


__all__ = [
    'build_registry',
    'register_authentication_keys',
    'register_core_keys',
    'register_identity_keys',
    'register_integration_keys',
    'register_observability_keys',
]
