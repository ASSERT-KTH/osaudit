"""Numbers printed by a Markdown document, with their line.

A Markdown document declared in `[paper] md` is audited. TOML front matter (`+++ ... +++`) is
optional; its structured data is not prose. Explicit declaration is what marks a third-party
manuscript as a document whose claims are meant to be traced; undeclared Markdown is never read.

What is not a claim of the document's prose is masked before numbers are searched, newlines
kept: the front matter itself (data, not prose), fenced and inline code, link and image targets,
HTML comments and tags, quotes in double quotes, TeX inline/display math, numbered citations and
cross-references, and the bibliography after the final References heading. Formula components and
locators are not empirical claims; quantitative prose such as "40 states" remains audited. Dates
(`2026-10-20`), references to parts (`Section 4.3`, `Table 1`), list labels and table separator
rows are also masked. In a range with one percent sign (`89–100%`), both ends are percents.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from ._frontmatter import span
from ._number import NUMBER, Num, make

MD_NUMBER = re.compile(NUMBER + r"(\s*%)?")
# Mask math before Markdown constructs: a formula can contain backticks or brackets.
MATH = re.compile(r"(?<!\\)\$\$.*?(?<!\\)\$\$|(?<!\\)\$[^\s$][^$\n]*?(?<!\s)(?<!\\)\$", re.DOTALL)
# A document part is a locator, including Theorem 1.1 and the parenthesized (7.15a).
PART = re.compile(
    r"\b(?:sections?|sec\.|tables?|tab\.|figures?|fig\.|definitions?|equations?|eq\.|appendix"
    r"|chapters?|ch\.|pages?|pp?\.|theorems?|lemmas?|propositions?|corollar(?:y|ies)|remarks?)"
    r"(?:\s|~)*\d+(?:\.\d+)*(?:[a-z])?(?:\s*[-–]\s*\d+(?:\.\d+)*)?"
    r"|\(\d+(?:\.\d+)+[a-z]?\)", re.IGNORECASE)
# A numbered citation, optionally a comma-separated list: [1], [2, Theorem 5.7], [1, 3].
CITATION = re.compile(
    r"(?<!\!)\[\s*\d+(?:\s*[,;]\s*(?:\d+|[A-Za-z]+\s+\d+(?:\.\d+)*))*"
    r"\s*(?:,\s*[A-Za-z]+\s+\d+(?:\.\d+)*)?\s*\]")
BIBLIOGRAPHY = re.compile(r"^#{1,6}[ \t]+References[ \t]*#*[ \t]*$.*\Z", re.MULTILINE | re.DOTALL)
FENCE = re.compile(r"^(```|~~~).*?^\1[ \t]*$", re.DOTALL | re.MULTILINE)
INLINE_CODE = re.compile(r"(`+)(?:(?!\1).)+?\1", re.DOTALL)
LINK_TARGET = re.compile(r"\]\([^)\n]*\)|<https?://[^>\n]*>|\bhttps?://\S+")
HTML = re.compile(r"<!--.*?-->|<[A-Za-z/][^>\n]*>", re.DOTALL)
QUOTE = re.compile(r"“[^”]*”|\"[^\"\n]*\"")
LIST_LABEL = re.compile(r"^[ \t]*\d+[.)][ \t]", re.MULTILINE)
TABLE_RULE = re.compile(r"^[ \t]*\|?[ \t:|-]+\|[ \t:|-]*$", re.MULTILINE)
DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?\b")
# "89–100%": the percent sign applies to both ends of the range.
PERCENT_RANGE = re.compile(r"(\d+(?:\.\d+)?)(\s*[–-]\s*\d+(?:\.\d+)?\s*%)")


def _blank(m: re.Match[str]) -> str:
    return re.sub(r"[^\n]", " ", m.group(0))


def audited(text: str, declared: bool = False) -> bool:
    """Whether to audit: an explicitly declared document, or legacy TOML front matter."""
    return declared or span(text) > 0


def mask(text: str) -> str:
    """The text with every non-claim region replaced by spaces, newlines kept."""
    n = span(text)
    text = re.sub(r"[^\n]", " ", text[:n]) + text[n:]
    text = MATH.sub(_blank, text)
    text = BIBLIOGRAPHY.sub(_blank, text)
    text = CITATION.sub(_blank, text)
    for pat in (FENCE, HTML, INLINE_CODE, LINK_TARGET, QUOTE, DATE, PART, LIST_LABEL,
                TABLE_RULE):
        text = pat.sub(_blank, text)
    return PERCENT_RANGE.sub(lambda m: f"{m.group(1)}%{m.group(2)}", text)


def numbers(file: str, text: str, declared: bool = False) -> Iterator[Num]:
    if not audited(text, declared):
        return
    masked = mask(text)
    for m in MD_NUMBER.finditer(masked):
        line = masked.count("\n", 0, m.start()) + 1
        yield make(file, line, m.group(0).strip(), m.group(2), m.group(3), m.group(4) is not None,
                   m.group(1))
