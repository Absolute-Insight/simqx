"""Identity schema: accounts, credentials, keys, groups, grants, revocations.

Two decisions here are worth reading before changing anything.

**Role and state are separate.** The inherited model made `pending` a role, so an
unverified account had no role at all and every authorisation check special-cased
it. A suspended sysadmin is still the sysadmin; lifecycle and authority are
different questions.

**The single sysadmin is a database constraint.** P0's verification list asks that
*the database* refuse a second one, because an invariant enforced in application
code holds only until the next migration, maintenance script, or service method
forgets. A partial unique index cannot be forgotten.
"""

import uuid
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import CITEXT, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from simqx.core.db import Base, TimestampMixin, UuidPrimaryKeyMixin


def _enum(enum_type: type[StrEnum], name: str) -> Enum:
    """A VARCHAR column with a CHECK constraint, not a native PostgreSQL enum.

    Two reasons. The database validates the value, so an invalid role cannot be
    written by any path — the same argument as the single-sysadmin index. And adding
    a member later alters a CHECK constraint rather than mutating a type, which is a
    migration that can be reviewed and reversed.

    `values_callable` stores the member *values* rather than their Python names, so
    what is in the column is what the API speaks.
    """
    return Enum(
        enum_type,
        name=name,
        native_enum=False,
        # Not the default: SQLAlchemy stopped emitting the CHECK constraint by
        # default in 1.4, so without this the column is an unconstrained VARCHAR and
        # the validation this helper exists for silently does not happen.
        create_constraint=True,
        length=32,
        values_callable=lambda members: [member.value for member in members],
    )


class Role(StrEnum):
    """Authority. Exactly one sysadmin per deployment, enforced by the schema."""

    SYSADMIN = 'sysadmin'
    SUBADMIN = 'subadmin'
    USER = 'user'


class AccountState(StrEnum):
    """Lifecycle, orthogonal to role."""

    ACTIVE = 'active'
    #: Provisioned but not yet usable — awaiting approval or a first sign-in.
    PENDING = 'pending'
    DISABLED = 'disabled'


class PrincipalType(StrEnum):
    USER = 'user'
    GROUP = 'group'
    #: Anyone who can reach the resource. Carries no principal id.
    PUBLIC = 'public'


class GrantedPermission(StrEnum):
    READ = 'read'
    WRITE = 'write'


class Account(UuidPrimaryKeyMixin, TimestampMixin, Base):
    """A person.

    Email is `citext`, so uniqueness is case-insensitive in the database rather
    than by convention in whichever code path happens to lowercase first.
    """

    __tablename__ = 'account'
    __table_args__ = (
        # The single-sysadmin invariant. Partial, so subadmins and users are
        # unconstrained, and the slot frees when the role changes — handing over
        # must not require deleting an account.
        Index(
            'uq_account_single_sysadmin',
            'role',
            unique=True,
            postgresql_where=text("role = 'sysadmin'"),
        ),
        Index('ix_account_state_role', 'state', 'role'),
    )

    email: Mapped[str] = mapped_column(CITEXT(), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    role: Mapped[Role] = mapped_column(_enum(Role, 'role'), nullable=False, default=Role.USER)
    state: Mapped[AccountState] = mapped_column(
        _enum(AccountState, 'account_state'), nullable=False, default=AccountState.ACTIVE
    )

    #: How a provisioning system names this account. Unique, because two accounts
    #: claiming one external identity would make every later sync ambiguous.
    scim_external_id: Mapped[str | None] = mapped_column(String(255), nullable=True, unique=True)

    avatar_url: Mapped[str | None] = mapped_column(Text(), nullable=True)
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    locale: Mapped[str | None] = mapped_column(String(16), nullable=True)

    #: JSON column, justified (ENGINEERING.md §5): per-account interface
    #: preferences are an open-ended document owned by the frontend, and no
    #: authorisation or query decision reads them. Anything the backend must
    #: reason about gets a typed column.
    preferences: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict)

    #: Written out of band and throttled: authentication must not add a write to
    #: every request just to keep a presence timestamp fresh.
    last_active_at: Mapped[Any | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: Any token issued at or before this instant is rejected. Set on sign-out
    #: everywhere, on a role or state change, and on OIDC back-channel logout.
    tokens_revoked_before: Mapped[Any | None] = mapped_column(DateTime(timezone=True), nullable=True)

    credential: Mapped[Credential | None] = relationship(
        back_populates='account', cascade='all, delete-orphan', uselist=False
    )
    api_keys: Mapped[list[ApiKey]] = relationship(back_populates='account', cascade='all, delete-orphan')
    memberships: Mapped[list[GroupMember]] = relationship(back_populates='account', cascade='all, delete-orphan')
    sections: Mapped[list[SubadminSection]] = relationship(back_populates='account', cascade='all, delete-orphan')
    revocations: Mapped[list[SessionRevocation]] = relationship(back_populates='account', cascade='all, delete-orphan')

    def __repr__(self) -> str:
        return f'Account(id={self.id!r}, role={self.role!r}, state={self.state!r})'


class Credential(UuidPrimaryKeyMixin, TimestampMixin, Base):
    """A password, stored as an argon2id hash.

    A separate table from the account: an account may exist with no password at all
    (provisioned by SCIM, or authenticating only through OIDC), and keeping the hash
    out of the row that every request loads means it is not carried around by
    accident.
    """

    __tablename__ = 'credential'
    __table_args__ = (UniqueConstraint('account_id', name='uq_credential_account_id'),)

    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('account.id', ondelete='CASCADE'), nullable=False)
    password_hash: Mapped[str] = mapped_column(Text(), nullable=False)
    rotated_at: Mapped[Any | None] = mapped_column(DateTime(timezone=True), nullable=True)

    account: Mapped[Account] = relationship(back_populates='credential')

    def __repr__(self) -> str:
        return f'Credential(account_id={self.account_id!r})'


class ApiKey(UuidPrimaryKeyMixin, TimestampMixin, Base):
    """A named API key, hashed at rest.

    There is deliberately nowhere to store the key itself. The inherited design kept
    it in plaintext and served it back from an endpoint, which makes every copy of
    the database a copy of every user's credentials.

    The prefix is stored in the clear so a presented key can be located in one
    indexed lookup; the remainder is verified against the hash.
    """

    __tablename__ = 'api_key'
    __table_args__ = (
        UniqueConstraint('key_prefix', name='uq_api_key_key_prefix'),
        Index('ix_api_key_account_id', 'account_id'),
    )

    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('account.id', ondelete='CASCADE'), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(32), nullable=False)
    key_hash: Mapped[str] = mapped_column(Text(), nullable=False)
    expires_at: Mapped[Any | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[Any | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False)

    #: Optional path allowlist, matched against the raw ASGI path so a spoofed host
    #: header cannot widen it.
    allowed_paths: Mapped[list[str]] = mapped_column(JSONB(), nullable=False, default=list)

    account: Mapped[Account] = relationship(back_populates='api_keys')

    def __repr__(self) -> str:
        return f'ApiKey(id={self.id!r}, name={self.name!r}, prefix={self.key_prefix!r})'


class Group(UuidPrimaryKeyMixin, TimestampMixin, Base):
    """A set of accounts, carrying a permission document.

    Group documents merge most-permissively over the instance defaults, so a group
    can only ever grant. That is a hard invariant rather than an accident of the
    merge, and it is why subadmin sections are rows elsewhere instead of leaves here.
    """

    __tablename__ = 'group'
    __table_args__ = (UniqueConstraint('name', name='uq_group_name'),)

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text(), nullable=False, default='')

    #: JSON column, justified (ENGINEERING.md §5): the permission document is a
    #: nested boolean tree whose shape comes from the configuration registry, and it
    #: is validated against that registry on write. A table of leaves would make
    #: every resolution a join over dozens of rows to rebuild one document.
    permissions: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict)

    members: Mapped[list[GroupMember]] = relationship(back_populates='group', cascade='all, delete-orphan')

    def __repr__(self) -> str:
        return f'Group(id={self.id!r}, name={self.name!r})'


class GroupMember(UuidPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = 'group_member'
    __table_args__ = (
        UniqueConstraint('group_id', 'account_id', name='uq_group_member_group_id_account_id'),
        Index('ix_group_member_account_id', 'account_id'),
    )

    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('group.id', ondelete='CASCADE'), nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('account.id', ondelete='CASCADE'), nullable=False)

    group: Mapped[Group] = relationship(back_populates='members')
    account: Mapped[Account] = relationship(back_populates='memberships')


class SubadminSection(UuidPrimaryKeyMixin, TimestampMixin, Base):
    """One administrative section a subadmin may reach.

    Rows rather than permission-document leaves, deliberately: the document merges
    most-permissively across a member's groups, so a section expressed there could be
    granted to a subadmin by adding them to a group. These rows are written by the
    sysadmin only.
    """

    __tablename__ = 'subadmin_section'
    __table_args__ = (UniqueConstraint('account_id', 'section', name='uq_subadmin_section_account_id_section'),)

    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('account.id', ondelete='CASCADE'), nullable=False)
    section: Mapped[str] = mapped_column(String(64), nullable=False)

    account: Mapped[Account] = relationship(back_populates='sections')

    def __repr__(self) -> str:
        return f'SubadminSection(account_id={self.account_id!r}, section={self.section!r})'


class AccessGrant(UuidPrimaryKeyMixin, TimestampMixin, Base):
    """Who may reach a resource, and how.

    The platform-wide access-control table. It ships with identity because identity
    owns it; its first consumers arrive with the platform services. No grants at all
    means owner-only, which is why absence is the safe default rather than a special
    "private" row.

    Two partial unique indexes rather than one constraint: a public grant carries no
    principal id, and NULL is not equal to itself, so a single unique tuple would
    happily accept the same public grant twice.
    """

    __tablename__ = 'access_grant'
    __table_args__ = (
        Index(
            'uq_access_grant_principal',
            'resource_type',
            'resource_id',
            'principal_type',
            'principal_id',
            'permission',
            unique=True,
            postgresql_where=text('principal_id IS NOT NULL'),
        ),
        Index(
            'uq_access_grant_public',
            'resource_type',
            'resource_id',
            'permission',
            unique=True,
            postgresql_where=text('principal_id IS NULL'),
        ),
        Index('ix_access_grant_resource', 'resource_type', 'resource_id'),
        Index('ix_access_grant_principal_lookup', 'principal_type', 'principal_id'),
    )

    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    principal_type: Mapped[PrincipalType] = mapped_column(_enum(PrincipalType, 'principal_type'), nullable=False)
    #: Null for a public grant. Not a foreign key: the principal is an account or a
    #: group depending on `principal_type`, and the grant service resolves it.
    principal_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    permission: Mapped[GrantedPermission] = mapped_column(
        _enum(GrantedPermission, 'granted_permission'), nullable=False
    )

    def __repr__(self) -> str:
        return (
            f'AccessGrant({self.resource_type}:{self.resource_id} '
            f'{self.principal_type}:{self.principal_id} {self.permission})'
        )


class SessionRevocation(UuidPrimaryKeyMixin, TimestampMixin, Base):
    """A token invalidated before its expiry.

    In PostgreSQL rather than only in Valkey. The inherited system kept revocations in
    its cache alone and degraded silently when it was absent, so signing out left the
    token valid until expiry and nothing reported it. Valkey remains the read-through
    cache; the durable answer lives here.
    """

    __tablename__ = 'session_revocation'
    __table_args__ = (
        UniqueConstraint('token_id', name='uq_session_revocation_token_id'),
        Index('ix_session_revocation_expires_at', 'expires_at'),
    )

    token_id: Mapped[str] = mapped_column(String(64), nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('account.id', ondelete='CASCADE'), nullable=False)
    reason: Mapped[str] = mapped_column(String(64), nullable=False)
    #: When the token would have expired anyway; rows past this are prunable.
    expires_at: Mapped[Any | None] = mapped_column(DateTime(timezone=True), nullable=True)

    account: Mapped[Account] = relationship(back_populates='revocations')

    def __repr__(self) -> str:
        return f'SessionRevocation(token_id={self.token_id!r}, reason={self.reason!r})'


__all__ = [
    'AccessGrant',
    'Account',
    'AccountState',
    'ApiKey',
    'Credential',
    'GrantedPermission',
    'Group',
    'GroupMember',
    'PrincipalType',
    'Role',
    'SessionRevocation',
    'SubadminSection',
]
