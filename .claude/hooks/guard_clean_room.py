#!/usr/bin/env python3
"""PreToolUse hook: protect the clean-room boundary and the upstream references.

Covers exactly the things a *pre*-write check can do that the programme gates
cannot, without duplicating any rule they already enforce:

  .provenance/ is read-only, and unreadable.
      It holds shallow clones of the upstream project, kept solely as the input to
      scripts/provenance_index.py when a fingerprint index is rebuilt — which is
      rare, and is the only thing that needs them. The scan itself reads the
      committed indexes in provenance-index/ and never touches this directory.
      ENGINEERING.md §1 forbids any file, function, block or expression
      transliterated from that source — and the gates check committed code, not
      what an agent read on the way there. Reading upstream implementation into
      context is the contamination route the scan exists to catch after the fact;
      not reading it is the control that prevents it. Behavioural requirements live
      in docs/requirements/, which is deliberately free of inherited code, schema,
      API paths and key names.

      The index builder reads these clones through the filesystem and is unaffected
      — this only blocks the agent's own file tools.

  uv.lock is generated.
      Hand-editing it desynchronises it from pyproject.toml, and the licence gate
      classifies what is actually resolved.

ENGINEERING.md §2 (no dynamic execution) and §7 (no inherited branding) are
deliberately absent here: the PostToolUse hook runs scripts/no_exec_gate.py and
scripts/naming_gate.py directly, so those rules have exactly one implementation.

Emits a PreToolUse permission decision on stdout and exits 0.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

WRITE_TOOLS = frozenset({'Edit', 'MultiEdit', 'Write', 'NotebookEdit'})
READ_TOOLS = frozenset({'Read', 'Grep', 'Glob'})

PROVENANCE_DIR = '.provenance'

READ_REASON = (
    'ENGINEERING.md §1: .provenance/ holds upstream clones kept only for the '
    'provenance similarity scan. Reading inherited implementation is how '
    'transliteration happens, and the scan only catches it afterwards. Work from '
    'docs/requirements/ instead — it carries the behaviour with no inherited code, '
    'schema, API paths or configuration key names.'
)

WRITE_REASON = (
    'ENGINEERING.md §1: .provenance/ is a read-only upstream reference for '
    'scripts/provenance_scan.py. Editing it would corrupt the comparison that '
    'enforces the clean-room boundary.'
)

LOCK_REASON = (
    'uv.lock is generated — change pyproject.toml and re-resolve with uv. The '
    'licence gate classifies what is actually installed, so a hand-edited lock '
    'file desynchronises NOTICE from reality.'
)


def repo_root() -> Path:
    env = os.environ.get('CLAUDE_PROJECT_DIR')
    if env and Path(env).is_dir():
        return Path(env).resolve()
    return Path(__file__).resolve().parents[2]


def target_paths(tool: str, tool_input: dict) -> list[str]:
    """Every path this call would touch. Grep/Glob address a directory, not a file."""
    candidates = [
        tool_input.get('file_path'),
        tool_input.get('notebook_path'),
        tool_input.get('path'),
    ]
    if tool == 'Glob' and tool_input.get('pattern'):
        candidates.append(tool_input['pattern'])
    return [c for c in candidates if isinstance(c, str) and c]


def touches_provenance(raw: str, root: Path) -> bool:
    path = Path(raw)
    if not path.is_absolute():
        # A bare pattern like '.provenance/**' never resolves to a file; match textually.
        if raw.split('/', 1)[0] == PROVENANCE_DIR:
            return True
        path = root / path
    try:
        resolved = path.resolve()
    except OSError:
        return False
    if not resolved.is_relative_to(root):
        return False
    return resolved.relative_to(root).parts[:1] == (PROVENANCE_DIR,)


def emit(decision: str, reason: str) -> None:
    json.dump(
        {
            'hookSpecificOutput': {
                'hookEventName': 'PreToolUse',
                'permissionDecision': decision,
                'permissionDecisionReason': reason,
            }
        },
        sys.stdout,
    )


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    # One exception name per clause, deliberately. This hook runs under the
    # interpreter on PATH — 3.12 on Ubuntu 24.04, including every cloud session —
    # while ruff formats against requires-python = '>=3.14' and rewrites a
    # parenthesised tuple into the PEP 758 form, which is a SyntaxError there. A
    # guard that will not parse fails open and stops protecting §1 silently.
    # json.JSONDecodeError subclasses ValueError, so this is the same catch.
    except ValueError:
        return 0
    if not isinstance(payload, dict):
        return 0

    tool = payload.get('tool_name') or ''
    tool_input = payload.get('tool_input') or {}
    if not isinstance(tool_input, dict):
        return 0

    root = repo_root()
    paths = target_paths(tool, tool_input)

    if tool in READ_TOOLS:
        if any(touches_provenance(p, root) for p in paths):
            emit('deny', READ_REASON)
        return 0

    if tool in WRITE_TOOLS:
        for raw in paths:
            if touches_provenance(raw, root):
                emit('deny', WRITE_REASON)
                return 0
            if Path(raw).name == 'uv.lock':
                emit('deny', LOCK_REASON)
                return 0
    return 0


if __name__ == '__main__':
    sys.exit(main())
