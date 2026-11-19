"""Machine-readable audit coverage: every extracted claim's disposition and masked regions.

This is an opt-in inventory, not a finding stream. It shares number extraction, result matching,
allowances and derivations with ``osaudit numbers``. A clean normal audit therefore remains []
while coverage explains what that [] inspected.
"""

from __future__ import annotations

import json
from typing import Any

from . import _md, _numbers, _tex
from ._config import Config
from ._number import Values
from ._results import Results

SCHEMA = "osaudit/coverage-v1"


def _line_ranges(original: str, masked: str) -> list[dict[str, Any]]:
    """Maximal non-newline source spans whose mask differs, as half-open column ranges."""
    regions = []
    start = None
    for i, (before, after) in enumerate(zip(original, masked, strict=True)):
        differs = before != after
        if differs and start is None:
            start = i
        if start is not None and (not differs or i + 1 == len(original)):
            end = i if not differs else i + 1
            line = original.count("\n", 0, start) + 1
            first = start - original.rfind("\n", 0, start) - 1
            last = end - original.rfind("\n", 0, end) - 1
            regions.append({"line": line, "start": first, "end": last})
            start = None
    return regions


def masked_regions(cfg: Config) -> list[dict[str, Any]]:
    """Regions hidden from claim extraction, grouped by source and masking kind."""
    out = []
    for kind, files, mask in (("tex", cfg.tex, _tex.mask), ("markdown", cfg.md, _md.mask)):
        for path in files:
            text = path.read_text()
            for region in _line_ranges(text, mask(text)):
                out.append({"file": cfg.rel(path), "kind": kind, **region})
    # PDF extraction exposes page text, not a separate source mask.
    return out


def report(cfg: Config) -> dict[str, Any]:
    results = Results.load(list(cfg.results))
    values = Values(results.values)
    numbers = list(_numbers.paper_numbers(cfg))
    hits, ambiguous = _numbers._dispositions(cfg)
    findings = _numbers.check(cfg)
    entry_findings = {f.line: f.rule for f in findings
                      if f.file == cfg.rel(cfg.path) and f.rule.startswith("numbers/")}
    claims = []
    for i, n in enumerate(numbers):
        indices = [] if set(hits[i]) & ambiguous else hits[i]
        detail: dict[str, Any] = {}
        if indices:
            entries = [cfg.entries[j] for j in indices]
            dispositions = sorted({"derivation" if e.kind == "derive" else "allowance"
                                   for e in entries})
            disposition = dispositions[0] if len(dispositions) == 1 else "finding"
            if disposition == "derivation":
                detail["expression"] = entries[0].expr
            elif disposition == "allowance":
                detail["reason"] = entries[0].reason
                detail["cite"] = entries[0].cite
            else:
                detail["entries"] = [cfg.rel(cfg.path) + ":" + str(e.line) for e in entries]
        elif values.matches(n):
            disposition = "result"
            detail["values"] = values.names(n)
        else:
            disposition = "finding"
        rule = next((entry_findings[cfg.entries[j].line] for j in indices
                     if cfg.entries[j].line in entry_findings),
                    "numbers/untraced" if disposition == "finding" else None)
        claims.append({"file": n.file, "line": n.line, "value": n.text,
                       "disposition": disposition, "finding": rule, **detail})
    result_files = []
    for path in cfg.results:
        name = cfg.rel(path)
        command = None
        if not any(m.file == name for m in cfg.manual):
            from . import _provenance
            prov, _ = _provenance.parse(json.loads(path.read_text()))
            command = prov.command if prov else None
        effective = cfg.instruments_of(name, command)
        source = ("explicit" if any(d.file == name for d in cfg.depends) else
                  "command" if command is not None and effective != cfg.instruments else "all")
        result_files.append({"file": name, "manual": any(m.file == name for m in cfg.manual),
                             "dependency_source": source,
                             "instruments": [cfg.rel(p) for p in effective]})
    return {"schema": SCHEMA, "documents": [cfg.rel(p) for p in (*cfg.tex, *cfg.md)] +
            ([cfg.rel(cfg.pdf)] if cfg.pdf is not None else []),
            "results": result_files, "claims": claims, "masked_regions": masked_regions(cfg)}


def render_text(data: dict[str, Any]) -> str:
    claims = data["claims"]
    counts = {kind: sum(c["disposition"] == kind for c in claims)
              for kind in ("result", "derivation", "allowance", "finding")}
    return (f"{len(data['documents'])} documents, {len(data['results'])} results, "
            f"{len(claims)} claims: " + ", ".join(f"{v} {k}" for k, v in counts.items()) +
            f"; {len(data['masked_regions'])} masked regions\n")


def render(data: dict[str, Any], as_json: bool) -> str:
    return json.dumps(data, indent=1) + "\n" if as_json else render_text(data)
