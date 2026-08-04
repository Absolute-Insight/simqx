"""Database-backed configuration.

Environment variables configure the process; this configures the product. Anything
an administrator can change at runtime lives here, so there is exactly one source
of truth and no restart to change behaviour.

The registry (Task 1.5) declares every key with its type, default, section, secret
flag and lock class; the store owns caching and cross-worker invalidation. This
package ships the table first, because the baseline migration needs it.
"""

from simqx.core.config.models import ConfigEntry

__all__ = ['ConfigEntry']
