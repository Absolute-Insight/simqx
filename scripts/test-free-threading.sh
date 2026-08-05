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
#
# SQLAlchemy is built without its C extensions, and that is what makes this job
# mean anything. Its cp314t wheel ships compiled modules that do not declare
# free-threading support, so importing SQLAlchemy makes CPython *re-enable the
# GIL* for the whole process — with a warning that is easy to read past. The suite
# then passes under a GIL, proving nothing about the races §4 exists to catch. The
# pure-Python build keeps the interpreter free-threaded; `scripts/gil_check.py`
# asserts it rather than trusting it.
set -euo pipefail

cd "$(dirname "$0")/.."

export UV_PROJECT_ENVIRONMENT=.venv-ft
export DISABLE_SQLALCHEMY_CEXT=1

uv run --python 3.14t --no-default-groups --group ft --no-binary-package sqlalchemy \
	pytest -m 'not postgres' "$@"
