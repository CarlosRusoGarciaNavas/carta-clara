"""Smoke test: the package and its skeleton modules can be imported."""

import importlib

import pytest

MODULES = [
    "carta_clara",
    "carta_clara.ingest",
    "carta_clara.anonymize",
    "carta_clara.classify",
    "carta_clara.extract",
    "carta_clara.llm",
    "carta_clara.verify",
    "carta_clara.schemas",
    "carta_clara.web",
]


@pytest.mark.parametrize("name", MODULES)
def test_module_imports(name: str) -> None:
    assert importlib.import_module(name) is not None
