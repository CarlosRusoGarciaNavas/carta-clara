"""Versioned product prompts, one Markdown file per task."""

from importlib.resources import files


def load_prompt(name: str) -> str:
    """Return the text of `prompts/<name>.md`."""
    return files(__name__).joinpath(f"{name}.md").read_text(encoding="utf-8")
