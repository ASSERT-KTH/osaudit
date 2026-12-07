"""Coverage inventory agrees with the normal number audit and exposes masking."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from osaudit._cli import main
from osaudit._config import AUDIT
from osaudit._coverage import report

FIXTURES = Path(__file__).parent / "fixtures"


def coverage(root: Path, capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    assert main(["coverage", "--root", str(root), "--json"]) == 0
    data: dict[str, Any] = json.loads(capsys.readouterr().out)
    return data


def test_clean_fixture_inventory(capsys: pytest.CaptureFixture[str]) -> None:
    data = coverage(FIXTURES / "clean", capsys)
    assert data["schema"] == "osaudit/coverage-v1"
    assert data["documents"] == ["paper/results.tex"]
    assert {c["disposition"] for c in data["claims"]} == {"result", "derivation", "allowance"}
    derived = next(c for c in data["claims"] if c["disposition"] == "derivation"
                   and c["value"] == "392")
    assert derived["value"] == "392" and derived["expression"]
    assert data["masked_regions"]
    assert main(["numbers", "--root", str(FIXTURES / "clean"), "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_untraced_number_is_a_finding(capsys: pytest.CaptureFixture[str]) -> None:
    data = coverage(FIXTURES / "stale-age", capsys)
    assert any(c["disposition"] == "derivation" and c["finding"] == "numbers/derive-mismatch"
               for c in data["claims"])


def test_masked_math_is_visible_but_not_claimed(tmp_path: Path) -> None:
    (tmp_path / "paper.md").write_text("40 states.\n$n=3$ and $k=4$ are formula components.\n")
    (tmp_path / "osaudit.toml").write_text(
        f'schema = "{AUDIT}"\n[paper]\nmd = ["paper.md"]\n')
    # Call the API directly; this test exercises the shared report path.
    from osaudit._config import load
    data = report(load(tmp_path))
    assert [c["value"] for c in data["claims"]] == ["40"]
    assert data["masked_regions"]
    assert "1 documents, 0 results, 1 claims: 1 result" not in str(data)


def test_empty_inventory_and_text_summary(tmp_path: Path,
                                           capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "paper.tex").write_text("No numbers.\n")
    (tmp_path / "osaudit.toml").write_text(
        f'schema = "{AUDIT}"\n[paper]\ntex = ["paper.tex"]\n')
    data = coverage(tmp_path, capsys)
    assert data["claims"] == [] and data["results"] == []
    assert main(["coverage", "--root", str(tmp_path)]) == 0
    assert "0 claims" in capsys.readouterr().out
