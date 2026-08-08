"""The request-level audit trail.

Every mutating request, recorded with who made it and what came back. Authentication
endpoints are always recorded whatever the level, including the ones that failed — a refused
sign-in is exactly the event an investigation starts from, and it happens before there is an
authenticated caller to attribute it to.

Bodies are never recorded. The inherited middleware could capture request and response bodies
at higher levels and masked passwords with a regular expression, which is a losing position:
the interesting endpoints carry personal data in every field, and a masking pattern only
removes what someone remembered to name. Metadata answers the compliance question — who,
what, when, from where, and what the outcome was — without keeping a copy of the content.
"""

import uuid
from enum import StrEnum
from typing import Final

from litestar.enums import ScopeType
from litestar.types import ASGIApp, Message, Receive, Scope, Send

from simqx.core.logging import get_logger
from simqx.platform.audit.service import RequestContext
from simqx.platform.events.catalog import Source

logger = get_logger(__name__)

MUTATING_METHODS: Final = frozenset({'POST', 'PUT', 'PATCH', 'DELETE'})
#: Always recorded, at any level, successful or not. These are where an investigation starts.
ALWAYS_AUDITED: Final = ('/auth/sign-in', '/auth/sign-out', '/auth/setup', '/auth/oidc')
#: Never recorded: they carry no state change and would bury everything else.
NEVER_AUDITED: Final = ('/health/', '/schema')


class AuditLevel(StrEnum):
    NONE = 'none'
    #: Who, what, when, from where, and the outcome. The only level that stores anything.
    METADATA = 'metadata'


def should_audit(*, method: str, path: str, level: AuditLevel) -> bool:
    if any(fragment in path for fragment in NEVER_AUDITED):
        return False
    if any(fragment in path for fragment in ALWAYS_AUDITED):
        return True
    if level is AuditLevel.NONE:
        return False
    return method.upper() in MUTATING_METHODS


def create_audit_middleware(app: ASGIApp) -> ASGIApp:
    """Record the outcome of each mutating request.

    Written as plain ASGI rather than a Litestar middleware class so it can see the response
    status without owning the response, and so the identity resolved during the request is
    reused instead of authenticating a second time.
    """

    async def middleware(scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] != ScopeType.HTTP:
            await app(scope, receive, send)
            return

        request_id = str(uuid.uuid7())
        scope.setdefault('simqx_request_id', request_id)  # type: ignore[typeddict-item]
        status_holder: list[int] = []

        async def capture(message: Message) -> None:
            if message['type'] == 'http.response.start':
                status_holder.append(int(message['status']))
            await send(message)

        try:
            await app(scope, receive, capture)
        finally:
            status = status_holder[0] if status_holder else 500
            await _record(scope, request_id=request_id, status=status)

    return middleware


async def _record(scope: Scope, *, request_id: str, status: int) -> None:
    container = scope['app'].state.get('container')
    if container is None:
        return

    method = str(scope.get('method', ''))
    path = str(scope.get('path', ''))

    level = AuditLevel.METADATA
    try:
        configured = await container.config.get('observability.audit_level')
        level = AuditLevel(str(configured))
    except Exception:
        # An unreadable or unrecognised setting must not silence the trail; the safe
        # direction is to keep recording.
        logger.info('audit_level_unreadable', configured=level.value)

    if not should_audit(method=method, path=path, level=level):
        return

    account = scope.get('simqx_account')
    event, subject_id = _classify(path=path, status=status, account=account)
    if event is None:
        return

    client = scope.get('client')
    context = RequestContext(
        request_id=request_id,
        method=method,
        path=path,
        status=status,
        client_address=client[0] if client else None,
        user_agent=_header(scope, b'user-agent'),
    )

    await container.audit.record(
        event,
        source=Source.SCIM if path.startswith('/scim') else Source.API,
        actor_id=getattr(account, 'id', None),
        # Kept alongside the identifier so the trail still names the actor after the account
        # is deleted — which is exactly when it is being read.
        actor_label=getattr(account, 'email', None),
        subject_id=subject_id,
        data={'reason': 'refused'} if status in {401, 403} and event == 'auth.sign_in_failed' else {},
        context=context,
    )


def _classify(*, path: str, status: int, account: object) -> tuple[str | None, str | None]:
    """Which catalogued event this request corresponds to.

    Only the authentication endpoints are classified from the request itself. Everything else
    is recorded by the service that performed it, because a service knows what changed and a
    URL only knows what was asked.
    """
    subject_id = str(getattr(account, 'id', '')) or None

    if '/auth/sign-in' in path:
        return ('auth.signed_in' if status < 400 else 'auth.sign_in_failed'), subject_id
    if '/auth/sign-out' in path:
        return 'auth.signed_out', subject_id
    if '/auth/setup' in path and status < 400:
        return 'sysadmin.created', subject_id
    if '/auth/oidc/callback' in path:
        return ('oidc.signed_in' if status < 400 else 'oidc.rejected'), subject_id
    return None, None


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get('headers') or ():
        if key.lower() == name:
            return value.decode('latin-1')[:500]
    return None


__all__ = [
    'ALWAYS_AUDITED',
    'MUTATING_METHODS',
    'NEVER_AUDITED',
    'AuditLevel',
    'create_audit_middleware',
    'should_audit',
]
