"""Key values of data files, for row-level holdouts."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from osaudit._keys import KeyError_, keys


def test_formats(tmp_path: Path) -> None:
    (tmp_path / "a.json").write_text('{"problems": [{"id": 1}, {"id": "x"}], "n": 2}')
    (tmp_path / "b.jsonl").write_text('{"id": 3}\n\n{"id": 4}\n')
    (tmp_path / "c.csv").write_text("id,v\n5,a\n")
    (tmp_path / "notes.md").write_text("ignored")
    assert keys(tmp_path / "a.json", "id") == {"1", "x"}
    assert keys(tmp_path, "id") == {"1", "x", "3", "4", "5"}


@pytest.mark.parametrize("name, text, why", [
    ("a.json", '{"a": [], "b": []}', "exactly one such list"),
    ("a.jsonl", '{"other": 1}\n', "a row has no 'id'"),
    ("a.txt", "1\n", "cannot read keys of a .txt file"),
    ("a.json", "{", "Expecting"),
])
def test_unreadable(tmp_path: Path, name: str, text: str, why: str) -> None:
    (tmp_path / name).write_text(text)
    with pytest.raises(KeyError_, match=why):
        keys(tmp_path / name, "id")


@pytest.mark.skipif(importlib.util.find_spec("pyarrow") is not None, reason="pyarrow installed")
def test_parquet_needs_pyarrow(tmp_path: Path) -> None:
    (tmp_path / "a.parquet").write_bytes(b"PAR1")
    with pytest.raises(KeyError_, match="needs pyarrow"):
        keys(tmp_path / "a.parquet", "id")
