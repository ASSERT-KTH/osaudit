"""The key values of a data file: which rows (problems, tasks, examples) an input holds.

For a row-level holdout (`seen_keys` of an exploration log, `--derived-from` of a run): JSON (a
list of objects, or an object with one such list), JSON Lines and CSV are read with the standard
library; Parquet needs pyarrow. A directory holds the keys of every file of these kinds in it.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any


class KeyError_(Exception):
    """The keys of a file cannot be read."""


def _rows(doc: Any) -> list[Any]:
    if isinstance(doc, list):
        return doc
    if isinstance(doc, dict):
        lists = [v for v in doc.values() if isinstance(v, list)]
        if len(lists) == 1:
            return lists[0]
    raise KeyError_("not a list of objects, nor an object holding exactly one such list")


def _file(path: Path, key: str) -> set[str]:
    suffix = path.suffix.lower()
    if suffix == ".json":
        rows = _rows(json.loads(path.read_text()))
    elif suffix in (".jsonl", ".ndjson"):
        rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    elif suffix in (".csv", ".tsv"):
        with path.open(newline="") as f:
            rows = list(csv.DictReader(f, delimiter="\t" if suffix == ".tsv" else ","))
    elif suffix == ".parquet":
        try:
            import pyarrow.parquet as pq  # type: ignore[import-not-found,unused-ignore]
        except ImportError as e:
            raise KeyError_("reading Parquet needs pyarrow") from e
        rows = pq.read_table(path, columns=[key]).to_pylist()
    else:
        raise KeyError_(f"cannot read keys of a {suffix or 'suffix-less'} file")
    out = set()
    for r in rows:
        if not (isinstance(r, dict) and key in r):
            raise KeyError_(f"a row has no {key!r}")
        out.add(str(r[key]))
    return out


READABLE = (".json", ".jsonl", ".ndjson", ".csv", ".tsv", ".parquet")


def keys(path: Path, key: str) -> set[str]:
    """Every value of `key` in the rows of `path` (a file or a directory of files)."""
    try:
        if not path.is_dir():
            return _file(path, key)
        files = [p for p in sorted(path.rglob("*")) if p.suffix.lower() in READABLE]
        if not files:
            raise KeyError_("no JSON, JSON Lines, CSV or Parquet file in it")
        return set().union(*(_file(p, key) for p in files))
    except (OSError, ValueError) as e:
        raise KeyError_(str(e)) from e
