"""Tests for the `.env` loader used by scripts and evals."""

import os
from pathlib import Path

import pytest

from carta_clara.env import load_dotenv


def test_loads_values_without_overriding_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in ("CC_TEST_NEW", "CC_TEST_QUOTED", "CC_TEST_EXISTING", "CC_TEST_EMPTY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("CC_TEST_EXISTING", "from-environment")
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        '# comment\n\nCC_TEST_NEW=value=with=equals\nCC_TEST_QUOTED="quoted"\n'
        "CC_TEST_EXISTING=from-file\nCC_TEST_EMPTY=\nnot a setting\n",
        encoding="utf-8",
    )

    load_dotenv(dotenv)

    assert os.environ["CC_TEST_NEW"] == "value=with=equals"
    assert os.environ["CC_TEST_QUOTED"] == "quoted"
    assert os.environ["CC_TEST_EXISTING"] == "from-environment"
    assert "CC_TEST_EMPTY" not in os.environ


def test_missing_file_is_ignored(tmp_path: Path) -> None:
    load_dotenv(tmp_path / "missing.env")
