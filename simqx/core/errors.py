"""The error taxonomy, and its single translation into RFC 9457 problem details.

Two rules shape this module.

Status codes are a contract. The inherited codebase answered 400 for a missing
resource and 401 where 403 was correct, and callers grew to depend on the wrong
shapes; every code here is chosen once, centrally, and asserted by tests.

Responses never carry diagnostic detail that helps an attacker. A denied
permission is named on the exception for the audit trail and omitted from the
body; an unexpected exception becomes an opaque 500 rather than a stack trace or
a connection string.
"""

from collections.abc import Mapping
from typing import Any, ClassVar, Final

from litestar import Request, Response
from litestar.exceptions import HTTPException, NotFoundException, ValidationException
from litestar.status_codes import (
    HTTP_401_UNAUTHORIZED,
    HTTP_403_FORBIDDEN,
    HTTP_404_NOT_FOUND,
    HTTP_409_CONFLICT,
    HTTP_422_UNPROCESSABLE_ENTITY,
    HTTP_429_TOO_MANY_REQUESTS,
    HTTP_500_INTERNAL_SERVER_ERROR,
    HTTP_503_SERVICE_UNAVAILABLE,
)

PROBLEM_BASE_URI: Final = 'https://simqx.invalid/problems'
PROBLEM_MEDIA_TYPE: Final = 'application/problem+json'


class SimqxError(Exception):
    """Base class for every error SIMQX raises deliberately.

    Subclasses set ``status``, ``problem_type`` and ``title``; instances supply
    the caller-safe ``detail``.
    """

    status: ClassVar[int] = HTTP_500_INTERNAL_SERVER_ERROR
    problem_type: ClassVar[str] = 'internal-error'
    title: ClassVar[str] = 'Internal error'

    def __init__(self, detail: str = '', **extra: Any) -> None:
        self.detail = detail or self.title
        self.extra = extra
        super().__init__(self.detail)

    def as_problem(self) -> dict[str, Any]:
        return {
            'type': f'{PROBLEM_BASE_URI}/{self.problem_type}',
            'title': self.title,
            'status': self.status,
            'detail': self.detail,
            **self.extra,
        }


class NotFoundError(SimqxError):
    status = HTTP_404_NOT_FOUND
    problem_type = 'not-found'
    title = 'Not found'

    def __init__(self, resource: str, identifier: str | None = None) -> None:
        self.resource = resource
        self.identifier = identifier
        super().__init__(f'No such {resource}.')


class FeatureDisabledError(NotFoundError):
    """A feature switched off for this deployment.

    Deliberately indistinguishable from absence (ENGINEERING.md §6): the 404 fires
    before any permission check, so a caller cannot map which features exist.
    """

    def __init__(self, feature: str) -> None:
        super().__init__('feature', feature)
        self.feature = feature
        self.detail = 'No such feature.'


class AuthenticationRequiredError(SimqxError):
    status = HTTP_401_UNAUTHORIZED
    problem_type = 'authentication-required'
    title = 'Authentication required'

    def __init__(self, detail: str = 'Authentication is required.') -> None:
        super().__init__(detail)


class PermissionDeniedError(SimqxError):
    """Authenticated, but not allowed.

    The permission that failed is recorded on the exception for the audit trail
    and never rendered into the response.
    """

    status = HTTP_403_FORBIDDEN
    problem_type = 'permission-denied'
    title = 'Permission denied'

    def __init__(self, permission: str | None = None) -> None:
        self.permission = permission
        super().__init__('You are not allowed to perform this action.')


class ConflictError(SimqxError):
    status = HTTP_409_CONFLICT
    problem_type = 'conflict'
    title = 'Conflict'


class ConfigLockedError(ConflictError):
    """A configuration write refused by the deployment profile.

    Every reason is carried, because a lock that reports one problem at a time
    makes an operator discover the rest by trial. A refusal is always an
    exception — never a silent skip that reports success.
    """

    problem_type = 'config-locked'
    title = 'Configuration locked'

    def __init__(self, key: str, reasons: list[str]) -> None:
        self.key = key
        self.reasons = reasons
        super().__init__(f'Configuration key {key} is locked by this deployment profile.', reasons=reasons)


class ValidationFailedError(SimqxError):
    status = HTTP_422_UNPROCESSABLE_ENTITY
    problem_type = 'validation-failed'
    title = 'Validation failed'


class RateLimitedError(SimqxError):
    status = HTTP_429_TOO_MANY_REQUESTS
    problem_type = 'rate-limited'
    title = 'Too many requests'

    def __init__(self, detail: str = 'Too many requests. Try again later.', retry_after: int | None = None) -> None:
        self.retry_after = retry_after
        super().__init__(detail)


class DependencyUnavailableError(SimqxError):
    """A required dependency is unreachable; the caller may retry."""

    status = HTTP_503_SERVICE_UNAVAILABLE
    problem_type = 'dependency-unavailable'
    title = 'Service unavailable'


def _problem_response(problem: Mapping[str, Any], status: int, headers: dict[str, str] | None = None) -> Response:
    return Response(
        content=dict(problem),
        status_code=status,
        media_type=PROBLEM_MEDIA_TYPE,
        headers=headers,
    )


def simqx_error_handler(_: Request, exc: SimqxError) -> Response:
    headers = {}
    if isinstance(exc, RateLimitedError) and exc.retry_after is not None:
        headers['retry-after'] = str(exc.retry_after)
    return _problem_response(exc.as_problem(), exc.status, headers or None)


def not_found_handler(_: Request, __: NotFoundException) -> Response:
    """Litestar's own 404 (unrouted paths) must look like ours.

    A caller probing for endpoints should not be able to tell a route that does
    not exist from a resource that does not exist.
    """
    return _problem_response(NotFoundError('resource').as_problem(), HTTP_404_NOT_FOUND)


#: Framework-raised statuses, mapped onto our problem vocabulary so a caller sees one
#: error shape whether the failure came from our code or from routing and validation.
_STATUS_PROBLEM_TYPES: Final = {
    HTTP_401_UNAUTHORIZED: ('authentication-required', 'Authentication required'),
    HTTP_403_FORBIDDEN: ('permission-denied', 'Permission denied'),
    HTTP_404_NOT_FOUND: ('not-found', 'Not found'),
    HTTP_409_CONFLICT: ('conflict', 'Conflict'),
    HTTP_422_UNPROCESSABLE_ENTITY: ('validation-failed', 'Validation failed'),
    HTTP_429_TOO_MANY_REQUESTS: ('rate-limited', 'Too many requests'),
    HTTP_503_SERVICE_UNAVAILABLE: ('dependency-unavailable', 'Service unavailable'),
    400: ('validation-failed', 'Validation failed'),
    405: ('method-not-allowed', 'Method not allowed'),
}


def http_exception_handler(_: Request, exc: HTTPException) -> Response:
    """Litestar's own HTTP errors, rendered as problem details.

    Without this the catch-all below claimed them, because every framework exception is
    an ``Exception`` — which turned each request-validation failure into a 500 and told a
    caller nothing about what was wrong with their request. Caught by a test that sent an
    incomplete body.

    Validation details are included because they describe the caller's own request; no
    other status carries extra detail.
    """
    problem_type, title = _STATUS_PROBLEM_TYPES.get(exc.status_code, ('error', 'Error'))
    problem: dict[str, Any] = {
        'type': f'{PROBLEM_BASE_URI}/{problem_type}',
        'title': title,
        'status': exc.status_code,
        'detail': exc.detail or title,
    }
    if isinstance(exc, ValidationException) and exc.extra:
        problem['errors'] = exc.extra
    return _problem_response(problem, exc.status_code)


def internal_error_handler(request: Request, exc: Exception) -> Response:
    """Anything unplanned: log with the traceback, answer opaquely.

    Exception text routinely contains connection strings and payload fragments,
    so none of it reaches the client.
    """
    # ``.error`` with ``exc_info`` rather than ``.exception``: this is an
    # exception handler, but not lexically inside an ``except`` block, and the
    # traceback is what matters either way.
    request.logger.error('unhandled_exception', exc_info=exc)
    problem = SimqxError('An unexpected error occurred.').as_problem()
    return _problem_response(problem, HTTP_500_INTERNAL_SERVER_ERROR)


def exception_handlers() -> dict[Any, Any]:
    """The app-wide handler map. Controllers never install their own."""
    return {
        SimqxError: simqx_error_handler,
        NotFoundException: not_found_handler,
        # More specific than the catch-all, and it must be: framework exceptions are
        # exceptions too, and letting the catch-all have them makes every routing and
        # validation failure a 500.
        HTTPException: http_exception_handler,
        Exception: internal_error_handler,
    }


__all__ = [
    'PROBLEM_BASE_URI',
    'PROBLEM_MEDIA_TYPE',
    'AuthenticationRequiredError',
    'ConfigLockedError',
    'ConflictError',
    'DependencyUnavailableError',
    'FeatureDisabledError',
    'NotFoundError',
    'PermissionDeniedError',
    'RateLimitedError',
    'SimqxError',
    'ValidationFailedError',
    'exception_handlers',
    'http_exception_handler',
]
