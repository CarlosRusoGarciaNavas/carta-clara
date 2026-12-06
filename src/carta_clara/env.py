"""Load local settings from `.env` for scripts and evals (the API key, model overrides)."""

import os
from pathlib import Path

DOTENV = Path(__file__).resolve().parents[2] / ".env"


def load_dotenv(path: Path = DOTENV) -> None:
    """Minimal `.env` loader (KEY=VALUE lines); existing variables win.

    Blank lines, comments and lines without `=` are skipped; surrounding quotes are removed
    and empty values are ignored. A missing file is not an error.
    """
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        if value:
            os.environ.setdefault(key.strip(), value)
