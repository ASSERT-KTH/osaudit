"""The provenance block of a results file, and `osaudit run`, which writes it.

    "provenance": {
      "schema": "https://github.com/ASSERT-KTH/assert-research-agent/blob/main/schemas/provenance-v1.json",
      "command": ["python", "study/survey.py", "data/answers.csv"],
      "cwd": ".",
      "inputs": [{"path": "data/answers.csv", "sha256": "e3b0..."}],
                                            # an input outside the repository (--external) has
                                            # its absolute path and a "source": URL or description;
                                            # a derived one (--derived-from) a "derived_from":
                                            # {"path": <seen source>, "key": <row key>}
      "no_input": "stimuli are in study/x.py",  # instead of inputs (run --no-input): why none
      "commit": "<40 hex: git HEAD, tree clean, when the command ran>",
      "now": "2026-10-19T10:00:00+00:00",
      "mode": "confirmatory",               # optional: confirmatory|exploratory
      "study": "prereg/2026-10-19-x.md",    # with mode: the pre-registration, or the log
      "osaudit": "0.4.0",
      "verified": [{"commit": "<40 hex>", "osaudit": "0.8.0"}],  # optional: see `verify`
      "decisions": {"H1": "confirmatory", "H2": "exploratory"},  # optional: per registered
                                            # decision, when an amendment after data scoped some
      "environment": {                      # optional: see `ENV_KEY`
        "python": "3.12.3", "packages": {"vllm": "0.6.3"},
        "models": {"meta-llama/Llama-3.1-8B": "<snapshot revision>"}, "host": "gpu1"}
    }

`now` is the time anchor: the command runs with it in `OSAUDIT_NOW`, and an instrument reads it
instead of the clock, so a rerun computes the same ages. A directory input hashes as the sha256
of its manifest, one `relpath<TAB>sha256` line per file, sorted: a directory that changes
(a live log store) never matches its recorded hash.

`environment` is what ran where the local command cannot see (a remote GPU host): the instrument
prints it as a top-level `environment` object next to its results, and `run` moves it into the
provenance, as it is not a result. `python` (version), `packages` (name: version) and `models`
(repository: revision) are compared by `results/env-drift`; other keys are recorded only.

`verified` lists the later commits at which `osaudit run --verify` reran the recorded command,
on the recorded inputs at the recorded time anchor, and got the same results: the results hold
for the instruments as they are at the last of them, which is what `results/stale` measures from.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import __version__, _git

KEY = "provenance"
ENV_KEY = "environment"
COMPARED_ENV = ("python", "packages", "models")
ENV_NOW = "OSAUDIT_NOW"
HEX64 = re.compile(r"[0-9a-f]{64}")
HEX40 = re.compile(r"[0-9a-f]{40}")
MODES = ("confirmatory", "exploratory")
SCHEMA = "https://github.com/ASSERT-KTH/assert-research-agent/blob/main/schemas/provenance-v1.json"


class RunError(Exception):
    pass


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256(path: Path) -> str:
    """The sha256 of a file, or of the manifest of a directory."""
    if not path.is_dir():
        return _file_sha256(path)
    lines = sorted(f"{p.relative_to(path).as_posix()}\t{_file_sha256(p)}\n"
                   for p in path.rglob("*") if p.is_file())
    return hashlib.sha256("".join(lines).encode()).hexdigest()


def _shown(path: Path, root: Path) -> str:
    """`path` relative to the repository when inside it, absolute otherwise."""
    path = path.resolve()
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else str(path)


@dataclass(frozen=True)
class Provenance:
    command: list[str]
    cwd: str
    inputs: list[dict[str, str]]
    commit: str
    now: str
    mode: str | None = None
    study: str | None = None
    verified: tuple[str, ...] = ()
    environment: dict[str, Any] | None = None
    decisions: dict[str, str] | None = None

    @property
    def base(self) -> str:
        """The latest commit whose instruments produce these results: the run's, or the last
        verified rerun's."""
        return self.verified[-1] if self.verified else self.commit

    def resolve(self, root: Path, path: str) -> Path:
        p = Path(path)
        return p if p.is_absolute() else root / p


def parse(doc: Any) -> tuple[Provenance | None, str]:
    """The provenance of a results document, or None and what is wrong with it."""
    if not isinstance(doc, dict) or KEY not in doc:
        return None, f"no {KEY!r} block"
    p = doc[KEY]
    if not isinstance(p, dict):
        return None, f"{KEY!r} is not an object"
    cmd = p.get("command")
    if not (isinstance(cmd, list) and cmd and all(isinstance(c, str) for c in cmd)):
        return None, "command must be a non-empty list of strings"
    inputs, no_input = p.get("inputs"), p.get("no_input")
    if no_input is not None and not (isinstance(no_input, str) and no_input.strip()):
        return None, "no_input must say why the run reads no input"
    if not isinstance(inputs, list) or not (inputs or no_input):
        return None, "inputs must list every input, with its sha256 (or no_input say why none)"
    if inputs and no_input:
        return None, "inputs and no_input together"
    for i in inputs:
        if not (isinstance(i, dict) and isinstance(i.get("path"), str)
                and isinstance(i.get("sha256"), str) and HEX64.fullmatch(i["sha256"])):
            return None, f"input {i!r} must have a path and a 64-hex sha256"
        d = i.get("derived_from")
        if d is not None and not (isinstance(d, dict) and isinstance(d.get("path"), str)
                                  and d["path"] and isinstance(d.get("key"), str) and d["key"]):
            return None, f"input {i['path']}: derived_from must have a path and a key"
        if "source" in i and not (isinstance(i["source"], str) and i["source"].strip()):
            return None, f"input {i['path']}: source must be a non-empty string"
    if not (isinstance(p.get("commit"), str) and HEX40.fullmatch(p["commit"])):
        return None, "commit must be the 40-hex git commit of the instruments"
    try:
        now = datetime.fromisoformat(p.get("now", ""))
    except (TypeError, ValueError):
        return None, "now must be an ISO 8601 time"
    if now.tzinfo is None:
        return None, "now must carry a time zone"
    mode, study = p.get("mode"), p.get("study")
    if mode is not None and mode not in MODES:
        return None, f"mode must be one of {', '.join(MODES)}"
    if study is not None and not (isinstance(study, str) and study):
        return None, "study must be the path of the pre-registration or exploration log"
    if mode is None and study is not None:
        return None, "study without a mode"
    verified = p.get("verified", [])
    if not (isinstance(verified, list) and all(
            isinstance(v, dict) and isinstance(v.get("commit"), str)
            and HEX40.fullmatch(v["commit"]) for v in verified)):
        return None, "verified must list {commit: <40 hex>} entries"
    env = p.get(ENV_KEY)
    if env is not None and not isinstance(env, dict):
        return None, f"{ENV_KEY} must be an object"
    decisions = p.get("decisions")
    if decisions is not None and not (isinstance(decisions, dict) and all(
            v in MODES for v in decisions.values())):
        return None, f"decisions must map each decision to {' or '.join(MODES)}"
    return Provenance(cmd, str(p.get("cwd", ".")), inputs, p["commit"], p["now"],
                      mode, study, tuple(v["commit"] for v in verified), env, decisions), ""


def first_difference(a: Any, b: Any, path: str = "") -> str | None:
    """The first path at which two JSON documents differ, or None when equal."""
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                return f"{path}.{k}" if path else k
            d = first_difference(a[k], b[k], f"{path}.{k}" if path else k)
            if d is not None:
                return d
        return None
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return f"{path} (length {len(a)} against {len(b)})"
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            d = first_difference(x, y, f"{path}[{i}]")
            if d is not None:
                return d
        return None
    return None if a == b and type(a) is type(b) else (path or "(the whole document)")


def take_environment(out: dict[str, Any]) -> dict[str, Any] | None:
    """Remove the `environment` object an instrument printed with its results, and return it."""
    if ENV_KEY not in out:
        return None
    env = out.pop(ENV_KEY)
    if not isinstance(env, dict):
        raise RunError(f"{ENV_KEY} must be a JSON object")
    for k in ("packages", "models"):
        v = env.get(k, {})
        if not (isinstance(v, dict) and all(isinstance(x, str) for x in v.values())):
            raise RunError(f"{ENV_KEY}.{k} must map names to version strings")
    if not isinstance(env.get("python", ""), str):
        raise RunError(f"{ENV_KEY}.python must be a version string")
    return env


def environment_diff(a: dict[str, Any], b: dict[str, Any]) -> list[str]:
    """Where two environments disagree on what they both record: `python`, a package's version,
    a model repository's revision. Keys one of them lacks are not a difference."""
    out = []
    if isinstance(a.get("python"), str) and isinstance(b.get("python"), str) and (
            a["python"] != b["python"]):
        out.append(f"python {a['python']} -> {b['python']}")
    for k in ("packages", "models"):
        x, y = a.get(k), b.get(k)
        if isinstance(x, dict) and isinstance(y, dict):
            out += [f"{k}.{n} {x[n]} -> {y[n]}" for n in sorted(set(x) & set(y)) if x[n] != y[n]]
    return out


def execute(cmd: list[str], cwd: Path, now: str, timeout: float | None = None) -> Any:
    """Run `cmd` with the time anchor and return its stdout parsed as a JSON object."""
    env = {**os.environ, ENV_NOW: now}
    try:
        r = subprocess.run(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, text=True,
                           timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RunError(f"{cmd[0]}: {e}") from e
    if r.returncode != 0:
        raise RunError(f"{' '.join(cmd)} exited {r.returncode}")
    try:
        out = json.loads(r.stdout)
    except json.JSONDecodeError as e:
        raise RunError(f"{' '.join(cmd)} printed no JSON object on stdout: {e}") from e
    if not isinstance(out, dict):
        raise RunError(f"{' '.join(cmd)} printed JSON that is not an object")
    return out


def run(root: Path, cmd: list[str], inputs: list[Path], output: Path,
        instruments: list[str] | None = None, mode: str | None = None, study: str | None = None,
        precheck: Callable[[Provenance], list[str]] | None = None,
        external: list[tuple[Path, str]] | None = None, no_input: str | None = None,
        dry_run: bool = False, decisions: dict[str, str] | None = None,
        derived: list[tuple[Path, str, str]] | None = None) -> list[str]:
    """Run an instrument and write its results with their provenance to `output`.

    The recorded commit holds only if the instruments are committed: those must be clean
    (every tracked file but `output` when no instruments are declared), while results files
    regenerated in the same session may be. `mode` and `study` label the run; `precheck`,
    given the provenance to be recorded, lists why the run must not happen (a confirmatory
    run that `osaudit study` would reject is refused before it sees the data).

    With `dry_run`, nothing runs: the refusals of `precheck` are returned (the tree may be
    dirty, an input may not exist yet: it is then checked by its path alone).
    """
    root = root.resolve()
    external = external or []
    if no_input is not None:
        if inputs or external:
            raise RunError("--no-input with inputs: declare the inputs, or why there are none")
        if not no_input.strip():
            raise RunError("--no-input needs a REASON: why the run reads no data")
    elif not inputs and not external:
        raise RunError("declare every input with --input, or --no-input REASON when the "
                       "stimuli live in the code")
    for i in [*inputs, *(p for p, _ in external)]:
        if not i.exists() and not dry_run:
            raise RunError(f"input {i} does not exist")
    for i in inputs:
        if not i.resolve().is_relative_to(root):
            raise RunError(f"input {i} is outside the repository, where nobody else can resolve "
                           f"it: declare it with --external {i} SOURCE (a URL or a description "
                           "of where to get it)")
    for i, source in external:
        if i.resolve().is_relative_to(root):
            raise RunError(f"external input {i} is inside the repository: declare it with --input")
        if not source.strip():
            raise RunError(f"external input {i} needs a SOURCE: a URL or a description")
    out_rel = _shown(output, root)
    dirty = [p for p in _git.dirty(root)
             if p != out_rel and (instruments is None or p in instruments)]
    if dirty and not dry_run:
        raise RunError(f"commit first, the tree is not clean: {', '.join(dirty[:5])}")
    now = os.environ.get(ENV_NOW) or datetime.now(UTC).isoformat(timespec="seconds")
    commit = _git.head(root)
    sources = {_shown(i, root): {"path": _shown(Path(src), root), "key": key}
               for i, src, key in derived or []}
    unknown = sorted(set(sources) - {_shown(i, root) for i in inputs})
    if unknown:
        raise RunError(f"--derived-from {unknown[0]}: not an --input of this run")

    def digest(i: Path) -> str:
        return sha256(i) if i.exists() else "0" * 64  # dry run: data not there yet

    hashed: list[dict[str, Any]] = [{"path": _shown(i, root), "sha256": digest(i)}
                                    for i in inputs]
    for h in hashed:
        if h["path"] in sources:
            h["derived_from"] = sources[h["path"]]
    hashed += [{"path": _shown(i, root), "sha256": digest(i), "source": source}
               for i, source in external]
    cwd = _shown(Path.cwd(), root)
    if precheck is not None:
        problems = precheck(Provenance(cmd, cwd, hashed, commit, now, mode, study,
                                       decisions=decisions))
        if dry_run:
            return problems
        if problems:
            raise RunError("refused: " + "; ".join(problems))
    out = execute(cmd, Path.cwd(), now)
    env = take_environment(out)
    labels: dict[str, Any] = {"mode": mode, "study": study} if mode else {}
    if decisions:
        labels["decisions"] = decisions
    why = {"no_input": no_input} if no_input is not None else {}
    out[KEY] = {"schema": SCHEMA, "command": cmd, "cwd": cwd, "inputs": hashed, **why,
                "commit": commit, "now": now, **labels, "osaudit": __version__,
                **({ENV_KEY: env} if env is not None else {})}
    output.write_text(json.dumps(out, indent=1) + "\n")
    return []


def verify(root: Path, output: Path, instruments: list[str] | None = None,
           cmd: list[str] | None = None) -> None:
    """Rerun the command recorded in `output`, at HEAD, and record that it reproduced the results.

    The recorded inputs must still have their sha256, the instruments be committed, and the
    rerun (at the recorded time anchor, in the recorded cwd) print the same results; then HEAD
    is appended to `verified`, and `results/stale` measures from it. Otherwise nothing changes.
    """
    root = root.resolve()
    try:
        doc = json.loads(output.read_text())
    except (OSError, ValueError) as e:
        raise RunError(f"{output}: {e}") from e
    prov, why = parse(doc)
    if prov is None:
        raise RunError(f"{output}: {why}: nothing to verify")
    if cmd and cmd != prov.command:
        raise RunError(f"--verify reruns the recorded command {' '.join(prov.command)}; "
                       "omit the command or give that one")
    for i in prov.inputs:
        p = prov.resolve(root, i["path"])
        if not p.exists():
            raise RunError(f"input {i['path']} is missing")
        if sha256(p) != i["sha256"]:
            raise RunError(f"input {i['path']} no longer has its recorded sha256")
    out_rel = _shown(output, root)
    dirty = [p for p in _git.dirty(root)
             if p != out_rel and (instruments is None or p in instruments)]
    if dirty:
        raise RunError(f"commit first, the tree is not clean: {', '.join(dirty[:5])}")
    commit = _git.head(root)
    changed = [p for p in _git.changed_since(root, prov.base, instruments or ["."])
               if p != out_rel]
    if not changed:
        return  # already the results of these instruments
    again = execute(prov.command, prov.resolve(root, prov.cwd), prov.now)
    again.pop(KEY, None)
    recorded = {k: v for k, v in doc.items() if k != KEY}
    env = None if ENV_KEY in recorded else take_environment(again)  # older: kept as a result
    d = first_difference(recorded, again)
    if d is not None:
        raise RunError(f"not reproduced: the rerun differs at {d}; {output} is unchanged "
                       "(osaudit run, without --verify, replaces it)")
    doc[KEY].setdefault("verified", []).append(
        {"commit": commit, "osaudit": __version__, **({ENV_KEY: env} if env is not None else {})})
    output.write_text(json.dumps(doc, indent=1) + "\n")
