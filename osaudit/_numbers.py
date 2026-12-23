"""`osaudit numbers`: every number of the paper is a results value, a derivation, or allowed.

Rules:
  numbers/untraced         a printed number matches no results value, derivation or allow entry
  numbers/derive-mismatch  a derivation evaluates to another value than the one it declares
  numbers/derive-unknown   a derivation names a results value that does not exist, or NaN/Infinity
  numbers/chance-match     a printed number matches a results value only directly, but the
                           results are so dense that most numbers printed like it match too
                           (more than CHANCE of its NEIGHBOURS): the match traces nothing, a
                           derivation naming the value does
  numbers/unused           a derivation or allow entry matches no number of the paper
  numbers/exploratory-unlabelled
                           a number traced to exploratory results (provenance mode, or none
                           when other results have one, see `osaudit study`) whose paragraph
                           (in a PDF, page) does not say "exploratory": a derivation is
                           exploratory when any operand is, a direct match when every matching
                           value is
"""

from __future__ import annotations

import ast
import os
import re
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Iterator
from decimal import Decimal
from itertools import islice

from . import _md, _pdf, _study, _tex
from ._config import Config, Entry
from ._findings import Finding
from ._number import NEIGHBOURS, Num, Values, close
from ._results import Results

MAX_CANDIDATES = 3
MAX_EXPRESSIONS = 1000
# Above this many of its NEIGHBOURS matching a value, a direct match of a number is chance.
CHANCE = NEIGHBOURS // 2


def paper_numbers(cfg: Config) -> Iterator[Num]:
    for f in cfg.tex:
        yield from _tex.numbers(cfg.rel(f), f.read_text())
    if cfg.pdf is not None:
        yield from _pdf.numbers(cfg.rel(cfg.pdf), _pdf.text_of(cfg.pdf))
    for f in cfg.md:
        yield from _md.numbers(cfg.rel(f), f.read_text(), declared=True)


def _printed(v: Decimal) -> str:
    return format(v.normalize(), "f") if v == v.to_integral_value() else format(v, ".6g")


def _shown(n: Num, v: Decimal) -> str:
    """`v` rounded as `n` is printed, for messages."""
    x = 100 * v if n.percent else v
    q = x.quantize(Decimal(10) ** -n.decimals)
    return f"{q:,}" + ("%" if n.percent else "")


def _expressions(n: Num, named: list[tuple[str, Decimal]]) -> Iterator[str]:
    """The single-operation expressions over the counts `named` that print as `n`."""
    by_value: dict[Decimal, list[str]] = {}
    for k, v in named:
        by_value.setdefault(v, []).append(k)
    if not n.percent and n.decimals == 0:
        for a, va in named:
            for b in by_value.get(va - n.value, []):
                yield f"{a} - {b}"
            for b in by_value.get(n.value - va, []):
                if a < b:
                    yield f"{a} + {b}"
        return
    # The shares va / vb that `close` can accept lie within half a unit of n, or of n / 100
    # for a percent: look up the va of each vb in that range, not every pair.
    half = Decimal(5) * Decimal(10) ** -(n.decimals + 1)
    targets = [(n.value, half)] + ([(n.value / 100, half / 100)] if n.percent else [])
    distinct = sorted(by_value)
    for vb in distinct:
        if vb == 0:
            continue
        vas: set[Decimal] = set()
        for t, h in targets:
            lo, hi = sorted(((t - h) * vb, (t + h) * vb))
            vas.update(distinct[bisect_left(distinct, lo):bisect_right(distinct, hi)])
        for va in sorted(vas):
            if close(n, va / vb):
                yield from (f"{a} / {b}" for a in by_value[va] for b in by_value[vb] if a != b)


def candidates(n: Num, values: dict[str, Decimal]) -> list[str]:
    """Up to MAX_CANDIDATES single-operation expressions over results values that print as `n`.

    Operands are counts (JSON integers): a sum or difference of counts, or a share of two counts.
    Expressions within one results file come first, then those whose operands are closest in
    the results tree (`survey.by_age.young.complete / survey.total`), then the shortest.
    None when more than MAX_EXPRESSIONS print as `n`: the results are too dense to guess from.
    """
    named = sorted((k, v) for k, v in values.items()
                   if not k.endswith(" (key)") and v.as_tuple().exponent == 0)
    out = list(islice(_expressions(n, named), MAX_EXPRESSIONS + 1))
    if len(out) > MAX_EXPRESSIONS:
        return []

    def rank(e: str) -> tuple[int, int, int, str]:
        a, b = (re.split(r"[.\[]", x) for x in e.split(" ", 2)[::2])
        shared = len(os.path.commonprefix([a, b]))
        return (a[0] != b[0], len(a) + len(b) - 2 * shared, len(e), e)

    return sorted(out, key=rank)[:MAX_CANDIDATES]


def _stem(name: str) -> str:
    return re.split(r"[.\[ ]", name, maxsplit=1)[0]


def _expr_stems(expr: str) -> set[str]:
    """The results files an expression reads: the root name of each operand."""
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        return set()
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}


def _contexts(cfg: Config) -> dict[str, list[str]]:
    """For each paper file, the text around each line: its paragraph (LaTeX, Markdown) or page
    (PDF)."""
    out: dict[str, list[str]] = {}
    for f in (*cfg.tex, *cfg.md):
        lines = f.read_text().splitlines()
        paragraphs, start = [], 0
        for i, line in enumerate([*lines, ""]):
            if not line.strip():
                paragraphs += ["\n".join(lines[start:i])] * (i - start + 1)
                start = i + 1
        out[cfg.rel(f)] = ["", *paragraphs]
    if cfg.pdf is not None:
        out[cfg.rel(cfg.pdf)] = ["", *_pdf.pages(_pdf.text_of(cfg.pdf))]
    return out


def _cited_context(cfg: Config, n: Num, key: str) -> bool:
    """Whether the source text on the number's line cites ``key``.

    This intentionally inspects source context, not the number-masked text: LaTeX citations are
    masked because their keys are not claims, while an allowance's citation scope names one.
    """
    if cfg.pdf is not None and n.file == cfg.rel(cfg.pdf):
        return False
    files = [p for p in (*cfg.tex, *cfg.md) if cfg.rel(p) == n.file]
    if not files:
        return False
    lines = files[0].read_text().splitlines()
    if n.line > len(lines):
        return False
    cite = rf"\\[A-Za-z]*cite[A-Za-z]*\*?(?:\[[^]]*\])*\{{[^}}]*\b{re.escape(key)}\b"
    return bool(re.search(cite, lines[n.line - 1]))


def _entry_hits(e: Entry, candidates: list[Num], cfg: Config) -> tuple[list[int], bool]:
    """Indices of occurrences an entry covers, and whether its scope is ambiguous."""
    if e.occurrence_line is None:
        return [i for i, n in enumerate(candidates) if e.covers(n)], False
    possible = [i for i, n in enumerate(candidates)
                if e.covers(n) and n.line == e.occurrence_line]
    if e.occurrence is not None:
        selected = possible[e.occurrence - 1:e.occurrence]
        ambiguous = False
    else:
        selected, ambiguous = possible, len(possible) > 1
    return [i for i in selected
            if e.cite is None or _cited_context(cfg, candidates[i], e.cite)], ambiguous


def exploratory_unlabelled(cfg: Config, results: Results) -> list[Finding]:
    exploratory = _study.exploratory(cfg)
    if not exploratory:
        return []
    contexts = _contexts(cfg)
    out = []
    numbers = list(paper_numbers(cfg))
    hits, ambiguous = _dispositions(cfg)
    for i, n in enumerate(numbers):
        indices = [] if set(hits[i]) & ambiguous else hits[i]
        entries = [cfg.entries[j] for j in indices]
        if entries:
            stems = {s for e in entries if e.expr for s in _expr_stems(e.expr)}
            tainted = bool(stems & exploratory)
        else:
            stems = {_stem(k) for k, v in results.values.items() if close(n, v)}
            tainted = bool(stems) and stems <= exploratory
        if not tainted:
            continue
        lines = contexts.get(n.file, [])
        context = lines[n.line] if n.line < len(lines) else ""
        if "exploratory" not in context.lower():
            out.append(Finding(n.file, n.line, "numbers/exploratory-unlabelled",
                               f"{n.text} comes from exploratory results "
                               f"({', '.join(sorted(stems & exploratory))}); say so where it is "
                               "printed: its p-values and intervals are not calibrated"))
    return out


def _dispositions(cfg: Config) -> tuple[dict[int, list[int]], set[int]]:
    """Entry indices covering each number, plus ambiguous scoped entries.

    The number inventory is materialized once so exact occurrence matching, stale entries and
    exploratory labelling all use the same deterministic source order.
    """
    numbers = list(paper_numbers(cfg))
    hits: dict[int, list[int]] = {i: [] for i in range(len(numbers))}
    ambiguous: set[int] = set()
    for j, e in enumerate(cfg.entries):
        matches, unclear = _entry_hits(e, numbers, cfg)
        if unclear:
            ambiguous.add(j)
        for i in matches:
            hits[i].append(j)
    return hits, ambiguous


def check(cfg: Config) -> list[Finding]:
    results = Results.load(list(cfg.results))
    values = Values(results.values)
    toml = cfg.rel(cfg.path)
    findings: list[Finding] = []

    broken: set[int] = set()
    for i, e in enumerate(cfg.entries):
        if e.kind != "derive":
            continue
        assert e.expr is not None
        try:
            v = results.evaluate(e.expr)
        except ValueError as err:
            findings.append(Finding(toml, e.line, "numbers/derive-unknown", str(err)))
            broken.add(i)
            continue
        if not close(e.num, v):
            findings.append(Finding(
                toml, e.line, "numbers/derive-mismatch",
                f"{e.num.text} declared, but {e.expr} = {_printed(v)}, printed {_shown(e.num, v)}"))
            broken.add(i)

    # A broken entry still covers its number: the defect is reported once, on the entry.
    hits_by_number, ambiguous = _dispositions(cfg)
    used: set[int] = {j for hits in hits_by_number.values() for j in hits} - ambiguous
    for n, hits in zip(paper_numbers(cfg), hits_by_number.values(), strict=True):
        if hits:
            continue
        if values.matches(n):
            if (chance := values.neighbours_matched(n)) > CHANCE:
                names = [k for k in values.names(n) if not k.endswith(" (key)")]
                names = names[:MAX_CANDIDATES]
                findings.append(Finding(
                    n.file, n.line, "numbers/chance-match",
                    f"{n.text} matches a results value, but so do {chance} of the {NEIGHBOURS} "
                    "numbers printed like it nearest to it: name its value in a "
                    "[[numbers.derive]]" + (", expr: " + " | ".join(names) if names else ""),
                    tuple(names)))
            continue
        cands = candidates(n, results.values)
        msg = f"{n.text} matches no results value, derivation or allow entry"
        if cands:
            msg += "; candidate expr: " + " | ".join(cands)
        findings.append(Finding(n.file, n.line, "numbers/untraced", msg, tuple(cands)))

    for i, e in enumerate(cfg.entries):
        if i in ambiguous:
            findings.append(Finding(
                toml, e.line, "numbers/ambiguous-allow",
                f"allow {e.num.text} at {e.file}:{e.occurrence_line} matches multiple "
                "occurrences; add occurrence = N (count equal values on that line)"))
        elif i not in used and i not in broken:
            where = f" in {e.file}" if e.file else ""
            findings.append(Finding(toml, e.line, "numbers/unused",
                                    f"{e.kind} {e.num.text} matches no number of the paper{where}"))
    for i, e in enumerate(cfg.entries):
        count = sum(i in hits for hits in hits_by_number.values())
        if e.kind == "allow" and e.occurrence_line is None and count > 1:
            findings.append(Finding(
                toml, e.line, "numbers/broad-allow",
                f"allow {e.num.text} covers {count} occurrences; add file, line and occurrence "
                "to cover only the justified one"))
    findings += exploratory_unlabelled(cfg, results)
    return sorted(findings, key=lambda f: (f.file, f.line, f.rule, f.message))


def render(findings: Iterable[Finding]) -> str:
    return "".join(f"{f}\n" for f in findings)
