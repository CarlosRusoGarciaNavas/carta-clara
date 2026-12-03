"""Claude Code hooks: run ruff and pytest on Python changes.

Modes:
- ``post-edit`` (PostToolUse on Edit/Write/MultiEdit): ruff on the edited ``.py`` file.
- ``stop`` (Stop): if any ``.py`` file changed in the working tree, run ruff on the
  whole repo and pytest.

Exit code 2 blocks: stderr is fed back to Claude so it fixes the problem. To avoid an
endless loop, a Stop hook that is already re-running (``stop_hook_active``) reports the
failure but lets Claude stop.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

BLOCK = 2
UV = os.environ.get("UV", "uv")
MAX_OUTPUT_CHARS = 4000


def read_payload() -> dict[str, Any]:
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def run(label: str, args: list[str]) -> str | None:
    """Run a command; return a failure message or None if it passed."""
    try:
        result = subprocess.run(args, capture_output=True, text=True, encoding="utf-8")
    except OSError as exc:
        return f"[{label}] could not run {args[0]!r}: {exc}"
    if result.returncode == 0:
        return None
    output = (result.stdout + result.stderr).strip()
    if len(output) > MAX_OUTPUT_CHARS:
        output = "...\n" + output[-MAX_OUTPUT_CHARS:]
    return f"[{label}] failed (exit {result.returncode}):\n{output}"


def changed_python_files() -> list[str]:
    result = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    files: list[str] = []
    for line in result.stdout.splitlines():
        path = line[3:].split(" -> ")[-1].strip('"')
        if path.endswith(".py"):
            files.append(path)
    return files


def post_edit(payload: dict[str, Any]) -> int:
    tool_input = payload.get("tool_input") or {}
    file_path = str(tool_input.get("file_path", ""))
    if not file_path.endswith(".py") or not Path(file_path).is_file():
        return 0
    failures = [
        f
        for f in (
            run("ruff check", [UV, "run", "ruff", "check", file_path]),
            run("ruff format", [UV, "run", "ruff", "format", "--check", "--diff", file_path]),
        )
        if f
    ]
    if not failures:
        return 0
    print("\n\n".join(failures), file=sys.stderr)
    return BLOCK


def stop(payload: dict[str, Any]) -> int:
    if not changed_python_files():
        return 0
    failures = [
        f
        for f in (
            run("ruff check", [UV, "run", "ruff", "check", "."]),
            run("ruff format", [UV, "run", "ruff", "format", "--check", "."]),
            run("pytest", [UV, "run", "python", "-m", "pytest", "-q"]),
        )
        if f
    ]
    if not failures:
        return 0
    message = "\n\n".join(failures)
    if payload.get("stop_hook_active"):
        print(f"Checks still failing after a retry; not blocking.\n\n{message}", file=sys.stderr)
        return 0
    print(f"Python checks failed; fix them before finishing.\n\n{message}", file=sys.stderr)
    return BLOCK


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    payload = read_payload()
    if mode == "post-edit":
        return post_edit(payload)
    if mode == "stop":
        return stop(payload)
    print(f"Unknown hook mode: {mode!r}", file=sys.stderr)
    return BLOCK


if __name__ == "__main__":
    sys.exit(main())
