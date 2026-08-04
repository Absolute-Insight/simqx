#!/usr/bin/env bash
# Run the suite on the free-threaded interpreter (3.14t).
#
# Uses its own environment directory: `uv run --python 3.14t` inside the project
# would otherwise rebuild .venv with the free-threaded interpreter, and the next
# ordinary `uv run` fails because psycopg-binary publishes no cp314t wheel.
#
# The database-backed tests are excluded because that same missing wheel means no
# driver here; they run on the GIL build, which is the blocking gate. This job
# exists to prove the pure-Python code is free-threading-safe (P0 §4.2).
set -euo pipefail

cd "$(dirname "$0")/.."

UV_PROJECT_ENVIRONMENT=.venv-ft \
	uv run --python 3.14t --no-default-groups --group ft \
	pytest -m 'not postgres' "$@"
