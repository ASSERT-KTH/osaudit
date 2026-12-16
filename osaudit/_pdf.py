"""Numbers printed in a PDF, with their page (reported as the line).

Text is extracted by poppler's `pdftotext`, never by a look-alike of that name. Masked, as in
LaTeX: quotes, numbered citations (`[4, p. 317]`), references to parts (`Section 4.3`), list
labels (`(4) Codification`), and lines holding only a number (page and section numbers). The
reference list is skipped: from the last line that reads only "References" to the end.
"""

from __future__ import annotations

import functools
import os
import re
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

from ._number import NUMBER, PART, Num, make

PDF_NUMBER = re.compile(NUMBER + r"(\s*%)?")
QUOTE = re.compile(r"“[^”]*”|``.*?''|\"[^\"\n]*\"", re.DOTALL)
CITATION = re.compile(r"\[\s*\d+(?:\s*[,–-]\s*\d+)*(?:\s*,\s*(?:pp?|ch|sec)\.\s*[\w.–-]+)?\s*\]")
LONE_NUMBER = re.compile(r"^[ \t]*[\d.]+[ \t]*$", re.MULTILINE)
LIST_LABEL = re.compile(r"^[ \t]*\(?\d+[.)][ \t]", re.MULTILINE)
REFERENCES = re.compile(r"^\s*(?:\d+\s+)?references\s*$", re.IGNORECASE | re.MULTILINE)


class PdfError(Exception):
    pass


ENV = "OSAUDIT_PDFTOTEXT"
INSTALL = "install poppler-utils (apt install poppler-utils, brew install poppler)"


def _is_poppler(exe: str) -> bool:
    try:
        r = subprocess.run([exe, "-v"], capture_output=True, text=True, timeout=30)
    except OSError:
        return False
    return "poppler" in (r.stdout + r.stderr).lower()


@functools.cache
def pdftotext() -> str:
    """The poppler `pdftotext`: from $OSAUDIT_PDFTOTEXT, else the first poppler one on PATH.

    Only poppler: the page numbers and the numbers an `osaudit.toml` allows depend on its
    output, so a look-alike earlier on PATH (another engine behind the same name) is skipped.
    """
    if exe := os.environ.get(ENV):
        if not _is_poppler(exe):
            raise PdfError(f"{ENV}={exe} is not poppler's pdftotext; {INSTALL}")
        return exe
    skipped = []
    for d in os.environ.get("PATH", "").split(os.pathsep):
        cand = shutil.which("pdftotext", path=d) if d else None
        if cand is None or cand in skipped:
            continue
        if _is_poppler(cand):
            return cand
        skipped.append(cand)
    why = f"skipped, not poppler: {', '.join(skipped)}; " if skipped else ""
    raise PdfError(f"no poppler pdftotext found ({why}{INSTALL}, or set {ENV})")


def text_of(path: Path) -> str:
    exe = pdftotext()
    r = subprocess.run([exe, "-layout", str(path), "-"], capture_output=True, text=True)
    if r.returncode != 0:
        raise PdfError(f"pdftotext failed on {path}: {r.stderr.strip()}")
    return r.stdout


def pages(text: str) -> list[str]:
    """The pages of `text` (form-feed separated), without the reference list."""
    refs = list(REFERENCES.finditer(text))
    if refs:
        text = text[: refs[-1].start()]
    return text.split("\f")


def numbers(file: str, text: str) -> Iterator[Num]:
    for page, body in enumerate(pages(text), 1):
        for pat in (QUOTE, CITATION, PART, LONE_NUMBER, LIST_LABEL):
            body = pat.sub(" ", body)
        for m in PDF_NUMBER.finditer(body):
            pct = m.group(4) is not None
            yield make(file, page, m.group(0).strip(), m.group(2), m.group(3), pct, m.group(1))
