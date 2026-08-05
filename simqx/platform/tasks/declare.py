"""Declaring a background task, so a queued message has a contract.

A queue is a boundary between the process that sends and one that starts later,
possibly running different code. What crosses it is builtins — never a pickled
object, because a queue that can carry arbitrary objects is a way to run arbitrary
code, and §2 rules that out at every privilege level.

So a task declares three things: a dotted name, the msgspec struct it carries, and
how many times it may be retried. The payload type is the contract, checked at the
call site where the stack trace names the caller. Left to the consumer, a wrong
payload is a message that fails, retries, fails again, and reaches a dead-letter
surface for somebody to read backwards.

Names are validated in the same shape configuration keys use, and an undeclared name
cannot be reached at all — the convention P1's audit catalog established, for the
same reason: one spelling per name is what makes names groupable, loggable and
searchable.
"""

import inspect
import re
from collections.abc import Awaitable, Callable
from typing import Any, Final

import msgspec
from taskiq import AsyncBroker

from simqx.core.errors import ValidationFailedError
from simqx.core.logging import get_logger
from simqx.platform.tasks.broker import DEFAULT_RETRIES

logger = get_logger(__name__)

#: `domain.action`, lower case, underscores within a segment — the shape
#: `core/config/registry.py` uses for configuration keys.
TASK_NAME_PATTERN: Final = re.compile(r'^[a-z0-9]+(?:_[a-z0-9]+)*(?:\.[a-z0-9]+(?:_[a-z0-9]+)*)+$')

type Handler[S] = Callable[[S], Awaitable[None] | None]


class DeclaredTask[S: msgspec.Struct]:
    """A task whose payload has a declared type."""

    def __init__(self, name: str, payload_type: type[S], retries: int, sender: Any) -> None:
        self.name = name
        self.payload_type = payload_type
        self.retries = retries
        self._sender = sender

    @property
    def labels(self) -> dict[str, Any]:
        """What the broker was told about this task. Read by tests and by reporting."""
        return dict(self._sender.labels)

    async def send(self, payload: S) -> str:
        """Queue the task. Returns the broker's id for it.

        The type check is not defensive programming: the alternative is a message
        that no consumer can decode, discovered three retries later in a place that
        cannot say who sent it.
        """
        if not isinstance(payload, self.payload_type):
            raise ValidationFailedError(
                f'Task {self.name} carries {self.payload_type.__name__}, not {type(payload).__name__}.'
            )

        queued = await self._sender.kiq(msgspec.to_builtins(payload))
        return str(queued.task_id)


class TaskRegistry:
    """Every task this deployment can run, declared once each."""

    def __init__(self, broker: AsyncBroker) -> None:
        self._broker = broker
        self._tasks: dict[str, DeclaredTask[Any]] = {}

    @property
    def names(self) -> frozenset[str]:
        return frozenset(self._tasks)

    def declare[S: msgspec.Struct](
        self,
        name: str,
        payload: type[S],
        handler: Handler[S],
        *,
        retries: int = DEFAULT_RETRIES,
    ) -> DeclaredTask[S]:
        """Register a task and return the handle used to send it."""
        if not TASK_NAME_PATTERN.fullmatch(name):
            raise ValidationFailedError(f'Task name {name!r} must be dotted and lower case, as in "webhook.deliver".')
        if name in self._tasks:
            # Two declarations mean two handlers and no way to know which one ran.
            raise ValidationFailedError(f'Task {name} is already declared.')

        async def run(raw: dict[str, Any]) -> None:
            # Decoded here, at the edge of the worker: the handler is written against
            # its struct and never against whatever the wire happened to carry.
            outcome = handler(msgspec.convert(raw, payload))
            if inspect.isawaitable(outcome):
                await outcome

        sender = self._broker.task(name, retry_on_error=True, max_retries=retries)(run)
        declared = DeclaredTask(name, payload, retries, sender)
        self._tasks[name] = declared
        logger.debug('task_declared', task=name, retries=retries)
        return declared

    def get(self, name: str) -> DeclaredTask[Any]:
        """The declared task, or a `KeyError` naming what was asked for."""
        try:
            return self._tasks[name]
        except KeyError:
            raise KeyError(f'{name} is not a declared task') from None


__all__ = ['DEFAULT_RETRIES', 'TASK_NAME_PATTERN', 'DeclaredTask', 'Handler', 'TaskRegistry']
