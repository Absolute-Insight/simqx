"""The io-worker entrypoint: `taskiq worker simqx.worker:broker`.

Same image as the web process, different command. What runs here is orchestration —
webhook delivery, the outbox relay, scheduled sweeps — and never CPU-bound work,
which lives on the ml-worker (§4, and P2 makes it a gate rather than a convention).

`broker` is module-level because a CLI needs an importable object, exactly as
`simqx.core.app:app` is module-level because an ASGI server does. Both resolve their
settings tolerantly for the same reason: importing this module must not require a
deployment to exist, or generating a schema and running a test become deployment
steps. A worker started without settings fails when it starts consuming, loudly,
which is the right place for it.
"""

from taskiq import AsyncBroker, TaskiqEvents, TaskiqState

from simqx.core.container import Container, build_container
from simqx.core.env import Env, load_env
from simqx.core.errors import ValidationFailedError
from simqx.core.logging import get_logger

logger = get_logger(__name__)


def _env_or_none() -> Env | None:
    try:
        return load_env()
    except ValidationFailedError:
        logger.warning('worker_settings_absent')
        return None


def build_worker() -> tuple[Container | None, AsyncBroker]:
    """The container this worker serves, and the broker it consumes from.

    Returned together because the tasks a worker runs need the container's services,
    and a broker without them can consume a message it cannot act on.
    """
    env = _env_or_none()
    if env is None:
        from taskiq import InMemoryBroker

        return None, InMemoryBroker()

    container = build_container(env)
    return container, container.broker


container, broker = build_worker()


@broker.on_event(TaskiqEvents.WORKER_STARTUP)
async def _startup(_: TaskiqState) -> None:  # pragma: no cover — exercised by running a worker
    """Bring the worker to a serving state.

    The same `start()` the web process runs: migrations under an advisory lock (so a
    worker starting first is not a problem, and two starting together is not either),
    configuration seeding, and the subscription that keeps this process's
    configuration snapshot fresh.
    """
    if container is not None:
        await container.start()


@broker.on_event(TaskiqEvents.WORKER_SHUTDOWN)
async def _shutdown(_: TaskiqState) -> None:  # pragma: no cover — exercised by running a worker
    """Release the pools this process opened, so a restart does not leak them."""
    if container is not None:
        await container.stop()


__all__ = ['broker', 'build_worker', 'container']
