#!/usr/bin/env python3
"""PostToolUse hook: format an edited Python file, then check it the way CI does.

CI runs `ruff format --check .`, the *full* ruff ruleset, and the programme gates.
That ruleset is broad — S (bandit), ASYNC (blocking calls in async scope), DTZ
(naive datetimes), B, TID, N — so new code trips it routinely. Surfacing that at
write time replaces a six-job CI round trip with immediate feedback.

Formatting is applied. Lint and gate findings are only *reported*: `ruff check
--fix` can change behaviour, and a gate violation needs a human decision, not an
automatic rewrite.

Deliberately does not re-implement ENGINEERING.md §2 (no dynamic execution) or §7
(no inherited branding). It runs `scripts/no_exec_gate.py` and
`scripts/naming_gate.py` instead — the same AST-based checks CI runs, so this hook
cannot drift from the rules it reports on. Both scan the whole tree, which is
cheap at this size.

Exits 2 when there is something to report, so the findings reach the agent.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

# ENGINEERING.md §7 / naming_gate.py SCANNED_ROOTS — an edit outside these roots
# cannot trip the gates, so don't spend the run.
GATED_ROOTS = ('simqx', 'migrations', 'web', 'scripts', 'deploy', 'tests')

GATES = ('no_exec_gate.py', 'naming_gate.py')

MAX_REPORT_LINES = 40
TIMEOUT_SECONDS = 120


def repo_root() -> Path:
    env = os.environ.get('CLAUDE_PROJECT_DIR')
    if env and Path(env).is_dir():
        return Path(env).resolve()
    return Path(__file__).resolve().parents[2]


def edited_path(payload: dict, root: Path) -> Path | None:
    response = payload.get('tool_response') or {}
    tool_input = payload.get('tool_input') or {}
    raw = response.get('filePath') or tool_input.get('file_path')
    if not raw:
        return None

    path = Path(raw)
    if not path.is_absolute():
        path = root / path
    try:
        path = path.resolve()
    except OSError:
        return None

    if not path.is_relative_to(root) or not path.is_file():
        return None
    return path


def interpreter(root: Path) -> str | None:
    """The project interpreter. `simqx` is installed into .venv, which the gates need."""
    local = root / '.venv/bin/python'
    if local.is_file():
        return str(local)
    return shutil.which('python3') or shutil.which('python')


def ruff(root: Path) -> list[str] | None:
    local = root / '.venv/bin/ruff'
    if local.is_file():
        return [str(local)]
    on_path = shutil.which('ruff')
    if on_path:
        return [on_path]
    uvx = shutil.which('uvx')
    # Unpinned: this repo tracks current ruff rather than a pinned rev.
    return [uvx, 'ruff'] if uvx else None


def run(command: list[str], root: Path) -> tuple[int, str]:
    try:
        # S603: `command` is assembled in this file from repo-local paths — the
        # project interpreter, ruff, and the gate scripts under scripts/. Nothing
        # from the hook payload reaches it, and shell=False throughout.
        finished = subprocess.run(  # noqa: S603
            command,
            cwd=root,
            timeout=TIMEOUT_SECONDS,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return 0, ''
    except subprocess.TimeoutExpired:
        return 0, ''
    return finished.returncode, (finished.stdout or '') + (finished.stderr or '')


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    # One exception name per clause, deliberately. These hooks run under the
    # interpreter on PATH — 3.12 on Ubuntu 24.04, including every cloud session —
    # while ruff formats against requires-python = '>=3.14' and rewrites a
    # parenthesised tuple into the PEP 758 form, which is a SyntaxError there. A
    # hook that will not parse fails open and silently stops checking anything.
    # json.JSONDecodeError subclasses ValueError, so this is the same catch.
    except ValueError:
        return 0
    if not isinstance(payload, dict):
        return 0

    root = repo_root()
    path = edited_path(payload, root)
    if path is None or path.suffix != '.py':
        return 0

    relative = path.relative_to(root).as_posix()
    findings: list[str] = []

    ruff_command = ruff(root)
    if ruff_command:
        # --force-exclude so an explicitly-passed path still honours
        # extend-exclude = ['migrations/versions'], matching `ruff format .` in CI.
        run([*ruff_command, 'format', '--force-exclude', str(path)], root)
        code, output = run([*ruff_command, 'check', '--force-exclude', str(path)], root)
        if code != 0 and output.strip():
            findings.append(f'ruff check — {relative}:\n{output.strip()}')

    if relative.split('/', 1)[0] in GATED_ROOTS:
        python = interpreter(root)
        if python:
            for gate in GATES:
                script = root / 'scripts' / gate
                if not script.is_file():
                    continue
                code, output = run([python, str(script)], root)
                if code != 0 and output.strip():
                    findings.append(f'{gate} failed:\n{output.strip()}')

    if not findings:
        return 0

    report = '\n\n'.join(findings).splitlines()
    if len(report) > MAX_REPORT_LINES:
        report = [*report[:MAX_REPORT_LINES], f'... ({len(report) - MAX_REPORT_LINES} more lines)']
    print('\n'.join(report), file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main())
