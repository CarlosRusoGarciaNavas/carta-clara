#!/usr/bin/env bash
# Entry point for Claude Code hooks: locate uv and run the Python checks.
# Usage: run.sh <post-edit|stop>  (hook JSON is read from stdin)
set -u

cd "${CLAUDE_PROJECT_DIR:-$(dirname "$0")/../..}" || exit 2

UV="$(command -v uv || true)"
if [ -z "$UV" ]; then
  for candidate in "$HOME/.local/bin/uv" "$HOME/.local/bin/uv.exe" "$HOME/.cargo/bin/uv"; do
    if [ -x "$candidate" ]; then
      UV="$candidate"
      break
    fi
  done
fi
if [ -z "$UV" ]; then
  echo "Claude Code hook: 'uv' not found (PATH or ~/.local/bin). Install uv to run ruff/pytest." >&2
  exit 2
fi

export UV
exec "$UV" run --quiet python .claude/hooks/python_checks.py "$@"
