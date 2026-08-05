"""The audit plane.

The most important test here is the one that reads the catalog rather than the code: it walks
every declared event looking for a field name that would mean the payload carries content
rather than metadata. That rule comes from the redaction work, where it is a legal obligation
— an audit trail that records what it was protecting is a second copy of the thing it was
protecting — and a rule nothing checks is a rule that erodes.
"""

import datetime as dt
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from simqx.core.errors import ValidationFailedError
from simqx.platform.audit.middleware import AuditLevel, should_audit
from simqx.platform.audit.models import AuditEvent
from simqx.platform.audit.service import AuditService, RequestContext
from simqx.platform.events import catalog

# -- the catalog as a contract ------------------------------------------------


def test_no_declared_event_may_carry_content() -> None:
    """Metadata only, checked against the declarations.

    Every field name in the catalog is examined for anything suggesting a value rather than a
    fact about a value. Adding a field called `message` or `password` fails here, which is the
    point: the rule is enforced at the declaration, before any call site can use it.
    """
    offenders: list[str] = []
    for event in catalog.CATALOG.values():
        for name in event.fields:
            lowered = name.lower()
            if any(fragment in lowered for fragment in catalog.FORBIDDEN_FIELD_FRAGMENTS):
                offenders.append(f'{event.name}.{name}')

    assert offenders == [], f'these payload fields would record content, not metadata: {offenders}'


def test_every_event_declares_a_subject_and_a_description() -> None:
    """An event nobody can explain is an event nobody will interpret later."""
    for event in catalog.CATALOG.values():
        assert event.subject, f'{event.name} has no subject'
        assert event.description.endswith('.'), f'{event.name} has no description'


def test_event_names_are_namespaced() -> None:
    for name in catalog.CATALOG:
        assert '.' in name, f'{name} is not namespaced'
        assert name.islower(), f'{name} is not lowercase'


def test_an_undeclared_event_cannot_be_looked_up() -> None:
    """The catalog is a contract, not a suggestion."""
    with pytest.raises(ValidationFailedError, match='not a declared audit event'):
        catalog.get('account.mysteriously_changed')


def test_the_events_p1_actually_records_are_declared() -> None:
    for name in (
        'auth.signed_in',
        'auth.sign_in_failed',
        'auth.signed_out',
        'sysadmin.created',
        'sysadmin.recovered',
        'account.created',
        'account.role_changed',
        'account.deleted',
        'account.deletion_aborted',
        'subadmin.section_granted',
        'group.permissions_changed',
        'grants.replaced',
        'config.changed',
        'scim.user_created',
        'scim.administrator_untouched',
        'oidc.signed_in',
    ):
        assert name in catalog.CATALOG


# -- what gets audited --------------------------------------------------------


@pytest.mark.parametrize(
    ('method', 'path', 'level', 'expected'),
    [
        ('POST', '/api/v1/auth/sign-in', AuditLevel.NONE, True),
        ('POST', '/api/v1/auth/sign-out', AuditLevel.NONE, True),
        ('POST', '/api/v1/auth/setup', AuditLevel.NONE, True),
        ('GET', '/api/v1/auth/oidc/callback', AuditLevel.NONE, True),
        ('POST', '/api/v1/accounts', AuditLevel.METADATA, True),
        ('DELETE', '/api/v1/accounts/x', AuditLevel.METADATA, True),
        ('GET', '/api/v1/accounts', AuditLevel.METADATA, False),
        ('POST', '/api/v1/accounts', AuditLevel.NONE, False),
        ('GET', '/api/v1/health/live', AuditLevel.METADATA, False),
        ('POST', '/api/v1/schema/whatever', AuditLevel.METADATA, False),
    ],
)
def test_which_requests_are_recorded(method: str, path: str, level: AuditLevel, expected: bool) -> None:
    """Authentication is always recorded, whatever the level.

    A refused sign-in is where an investigation starts, and it happens before there is an
    authenticated caller to attribute it to — so it cannot be left to a setting. Health checks
    and schema reads are never recorded, because they would bury everything that matters.
    """
    assert should_audit(method=method, path=path, level=level) is expected


# -- writing and reading ------------------------------------------------------

pytestmark = pytest.mark.postgres


@pytest.fixture
def audit(engine: AsyncEngine, migrated: str) -> AuditService:
    from simqx.core.db import create_session_factory

    return AuditService(create_session_factory(engine))


async def test_recording_and_reading_back(audit: AuditService, session: AsyncSession) -> None:
    subject = str(uuid.uuid7())

    await audit.record(
        'account.created',
        source=catalog.Source.ADMIN,
        subject_id=subject,
        data={'role': 'user', 'state': 'active'},
        context=RequestContext(method='POST', path='/api/v1/accounts', status=201, client_address='198.51.100.7'),
    )

    row = (await session.execute(select(AuditEvent))).scalar_one()
    assert row.event == 'account.created'
    assert row.subject_type == 'account'
    assert row.subject_id == subject
    assert row.data == {'role': 'user', 'state': 'active'}
    assert row.status == 201
    assert row.occurred_at is not None


async def test_undeclared_fields_are_dropped_not_stored(audit: AuditService, session: AsyncSession) -> None:
    """A call site cannot widen the trail by passing something extra.

    Dropping rather than refusing: the part that was right is still worth recording, and the
    dropped names are logged so the mistake is visible.
    """
    await audit.record(
        'account.created',
        subject_id=str(uuid.uuid7()),
        data={'role': 'user', 'password': 'hunter2', 'note': 'should not be here'},
    )

    row = (await session.execute(select(AuditEvent))).scalar_one()
    assert row.data == {'role': 'user'}
    assert 'hunter2' not in str(row.data)


async def test_an_undeclared_event_raises_before_anything_is_written(
    audit: AuditService, session: AsyncSession
) -> None:
    with pytest.raises(ValidationFailedError):
        await audit.record('account.invented_here', subject_id='x')

    assert (await session.execute(select(AuditEvent))).all() == []


async def test_a_failure_to_record_does_not_fail_the_operation(engine: AsyncEngine, migrated: str) -> None:
    """A visible gap in the trail beats an outage caused by the trail.

    A sign-in that fails because the audit table was briefly unreachable is worse than a
    missing row: the row is missing in a way the log line shows, and the outage is visible to
    everyone.
    """
    from sqlalchemy.ext.asyncio import async_sessionmaker

    class Broken(async_sessionmaker):  # type: ignore[type-arg]
        def __call__(self, *args: object, **kwargs: object):
            raise RuntimeError('the audit table is unreachable')

    service = AuditService(Broken())

    await service.record('auth.signed_in', subject_id='x', data={'method': 'password'})


async def test_the_actor_label_outlives_the_account(audit: AuditService, session: AsyncSession) -> None:
    """The trail is read after an account is gone, which is when it matters most.

    The identifier is nulled by the foreign key; the label is kept, so the record still says
    who did it.
    """
    from simqx.platform.identity.models import Account

    actor = Account(email='admin@example.com', display_name='Admin')
    session.add(actor)
    await session.commit()

    await audit.record(
        'account.deleted',
        actor_id=actor.id,
        actor_label=actor.email,
        subject_id=str(uuid.uuid7()),
        data={'role': 'user', 'hooks': ['voiceprints']},
    )

    await session.delete(actor)
    await session.commit()

    row = (await session.execute(select(AuditEvent))).scalar_one()
    await session.refresh(row)
    assert row.actor_id is None
    assert row.actor_label == 'admin@example.com'


async def test_querying_filters_and_orders_newest_first(audit: AuditService) -> None:
    """Newest first, because that is the order an investigation reads in."""
    subject = str(uuid.uuid7())
    await audit.record('account.created', subject_id=subject, data={'role': 'user'})
    await audit.record('account.role_changed', subject_id=subject, data={'to_role': 'subadmin'})
    await audit.record('account.created', subject_id=str(uuid.uuid7()), data={'role': 'user'})

    for_subject = await audit.query(subject_id=subject)
    by_event = await audit.query(event='account.created')

    assert [row.event for row in for_subject] == ['account.role_changed', 'account.created']
    assert len(by_event) == 2


async def test_querying_since_a_moment(audit: AuditService) -> None:
    await audit.record('account.created', subject_id='old', data={'role': 'user'})
    boundary = dt.datetime.now(dt.UTC)
    await audit.record('account.created', subject_id='new', data={'role': 'user'})

    recent = await audit.query(since=boundary)

    assert [row.subject_id for row in recent] == ['new']


async def test_pruning_removes_what_retention_no_longer_covers(audit: AuditService) -> None:
    """A trail kept forever is its own liability: it is a growing record about people."""
    await audit.record('account.created', subject_id='x', data={'role': 'user'})

    removed = await audit.prune(older_than=dt.datetime.now(dt.UTC) + dt.timedelta(seconds=1))

    assert removed == 1
    assert await audit.query() == []


async def test_the_query_limit_is_bounded(audit: AuditService) -> None:
    """An unbounded limit is a way to turn one request into a whole-table read."""
    for index in range(5):
        await audit.record('account.created', subject_id=str(index), data={'role': 'user'})

    assert len(await audit.query(limit=2)) == 2
    assert len(await audit.query(limit=10_000)) == 5
    assert len(await audit.query(limit=0)) == 1
