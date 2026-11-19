"""Precise line/occurrence and citation scopes for number allowances."""

from __future__ import annotations

from pathlib import Path

import pytest

from osaudit._config import AUDIT, ConfigError, load
from osaudit._numbers import check

CONFIG = f"""\
schema = "{AUDIT}"
[paper]
tex = ["paper.tex"]
[results]
files = ["results.json"]
[[numbers.allow]]
value = "2026"
reason = "cited publication year"
{{scope}}
"""


def fixture(tmp_path: Path, paper: str, scope: str) -> Path:
    (tmp_path / "paper.tex").write_text(paper)
    (tmp_path / "results.json").write_text('{"other": 1}\n')
    (tmp_path / "osaudit.toml").write_text(CONFIG.format(scope=scope))
    return tmp_path


def found(root: Path) -> list[tuple[str, int, str]]:
    return [(f.file, f.line, f.rule) for f in check(load(root))]


def test_exact_line_and_occurrence(tmp_path: Path) -> None:  # known-positive
    root = fixture(tmp_path, "The year 2026 and repeated 2026.\nOther paper prose.\n2026 here.\n",
                   'file = "paper.tex"\nline = 1\noccurrence = 2\n')
    assert found(root) == [("paper.tex", 1, "numbers/untraced"),
                           ("paper.tex", 3, "numbers/untraced")]


def test_line_without_occurrence_rejects_ambiguity(tmp_path: Path) -> None:  # boundary
    root = fixture(tmp_path, "The year 2026 and repeated 2026.\n2026 here.\n",
                   'file = "paper.tex"\nline = 1\n')
    assert found(root) == [("osaudit.toml", 6, "numbers/ambiguous-allow"),
                           ("paper.tex", 2, "numbers/untraced")]


def test_occurrence_is_within_selected_line(tmp_path: Path) -> None:
    root = fixture(tmp_path, "The year 2026 and repeated 2026.\n",
                   'file = "paper.tex"\nline = 1\noccurrence = 1\n')
    assert found(root) == [("paper.tex", 1, "numbers/untraced")]


def test_stale_line_is_actionable(tmp_path: Path) -> None:  # known-negative
    root = fixture(tmp_path, "The year 2026 is here.\n", 'file = "paper.tex"\nline = 2\n')
    assert found(root) == [("osaudit.toml", 6, "numbers/unused"),
                           ("paper.tex", 1, "numbers/untraced")]


def test_citation_key_scopes_same_value(tmp_path: Path) -> None:
    root = fixture(tmp_path,
                   "Cited work\\cite{smith2026} appeared in 2026; another year is 2026.\n",
                   'file = "paper.tex"\nline = 1\noccurrence = 1\ncite = "smith2026"\n')
    assert found(root) == [("paper.tex", 1, "numbers/untraced")]


def test_wrong_citation_key_does_not_cover(tmp_path: Path) -> None:
    root = fixture(tmp_path, "Cited work\\cite{smith2026} appeared in 2026.\n",
                   'file = "paper.tex"\nline = 1\noccurrence = 1\ncite = "other"\n')
    assert found(root) == [("osaudit.toml", 6, "numbers/unused"),
                           ("paper.tex", 1, "numbers/untraced")]


def test_legacy_allowance_unchanged(tmp_path: Path) -> None:
    root = fixture(tmp_path, "The year 2026.\n", 'file = "paper.tex"\n')
    assert found(root) == []


def test_legacy_overbroad_allowance_is_warned_once(tmp_path: Path) -> None:
    root = fixture(tmp_path, "The year 2026 and repeated 2026.\nAlso 2026.\n", "")
    assert found(root) == [("osaudit.toml", 6, "numbers/broad-allow")]


def test_selectors_need_file_and_positive_integers(tmp_path: Path) -> None:
    root = fixture(tmp_path, "The year 2026.\n", "line = 1\n")
    with pytest.raises(ConfigError, match="line.*file"):
        load(root)
    root = fixture(tmp_path, "The year 2026.\n", 'file = "paper.tex"\noccurrence = 0\n')
    with pytest.raises(ConfigError, match="positive"):
        load(root)
