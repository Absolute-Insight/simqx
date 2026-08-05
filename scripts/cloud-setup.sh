#!/usr/bin/env bash
# SessionStart hook: give a Claude cloud session the interpreter and the
# dependencies before the agent starts working. A no-op anywhere else.
#
# The cloud base image is Ubuntu 24.04 with "Python 3.x" — 3.12 — and this
# project requires 3.14: uuid.uuid7() is stdlib there and nowhere earlier, and
# the free-threading discipline in ENGINEERING.md §4 assumes the 3.14 build. uv
# *is* pre-installed, so it fetches the interpreter named in .python-version and
# resolves uv.lock exactly as CI does.
#
# Deliberately does NOT clone the upstream references into .provenance/. The
# provenance scan runs in CI, where no agent context exists to contaminate;
# guard_clean_room.py covers the file tools but not Bash, so upstream source on a
# session VM's disk widens the ENGINEERING.md §1 contamination route for nothing.
# The same reasoning keeps the pgvector service out: the migrations job needs
# Postgres 17 with the extension, the image ships 16 without it, and a session
# that needs it can start the container itself.
set -uo pipefail

# CLAUDE_CODE_REMOTE is 'true' only on a cloud session VM, never locally.
[ "${CLAUDE_CODE_REMOTE:-}" = 'true' ] || exit 0

root=${CLAUDE_PROJECT_DIR:-}
if [ -z "$root" ] || [ ! -d "$root" ]; then
    root=$(dirname "$(dirname "$(readlink -f "$0")")")
fi
cd "$root" || exit 0

# Non-fatal throughout. A session that starts without its dependencies is worth
# more than one that refuses to start, and either failure is visible in the
# transcript for the agent to act on.
if ! command -v uv >/dev/null 2>&1; then
    echo 'cloud-setup: uv is not on PATH; skipping. Run `uv sync` before using .venv.' >&2
    exit 0
fi

if [ -r .python-version ]; then
    uv python install "$(cat .python-version)" ||
        echo 'cloud-setup: `uv python install` failed — check the release-asset proxy.' >&2
fi

uv sync || echo 'cloud-setup: `uv sync` failed; .venv may be absent or stale.' >&2

exit 0
