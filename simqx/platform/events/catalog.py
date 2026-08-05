"""Every event SIMQX can record or publish, declared once.

The catalog is the contract: publishing a name that is not declared here raises, so an
event cannot be invented at a call site and then be missing from whatever reads the trail.

It lives in `platform/events` rather than `platform/audit` because the audit trail is one
of its readers and no longer the only one. P2 adds admin webhooks and a transactional
outbox that projects a read model, and a second registry beside this one would drift —
"publishing an unknown name raises" only means something while there is one list.

**Payloads carry metadata only.** Counts, field names, identifiers, outcomes — never message
content, never a credential, never a personal detail beyond the subject's own identifier.
That rule comes from the redaction work, where the same discipline is a legal obligation
rather than a preference: an audit trail that records what it was protecting is a second copy
of the thing it was protecting. A test walks every declaration here looking for a field name
that suggests content, so the rule is enforced rather than remembered.
"""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

from simqx.core.errors import ValidationFailedError


class Source(StrEnum):
    """Where an event came from. Answers "who did this" when there is no actor."""

    API = 'api'
    ADMIN = 'admin'
    OIDC = 'oidc'
    SCIM = 'scim'
    SYSTEM = 'system'


@dataclass(frozen=True, slots=True)
class EventType:
    """A declared event.

    ``fields`` names what the payload may carry. Declaring them means the metadata-only rule
    can be checked against the declaration rather than against whatever a call site happened
    to pass.

    ``projectable`` marks an event a read model is built from. Those go to the transactional
    outbox in the publishing transaction rather than to a sink afterwards, because a
    projection that misses an event is silently wrong until somebody rebuilds it — the
    difference between at-least-once and best-effort, decided per event rather than per call
    site. Nothing in P1's families is projectable; P7's sales entities are.
    """

    name: str
    subject: str
    description: str
    fields: tuple[str, ...] = field(default_factory=tuple)
    projectable: bool = False

    @property
    def resource(self) -> str:
        """The `resource` half of `resource.operation`."""
        return self.name.split('.', 1)[0]

    @property
    def operation(self) -> str:
        return self.name.split('.', 1)[1]

    @property
    def message(self) -> str:
        """A human line, derived rather than declared twice.

        Every event already carries a description; a separate message field would be a
        second place to update and a first place to forget. `account.role_changed` reads
        as "account role changed", which is what a webhook consumer wants in a list.
        """
        return f'{self.resource} {self.operation.replace("_", " ")}'


def _event(name: str, subject: str, description: str, *fields: str, projectable: bool = False) -> EventType:
    return EventType(
        name=name,
        subject=subject,
        description=description,
        fields=fields,
        projectable=projectable,
    )


#: Declared events, by name. Grouped by the resource they concern.
CATALOG: Final[dict[str, EventType]] = {
    event.name: event
    for event in (
        # -- authentication ---------------------------------------------------
        _event('auth.signed_in', 'account', 'An account authenticated successfully.', 'method'),
        _event(
            'auth.sign_in_failed',
            'account',
            'An authentication attempt failed. The reason is recorded as a category, never as '
            'the credential that was tried.',
            'reason',
            'method',
        ),
        _event('auth.signed_out', 'account', 'A session was ended by its holder.', 'session_count'),
        _event('auth.rate_limited', 'account', 'An authentication attempt was refused as too frequent.', 'dimension'),
        _event('auth.sessions_revoked', 'account', 'Every session an account held was invalidated.', 'reason'),
        # -- accounts ---------------------------------------------------------
        _event('account.created', 'account', 'An account was created.', 'role', 'state'),
        _event('account.role_changed', 'account', "An account's role changed.", 'from_role', 'to_role'),
        _event('account.state_changed', 'account', "An account's state changed.", 'from_state', 'to_state'),
        _event('account.password_changed', 'account', "An account's password was replaced.", 'self_service'),
        _event(
            'account.deleted',
            'account',
            'An account was deleted, after every deletion hook succeeded.',
            'hooks',
            'role',
        ),
        _event(
            'account.deletion_aborted',
            'account',
            'A deletion was abandoned because a hook failed, so the account and its data remain.',
            'hook',
        ),
        # -- administrative reach ---------------------------------------------
        _event('subadmin.section_granted', 'account', 'A subadmin was given an administrative section.', 'section'),
        _event('subadmin.section_revoked', 'account', 'An administrative section was taken away.', 'section'),
        _event('sysadmin.created', 'account', 'The deployment was claimed.', ''),
        _event(
            'sysadmin.recovered',
            'account',
            "The sysadmin's password was replaced through the recovery path, and every session "
            'it held was invalidated.',
            '',
        ),
        # -- groups -----------------------------------------------------------
        _event('group.created', 'group', 'A group was created.', 'has_permissions'),
        _event('group.deleted', 'group', 'A group was deleted.', 'member_count'),
        _event(
            'group.permissions_changed',
            'group',
            "A group's permission document was replaced, invalidating its members' sessions.",
            'granted_count',
            'member_count',
        ),
        _event('group.member_added', 'group', 'An account joined a group.', 'account_id'),
        _event('group.member_removed', 'group', 'An account left a group.', 'account_id'),
        # -- sharing ----------------------------------------------------------
        _event(
            'grants.replaced',
            'resource',
            'The grants on a resource were replaced. Counts only: which principals hold access is a fact about people.',
            'resource_type',
            'granted_count',
            'filtered_count',
        ),
        # -- configuration ----------------------------------------------------
        _event(
            'config.changed',
            'config',
            'A configuration key was written. The key is recorded; the value is not, because a '
            'value may be a credential.',
            'config_key',
            'section',
        ),
        _event('config.imported', 'config', 'Configuration was restored.', 'applied_count', 'skipped_count'),
        _event('config.locked_write_refused', 'config', 'A write was refused by the deployment profile.', 'config_key'),
        # -- provisioning -----------------------------------------------------
        _event('scim.user_created', 'account', 'A provisioning system created an account.', 'active'),
        _event('scim.user_updated', 'account', 'A provisioning system updated an account.', 'changed_fields'),
        _event('scim.user_deleted', 'account', 'A provisioning system deprovisioned an account.', ''),
        _event(
            'scim.administrator_untouched',
            'account',
            "A provisioning system's active flag was ignored because the account holds administrative access.",
            'role',
        ),
        _event(
            'scim.group_members_replaced',
            'group',
            "A provisioning system replaced a group's membership.",
            'added',
            'removed',
        ),
        # -- single sign-on ---------------------------------------------------
        _event('oidc.signed_in', 'account', 'An account authenticated through single sign-on.', 'provisioned'),
        _event('oidc.rejected', 'account', 'A single sign-on attempt was refused.', 'reason'),
        _event('oidc.backchannel_logout', 'account', "A provider ended an account's sessions.", ''),
        # -- system -----------------------------------------------------------
        _event('system.started', 'deployment', 'The application began serving.', 'workers', 'migrated'),
        _event('system.migrated', 'deployment', 'The schema was brought to head.', 'revision'),
    )
}

#: Field-name fragments that would mean a payload is carrying content rather than metadata.
#: Checked against every declaration by a test, so the rule is enforced and not remembered.
FORBIDDEN_FIELD_FRAGMENTS: Final = frozenset(
    {
        'password',
        'secret',
        'token',
        'credential',
        'content',
        'message',
        'body',
        'text',
        'prompt',
        'email',
        'phone',
        'address',
        'value',
    }
)


def get(name: str) -> EventType:
    """The declaration for an event, or a refusal.

    Refusing an undeclared name is what makes the catalog a contract rather than a list:
    an event invented at a call site cannot go missing from what reads the trail.
    """
    try:
        return CATALOG[name]
    except KeyError:
        raise ValidationFailedError(
            f'{name!r} is not a declared audit event. Declare it in the catalog, with the '
            'metadata fields its payload may carry.'
        ) from None


__all__ = ['CATALOG', 'FORBIDDEN_FIELD_FRAGMENTS', 'EventType', 'Source', 'get']
