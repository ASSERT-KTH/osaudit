"""`osaudit study`: a CONFIRMATORY result is what it claims, proved from git alone.

A results file is confirmatory when its provenance says `"mode": "confirmatory"` and names its
pre-registration in `"study"`; exploratory with `"mode": "exploratory"` and its exploration log.
A file without a mode is unlabelled: exploratory, since nothing shows it is confirmatory, and its
inputs count as seen.
Formats: CONVENTIONS.md of https://github.com/ASSERT-KTH/assert-research-agent (Study).

Rules, for every confirmatory results file:
  study/not-preregistered  its pre-registration is absent at the recorded commit, or has no
                           valid front matter (hypothesis, data, alpha, m, ... missing)
  study/prereg-mismatch    the command runs no registered experiment, or an input is outside
                           the registered data
  study/amended            the pre-registration changed between its first commit and the run
                           without an [[amendments]] entry, or was amended after data was seen:
                           an amendment without `scope` makes the whole result exploratory; one
                           with `scope` only the decisions it names and those gated by the checks
                           it names, which the provenance must mark exploratory in `decisions`
  study/data-reused        an input was seen before the run: same sha256 as an input of a
                           non-confirmatory result whose run (`now`) is not later than this
                           one's, or overlapping the data_seen path of a log first committed
                           before this run: in the history of the run's commit (an order that
                           survives a rebase), or, outside it, with a committer date no later
                           than the run (a secondary signal, which can only add findings).
                           An input derived from seen data (run --derived-from INPUT SOURCE
                           KEY) is unseen only if none of its KEY values is in the seen_keys
                           of a log for SOURCE (and some log records them).
  study/derived-undeclared an input named, at the run's commit, by a committed script that also
                           names seen data, without --derived-from: perhaps a copy of seen rows.
                           Exploring a confirmatory result's data afterwards does not undo
                           the confirmation (the data is then spent for any later
                           registration, which this same rule refuses).

Rule, for every exploratory results file:
  study/holdout-touched    an input overlaps the `holdout` of its own exploration log, before any
                           confirmatory run read it: the data reserved for the confirmation is
                           spent. Here by path; `osaudit run --explore` also refuses a copy.
"""

from __future__ import annotations

import json
import posixpath
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from . import _git, _keys, _provenance
from ._config import Config, study_context
from ._findings import Finding
from ._frontmatter import front_matter
from ._schema import LOG, PREREG

__all__ = ["check", "front_matter", "log_problems", "precheck", "prereg_problems"]

MODES = ("confirmatory", "exploratory")
TEXT_FIELDS = ("hypothesis", "null", "statistic", "go", "stop", "disaster")
LIST_FIELDS = ("experiments", "data")
CORRECTIONS = ("holm", "bonferroni", "hochberg", "benjamini-hochberg", "none")


def prereg_problems(fm: dict[str, Any]) -> list[str]:
    """What makes `fm` not a valid pre-registration front matter; [] when valid."""
    out = [] if fm.get("schema") == PREREG else [f'schema must be "{PREREG}"']
    if fm.get("mode") != "confirmatory":
        out.append('mode must be "confirmatory"')
    out += [f"{k} must be a non-empty string" for k in TEXT_FIELDS
            if not (isinstance(fm.get(k), str) and fm[k].strip())]
    out += [f"{k} must be a non-empty list of paths" for k in LIST_FIELDS
            if not (isinstance(fm.get(k), list) and fm[k]
                    and all(isinstance(p, str) and p for p in fm[k]))]
    alpha = fm.get("alpha")
    if not (isinstance(alpha, float) and 0 < alpha < 1):
        out.append("alpha must be a number in (0, 1)")
    m = fm.get("m")
    if not (isinstance(m, int) and not isinstance(m, bool) and m >= 1):
        out.append("m must be an integer >= 1, the number of tests")
    correction = fm.get("correction")
    if correction not in CORRECTIONS:
        out.append(f"correction must be one of {', '.join(CORRECTIONS)}")
    elif correction == "none" and isinstance(m, int) and m > 1:
        out.append(f'correction "none" with m = {m} tests')
    decisions = fm.get("decisions", [])
    if not (isinstance(decisions, list) and all(isinstance(d, str) and d for d in decisions)
            and len(set(decisions)) == len(decisions)):
        out.append("decisions must be a list of distinct names (H1, H2, ...)")
        decisions = []
    checks = fm.get("checks", {})
    if not (isinstance(checks, dict) and all(
            isinstance(g, list) and all(d in decisions for d in g) for g in checks.values())):
        out.append("checks must map each check to the decisions it gates, named in decisions")
        checks = {}
    amendments = fm.get("amendments", [])
    if not isinstance(amendments, list):
        out.append("amendments must be an array of tables ([[amendments]])")
    else:
        for a in amendments:
            if not (isinstance(a, dict) and isinstance(a.get("data_seen"), bool)
                    and all(str(a.get(k, "")).strip() for k in ("date", "what", "why"))):
                out.append("each [[amendments]] needs date, data_seen (true/false), what, why")
                break
            scope = a.get("scope")
            if scope is not None and not (
                    isinstance(scope, list) and scope
                    and all(isinstance(s, str) and (s in decisions or s in checks)
                            for s in scope)):
                out.append(f"scope of the amendment of {a.get('date')} must list decisions or "
                           "checks the registration names (decisions, [checks])")
                break
    return out


def log_problems(fm: dict[str, Any]) -> list[str]:
    """What makes `fm` not a valid exploration log front matter; [] when valid."""
    out = [] if fm.get("schema") == LOG else [f'schema must be "{LOG}"']
    if fm.get("mode") != "exploratory":
        out.append('mode must be "exploratory"')
    out += [f"{k} must be a list of paths" for k in ("holdout", "data_seen")
            if not (isinstance(fm.get(k), list) and all(isinstance(p, str) and p for p in fm[k]))]
    keys = fm.get("seen_keys", [])
    if not (isinstance(keys, list) and all(
            isinstance(e, dict) and all(isinstance(e.get(k), str) and e[k] for k in ("path", "key"))
            and (isinstance(e.get("values"), list) != (isinstance(e.get("file"), str)))
            for e in keys)):
        out.append("each entry of seen_keys needs path, key, and either values or file")
    return out


def within(a: str, b: str) -> bool:
    """Path `a` is `b`, or inside it."""
    a, b = posixpath.normpath(a), posixpath.normpath(b)
    return a == b or a.startswith(b + "/")


def overlaps(a: str, b: str) -> bool:
    """One path is the other, or contains it."""
    return within(a, b) or within(b, a)


@dataclass
class Seen:
    """Data looked at outside a confirmatory run: input hashes and paths, each with who saw it and
    when (the run's `now`, or a log's first commit time, as ISO 8601). A log's paths also carry
    its first commit, so that order is decided by ancestry: None for a log not committed yet
    (seen before any run), "" for a run's input (ordered by `now` alone)."""

    hashes: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    paths: list[tuple[str, str, str, str | None]] = field(default_factory=list)
    # The rows seen, from logs' seen_keys: (path, key, values, log, when, first commit).
    keys: list[tuple[str, str, set[str], str, str, str | None]] = field(default_factory=list)

    def path_before(self, root: Path, path: str, commit: str,
                    now: str) -> tuple[str, str] | None:
        """(seen path, who) for a seen path overlapping `path` before the run at `commit`."""
        for p, who, when, first in self.paths:
            if overlaps(path, p) and _before(root, when, first, commit, now):
                return p, who
        return None

    def keys_before(self, root: Path, path: str, key: str, commit: str,
                    now: str) -> list[tuple[set[str], str]]:
        """(values, log) of every seen_keys entry for `path` and `key` before the run."""
        return [(v, who) for p, k, v, who, when, first in self.keys
                if k == key and overlaps(path, p) and _before(root, when, first, commit, now)]


def _before(root: Path, when: str, first: str | None, commit: str, now: str) -> bool:
    """Seen at `when` (first committed at `first`) is before the run at `commit` and `now`."""
    return (first is None or bool(first and _git.is_ancestor(root, first, commit))
            or _not_after(when, now))


def _seen_keys(root: Path, raw: Any) -> list[tuple[str, str, set[str]]]:
    """The valid entries of a log's seen_keys: {path, key, values = [...]} or {path, key, file}."""
    out = []
    for e in raw if isinstance(raw, list) else []:
        if not (isinstance(e, dict) and isinstance(e.get("path"), str)
                and isinstance(e.get("key"), str)):
            continue
        if isinstance(e.get("values"), list):
            values = {str(v) for v in e["values"]}
        elif isinstance(e.get("file"), str):
            try:
                values = {v.strip() for v in (root / e["file"]).read_text().splitlines()
                          if v.strip()}
            except OSError:
                continue
        else:
            continue
        out.append((e["path"], e["key"], values))
    return out


def _not_after(when: str, now: str) -> bool:
    """`when` is at or before `now` (ISO 8601 with a time zone); unparsable counts as before."""
    try:
        return datetime.fromisoformat(when) <= datetime.fromisoformat(now)
    except ValueError:
        return True


def seen(root: Path, results: list[tuple[str, _provenance.Provenance]],
         explore_dir: str) -> Seen:
    out = Seen()
    logs = {p.relative_to(root).as_posix() for p in sorted((root / explore_dir).glob("*.md"))}
    for name, prov in results:
        if prov.mode == "confirmatory":
            continue
        for i in prov.inputs:
            out.hashes.setdefault(i["sha256"], []).append((name, prov.now))
            out.paths.append((i["path"], name, prov.now, ""))
        if prov.study:
            logs.add(prov.study)
    for log in sorted(logs):
        try:
            fm, _ = front_matter((root / log).read_text())
        except OSError:
            continue
        if fm and fm.get("mode") == "exploratory" and isinstance(fm.get("data_seen"), list):
            first = _git.first_commit(root, log)
            # An uncommitted log is being written now: its data counts as seen before any run.
            when = _git.commit_time(root, first) if first else "0001-01-01T00:00:00+00:00"
            out.paths += [(p, log, when, first) for p in fm["data_seen"] if isinstance(p, str)]
            out.keys += [(p, k, v, log, when, first)
                         for p, k, v in _seen_keys(root, fm.get("seen_keys"))]
    return out


def confirmatory(root: Path, prov: _provenance.Provenance, data_seen: Seen,
                 working: bool = False) -> list[tuple[str, str]]:
    """(rule, message) for every way `prov` fails to be a confirmatory result.

    `working`: judge the pre-registration as it is in the working tree, committed or not (a dry
    run, before committing it), rather than as committed at the run's commit.
    """
    if not prov.study:
        return [("study/not-preregistered", 'mode "confirmatory" without a "study" file')]
    if working:
        try:
            text: str | None = (root / prov.study).read_text()
        except OSError:
            return [("study/not-preregistered", f"no pre-registration {prov.study}")]
    else:
        text = _git.show(root, prov.commit, prov.study)
    if text is None:
        return [("study/not-preregistered",
                 f"{prov.study} is not committed at {prov.commit[:12]}, the commit of the run")]
    fm, why = front_matter(text)
    if fm is None:
        return [("study/not-preregistered", f"{prov.study}: {why}")]
    problems = prereg_problems(fm)
    if problems:
        return [("study/not-preregistered", f"{prov.study}: {'; '.join(problems)}")]
    out = []
    if not any(overlaps(arg, e) for arg in prov.command for e in fm["experiments"]):
        out.append(("study/prereg-mismatch",
                    f"the command runs none of the experiments of {prov.study}: "
                    f"{', '.join(fm['experiments'])}"))
    for i in prov.inputs:
        if not any(within(i["path"], d) for d in fm["data"]):
            out.append(("study/prereg-mismatch",
                        f"input {i['path']} is not in the data of {prov.study}: "
                        f"{', '.join(fm['data'])}"))
    unrecorded = _unrecorded_changes(root, prov.study, prov.commit, text, fm, working)
    if unrecorded:
        out.append(("study/amended", _amended_message(root, prov.study, unrecorded, fm["data"])))
    out += _post_data(prov, fm)
    for i in prov.inputs:
        earlier = [who for who, when in data_seen.hashes.get(i["sha256"], [])
                   if _not_after(when, prov.now)]
        if earlier:
            out.append(("study/data-reused",
                        f"input {i['path']} has the sha256 of an input of {earlier[0]}, which is "
                        "not confirmatory and ran no later than this run"))
            continue
        hit = data_seen.path_before(root, i["path"], prov.commit, prov.now)
        if hit:
            out.append(("study/data-reused",
                        f"input {i['path']} overlaps {hit[0]}, "
                        f"seen by {hit[1]} no later than this run"))
        elif "derived_from" in i:
            out += _derived(root, prov, i, data_seen)
        else:
            out += _undeclared(root, prov, i, data_seen)
    return out


def _derived(root: Path, prov: _provenance.Provenance, i: dict[str, Any],
             data_seen: Seen) -> list[tuple[str, str]]:
    """A derived input of seen data is unseen when none of its key values was seen."""
    src, key = i["derived_from"]["path"], i["derived_from"]["key"]
    hit = data_seen.path_before(root, src, prov.commit, prov.now)
    if not hit:
        return []
    logged = data_seen.keys_before(root, src, key, prov.commit, prov.now)
    if not logged:
        return [("study/data-reused",
                 f"input {i['path']} is derived from {src}, seen by {hit[1]}, and no exploration "
                 f"log records which {key} values were seen (seen_keys): all of it counts as seen")]
    try:
        held = _keys.keys(prov.resolve(root, i["path"]), key)
    except _keys.KeyError_ as e:
        return [("study/data-reused", f"cannot read the {key} values of input {i['path']}: {e}")]
    out = []
    for values, who in logged:
        both = sorted(held & values)
        if both:
            shown = ", ".join(both[:5]) + (", ..." if len(both) > 5 else "")
            out.append(("study/data-reused",
                        f"input {i['path']} holds {len(both)} {key} values of {src} seen by "
                        f"{who}: {shown}"))
    return out


SCRIPT_SKIP = (".md", ".json", ".jsonl", ".csv", ".tsv", ".toml", ".txt", ".parquet")


def _undeclared(root: Path, prov: _provenance.Provenance, i: dict[str, Any],
                data_seen: Seen) -> list[tuple[str, str]]:
    """A committed script, other than the run's own, that names both the input and seen data."""
    if posixpath.isabs(i["path"]):
        return []
    seen_paths = sorted({p for p, _, when, first in data_seen.paths
                         if _before(root, when, first, prov.commit, prov.now)})
    if not seen_paths:
        return []
    own = {posixpath.normpath(a) for a in prov.command}
    for script in _git.grep(root, prov.commit, i["path"]):
        if script.endswith(SCRIPT_SKIP) or posixpath.normpath(script) in own:
            continue
        text = _git.show(root, prov.commit, script) or ""
        named = next((p for p in seen_paths if p in text), None)
        if named:
            return [("study/derived-undeclared",
                     f"input {i['path']} is named by {script}, which also names {named}, seen "
                     f"before this run: if {i['path']} was made from it, declare it with "
                     f"--derived-from {i['path']} {named} KEY, and the seen rows in seen_keys")]
    return []


def affected(fm: dict[str, Any]) -> set[str] | None:
    """The registered decisions that amendments after data was seen can affect: those in their
    `scope`, and those gated by the checks in their `scope`. None: the whole registration (an
    amendment without a scope, or a registration without decisions)."""
    decisions, checks = fm.get("decisions", []), fm.get("checks", {})
    out: set[str] = set()
    for a in fm.get("amendments", []):
        if not a["data_seen"]:
            continue
        if not decisions or a.get("scope") is None:
            return None
        for s in a["scope"]:
            out |= set(checks.get(s, [])) if s in checks else {s}
    return None if decisions and out >= set(decisions) else out


def decision_modes(fm: dict[str, Any]) -> dict[str, str] | None:
    """The mode of each registered decision, for the provenance of a confirmatory run; None when
    the registration names no decisions."""
    hit = affected(fm)
    if not fm.get("decisions") or hit is None:
        return None
    return {d: "exploratory" if d in hit else "confirmatory" for d in fm["decisions"]}


def _post_data(prov: _provenance.Provenance, fm: dict[str, Any]) -> list[tuple[str, str]]:
    post = [a for a in fm.get("amendments", []) if a["data_seen"]]
    if not post:
        return []
    hit = affected(fm)
    if hit is None:
        return [("study/amended", f"{prov.study} was amended on {a['date']} after data was "
                 f"seen{'' if a.get('scope') is None else ', affecting every decision'}: "
                 "the result is exploratory") for a in post]
    unmarked = sorted(d for d in hit if (prov.decisions or {}).get(d) != "exploratory")
    if not unmarked:
        return []
    return [("study/amended",
             f"{', '.join(unmarked)} of {prov.study} affected by amendments after data was seen "
             f"({', '.join(a['date'] for a in post)}): the provenance must mark them exploratory "
             "in decisions (osaudit run --prereg writes it)")]


def _copied(root: Path, i: dict[str, Any], held: str) -> bool:
    """The input is a copy of the holdout, or of a file in it, under another name."""
    path, reserved = root / i["path"], root / held
    if path.is_dir():
        return reserved.is_dir() and _provenance.sha256(reserved) == i["sha256"]
    if not path.is_file() or not (size := path.stat().st_size):
        return False
    files = [reserved] if reserved.is_file() else reserved.rglob("*")
    return any(f.is_file() and f.stat().st_size == size and _provenance.sha256(f) == i["sha256"]
               for f in files)


def holdout_touched(root: Path, prov: _provenance.Provenance,
                    results: list[tuple[str, _provenance.Provenance]],
                    copies: bool = False) -> list[tuple[str, str]]:
    """(rule, message) for every input of the exploratory `prov` that its log reserves. Data that a
    confirmatory run has read by then is no longer reserved: exploring it is allowed. `copies`
    also compares contents, which reads the holdout's files of the same size."""
    try:
        fm, _ = front_matter((root / (prov.study or "")).read_text())
    except OSError:
        return []
    if fm is None or log_problems(fm):
        return []
    confirmed = [i["path"] for _, p in results
                 if p.mode == "confirmatory" and _not_after(p.now, prov.now) for i in p.inputs]
    out = []
    for i in prov.inputs:
        for held in fm["holdout"]:
            if overlaps(i["path"], held):
                read = i["path"] if within(i["path"], held) else held
            elif copies and _copied(root, i, held):
                read = held
            else:
                continue
            if not any(within(read, c) for c in confirmed):
                out.append(("study/holdout-touched",
                            f"input {i['path']} reads the holdout {held} of {prov.study} before "
                            "its confirmation: explore other data, or the holdout is spent"))
    return out


def _amendments(text: str | None) -> int:
    fm, _ = front_matter(text) if text is not None else (None, "")
    a = (fm or {}).get("amendments", [])
    return len(a) if isinstance(a, list) else 0


def _unrecorded_changes(root: Path, study: str, commit: str, text: str,
                        fm: dict[str, Any], working: bool = False) -> list[str]:
    """The commits that changed `study` after its first commit without adding an amendment, when
    the registration at `commit` (`text`) has fewer amendments than changes need: [] otherwise.
    With `working`, `text` is the working-tree file, and "" names its uncommitted change."""
    versions = [(c, t) for c in _git.history(root, commit, study)
                if (t := _git.show(root, c, study)) is not None]
    if working and versions and versions[-1][1] != text:
        versions.append(("", text))
    if not versions:
        return []
    first_text = versions[0][1]
    if first_text == text or len(fm.get("amendments", [])) > _amendments(first_text):
        return []
    out = [c for (_, prev), (c, cur) in zip(versions, versions[1:], strict=False)
           if cur != prev and _amendments(cur) <= _amendments(prev)]
    return out or [versions[-1][0]]


def _amended_message(root: Path, study: str, commits: list[str], data: list[str]) -> str:
    """Which commits changed the registration unrecorded, and the entry that records each."""
    named = ", ".join(f"{c[:12]} ({_git.commit_time(root, c)[:10]})" if c else
                      "uncommitted changes" for c in commits)
    early = [c for c in commits if not (_git.files_at(root, c, data) if c else
                                        [d for d in data if (root / d).exists()])]
    seen = ("data_seen = false: none of its data was committed yet"
            if len(early) == len(commits) else
            "data_seen = false only if no one had seen any of its data yet")
    return (f"{study} changed without an [[amendments]] entry in {named}: append one entry "
            f"per change (date, what, why; {seen}) and rerun")


def registered_modes(root: Path, study: str | None, working: bool = False) -> dict[str, str] | None:
    """`decision_modes` of the pre-registration `study`, committed at HEAD (or in the working tree
    for a dry run); None when it is absent or invalid (the run is then refused for that)."""
    if not study:
        return None
    try:
        text = (root / study).read_text() if working else _git.show(root, _git.head(root), study)
    except OSError:
        return None
    fm, _ = front_matter(text) if text is not None else (None, "")
    if fm is None or prereg_problems(fm):
        return None
    return decision_modes(fm)


def precheck(root: Path, output: str,
             dry_run: bool = False) -> Callable[[_provenance.Provenance], list[str]]:
    """For `osaudit run`: why a labelled run must not happen, given the provenance it would record.

    Confirmatory: every rule of `confirmatory`, at HEAD, against the other results files, plus a
    clean pre-registration. Exploratory: the log is valid and its holdout is not an input. With
    `dry_run`, the pre-registration is judged as it is in the working tree, committed or not.
    """
    root = root.resolve()
    study, files = study_context(root)

    def others() -> list[tuple[str, _provenance.Provenance]]:
        results = []
        for f in files:
            name = f.relative_to(root).as_posix()
            try:
                other, _ = _provenance.parse(json.loads(f.read_text()))
            except (OSError, ValueError):
                continue
            if other is not None and name != output:
                results.append((name, other))
        return results

    def check(prov: _provenance.Provenance) -> list[str]:
        if prov.mode == "exploratory":
            if not (prov.study and (root / prov.study).is_file()):
                return [f"no exploration log {prov.study}"]
            fm, why = front_matter((root / prov.study).read_text())
            problems = [why] if fm is None else log_problems(fm)
            if problems:
                return [f"{prov.study} is not a valid exploration log: {'; '.join(problems)}"]
            found = holdout_touched(root, prov, others(), copies=True)
        elif prov.mode == "confirmatory":
            if prov.study and prov.study in _git.dirty(root) and not dry_run:
                return [f"{prov.study} has uncommitted changes: commit the pre-registration first"]
            found = confirmatory(root, prov, seen(root, others(), study.explore), dry_run)
        else:
            return []
        return [f"{rule}: {msg}" for rule, msg in found]

    return check


def load(cfg: Config) -> list[tuple[str, int, _provenance.Provenance]]:
    """Every results file with a valid provenance (others are reported by `results`)."""
    manual = {m.file for m in cfg.manual}
    out = []
    for f in cfg.results:
        name = cfg.rel(f)
        if name in manual:
            continue
        text = f.read_text()
        prov, _ = _provenance.parse(json.loads(text))
        if prov is not None:
            i = text.find(f'"{_provenance.KEY}"')
            out.append((name, text.count("\n", 0, i) + 1 if i >= 0 else 1, prov))
    return out


def exploratory(cfg: Config) -> set[str]:
    """The file stems (the names their values are known by) of the exploratory results: labelled
    so, or unlabelled in a study that labels others. Without any label the repository does not
    use modes: none. A manual file, or one without provenance, has no run to label."""
    found = {Path(name).stem: prov.mode for name, _, prov in load(cfg)}
    return {s for s, m in found.items() if m != "confirmatory"} if any(found.values()) else set()


def check(cfg: Config) -> list[Finding]:
    results = load(cfg)
    data_seen = seen(cfg.root, [(n, p) for n, _, p in results], cfg.study.explore)
    findings = [Finding(name, line, rule, msg)
                for name, line, prov in results if prov.mode == "confirmatory"
                for rule, msg in confirmatory(cfg.root, prov, data_seen)]
    findings += [Finding(name, line, rule, msg)
                 for name, line, prov in results if prov.mode == "exploratory"
                 for rule, msg in holdout_touched(cfg.root, prov, [(n, p) for n, _, p in results])]
    return sorted(findings, key=lambda f: (f.file, f.line, f.rule, f.message))
