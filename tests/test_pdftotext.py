"""Choice of the pdftotext binary: poppler only, never a look-alike first on PATH."""

from __future__ import annotations

from pathlib import Path

import pytest

from osaudit import _pdf

POPPLER_V = "pdftotext version 25.03.0\nCopyright 2005-2025 The Poppler Developers\n"
IMPOSTOR_V = "pdftotext version (PyMuPDF-backed drop-in)\n"


def fake(dir: Path, version: str, text: str) -> Path:
    """A `pdftotext` script printing `version` for -v (on stderr, as poppler does) and `text`."""
    dir.mkdir(parents=True, exist_ok=True)
    exe = dir / "pdftotext"
    exe.write_text(
        "#!/bin/sh\n"
        f'if [ "$1" = -v ]; then printf %s "{version}" >&2; exit 0; fi\n'
        f'printf %s "{text}"\n'
    )
    exe.chmod(0o755)
    return exe


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(_pdf.ENV, raising=False)
    _pdf.pdftotext.cache_clear()


def test_poppler_on_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # positive
    exe = fake(tmp_path / "p", POPPLER_V, "page one")
    monkeypatch.setenv("PATH", str(exe.parent))
    assert _pdf.pdftotext() == str(exe)
    assert _pdf.text_of(tmp_path / "x.pdf") == "page one"


def test_impostor_first_on_path_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    impostor = fake(tmp_path / "a", IMPOSTOR_V, "wrong")
    poppler = fake(tmp_path / "b", POPPLER_V, "right")
    monkeypatch.setenv("PATH", f"{impostor.parent}:{poppler.parent}")
    assert _pdf.pdftotext() == str(poppler)
    assert _pdf.text_of(tmp_path / "x.pdf") == "right"


def test_only_impostor_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    impostor = fake(tmp_path / "a", IMPOSTOR_V, "wrong")
    monkeypatch.setenv("PATH", str(impostor.parent))
    with pytest.raises(_pdf.PdfError) as e:
        _pdf.pdftotext()
    msg = str(e.value)
    assert str(impostor) in msg and "poppler-utils" in msg and _pdf.ENV in msg


def test_none_on_path_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(_pdf.PdfError, match="poppler-utils"):
        _pdf.pdftotext()


def test_env_override_must_be_poppler(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    poppler = fake(tmp_path / "b", POPPLER_V, "right")
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv(_pdf.ENV, str(poppler))
    assert _pdf.pdftotext() == str(poppler)
    _pdf.pdftotext.cache_clear()
    monkeypatch.setenv(_pdf.ENV, str(fake(tmp_path / "a", IMPOSTOR_V, "wrong")))
    with pytest.raises(_pdf.PdfError, match="not poppler"):
        _pdf.pdftotext()
