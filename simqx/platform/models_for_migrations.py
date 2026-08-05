"""Every model module, imported for its side effect of registering on the metadata.

Alembic's autogenerate diffs the live database against ``Base.metadata``, and a
model that no import has reached is invisible to it — the failure mode being a
migration that silently drops a table nobody imported. This module is the single
place that guarantees the registry is complete, so a new model module is added
here and nowhere else.

The imports are unused by design; ruff's F401 is suppressed per line rather than
file-wide so a genuinely stray import still shows up.
"""

from simqx.core.config import models as _config_models  # noqa: F401
from simqx.platform.audit import models as _audit_models  # noqa: F401
from simqx.platform.events import models as _event_models  # noqa: F401
from simqx.platform.identity import models as _identity_models  # noqa: F401

__all__: list[str] = []
