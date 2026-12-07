"""`osaudit run` and `osaudit results` on git repositories built in a temporary directory.

The instruments mirror the defects a results audit must catch: results without provenance, an
age computed against the clock at analysis time, inputs that change after the run.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from osaudit._cli import main
from osaudit._provenance import sha256

INSTRUMENT = """\
import json, os, sys
from datetime import datetime
lines = open(sys.argv[1]).read().splitlines()
now = datetime.fromisoformat(os.environ["OSAUDIT_NOW"])
start = datetime.fromisoformat("2026-01-01T00:00:00+00:00")
print(json.dumps({"lines": len(lines), "age_days": (now - start).days}))
"""

CLOCK_INSTRUMENT = """\
import json, time
now = time.time_ns()  # osaudit: allow results/wall-clock -- exempt, to test the rerun
print(json.dumps({"age_ns": now}))
"""

AUDIT = """\
schema = "https://github.com/ASSERT-KTH/assert-research-agent/blob/main/schemas/audit-v1.json"

[paper]
tex = ["paper.tex"]

[results]
files = ["results/*.json"]
instruments = ["*.py"]
"""


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t",
                    *args], check=True, capture_output=True)


def commit(root: Path) -> None:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "x")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "inst.py").write_text(INSTRUMENT)
    (tmp_path / "data.txt").write_text("a\nb\nc\n")
    (tmp_path / "paper.tex").write_text("No numbers.\n")
    (tmp_path / "osaudit.toml").write_text(AUDIT)
    (tmp_path / "results").mkdir()
    git(tmp_path, "init", "-q")
    commit(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OSAUDIT_NOW", "2026-03-02T00:00:00+00:00")
    assert run(tmp_path, "inst.py", "data.txt", "results/r.json") == 0
    commit(tmp_path)
    return tmp_path


def run(root: Path, script: str, data: str, out: str) -> int:
    return main(["run", "--root", str(root), "--input", data, "-o", out, "--",
                 sys.executable, script, data])


def audit(root: Path, *flags: str) -> list[tuple[str, int, str]]:
    """(file, line, rule) of every finding, from the --json output."""
    import contextlib
    import io

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = main(["results", "--root", str(root), "--json", *flags])
    found = [(f["file"], f["line"], f["rule"]) for f in json.loads(buf.getvalue())]
    assert code == (1 if found else 0)
    return found


def test_run_writes_provenance(repo: Path) -> None:
    doc = json.loads((repo / "results/r.json").read_text())
    p = doc["provenance"]
    assert doc["lines"] == 3 and doc["age_days"] == 60
    assert p["inputs"] == [{"path": "data.txt", "sha256": sha256(repo / "data.txt")}]
    assert p["now"] == "2026-03-02T00:00:00+00:00" and p["cwd"] == "."
    assert p["command"][1:] == ["inst.py", "data.txt"] and len(p["commit"]) == 40


def test_clean_is_silent(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:  # negative
    assert main(["results", "--root", str(repo), "--inputs", "--rerun"]) == 0
    assert capsys.readouterr().out == ""


def test_run_refuses_dirty_tree(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "inst.py").write_text(INSTRUMENT + "# changed\n")
    assert run(repo, "inst.py", "data.txt", "results/r.json") == 2
    assert "not clean: inst.py" in capsys.readouterr().err


def test_run_refuses_failing_command(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(repo, "missing.py", "data.txt", "results/m.json") == 2
    assert "exited" in capsys.readouterr().err
    assert not (repo / "results/m.json").exists()


def test_no_provenance(repo: Path) -> None:  # results that record no command
    (repo / "results/bare.json").write_text('{"responses": 1500}\n')
    assert audit(repo) == [("results/bare.json", 1, "results/no-provenance")]


def test_malformed_provenance(repo: Path) -> None:
    doc = json.loads((repo / "results/r.json").read_text())
    doc["provenance"]["now"] = "2026-03-02T00:00:00"  # boundary: no time zone
    (repo / "results/r.json").write_text(json.dumps(doc))
    assert audit(repo) == [("results/r.json", 1, "results/no-provenance")]


def test_stale_after_commit(repo: Path) -> None:  # known-positive
    (repo / "inst.py").write_text(INSTRUMENT + "# changed\n")
    commit(repo)
    [(file, _, rule)] = audit(repo)
    assert (file, rule) == ("results/r.json", "results/stale")


def test_stale_uncommitted(repo: Path) -> None:  # boundary: the change is not committed yet
    (repo / "inst.py").write_text(INSTRUMENT + "# changed\n")
    assert [r for _, _, r in audit(repo)] == ["results/stale"]


def test_other_files_do_not_make_stale(repo: Path) -> None:
    (repo / "README").write_text("notes\n")
    commit(repo)
    assert audit(repo) == []


DEPENDS = '\n[[results.depends]]\nfile = "results/r.json"\ninstruments = ["inst.py"]\n'


def test_depends_scopes_staleness(repo: Path) -> None:
    (repo / "other.py").write_text("print('{}')\n")
    commit(repo)
    assert audit(repo) == []  # the recorded command names inst.py, not unrelated other.py
    (repo / "osaudit.toml").write_text(AUDIT + DEPENDS)
    assert audit(repo) == []                                    # known-negative: not its own
    (repo / "inst.py").write_text(INSTRUMENT + "# changed\n")
    assert [r for _, _, r in audit(repo)] == ["results/stale"]  # known-positive: its own


def test_depends_scopes_run(repo: Path) -> None:
    (repo / "osaudit.toml").write_text(AUDIT + DEPENDS)
    (repo / "other.py").write_text("print('{}')\n")
    commit(repo)
    (repo / "other.py").write_text("print('{\"x\": 1}')\n")  # dirty, but not an instrument of r
    assert run(repo, "inst.py", "data.txt", "results/r.json") == 0


def test_depends_unused(repo: Path) -> None:  # boundary: an entry for a file that is gone
    (repo / "osaudit.toml").write_text(AUDIT + DEPENDS.replace("r.json", "gone.json"))
    assert audit(repo) == [("osaudit.toml", 10, "results/unused")]


def test_input_changed_and_missing(repo: Path) -> None:
    (repo / "data.txt").write_text("a\nb\nc\nd\n")
    assert [r for _, _, r in audit(repo)] == []  # static by default
    assert [r for _, _, r in audit(repo, "--inputs")] == ["results/input-changed"]
    (repo / "data.txt").unlink()
    assert [r for _, _, r in audit(repo, "--inputs")] == ["results/input-missing"]


def test_rerun_detects_clock(repo: Path) -> None:  # an age against the time of analysis
    (repo / "clock.py").write_text(CLOCK_INSTRUMENT)
    commit(repo)
    assert audit(repo) == []  # an unrelated new instrument does not stale this result
    assert run(repo, "inst.py", "data.txt", "results/r.json") == 0
    assert run(repo, "clock.py", "data.txt", "results/c.json") == 0
    commit(repo)
    assert audit(repo) == []
    assert audit(repo, "--rerun") == [("results/c.json", 3, "results/not-reproduced")]


def test_rerun_detects_changed_output(repo: Path) -> None:
    doc = json.loads((repo / "results/r.json").read_text())
    doc["lines"] = 4  # a number edited by hand
    (repo / "results/r.json").write_text(json.dumps(doc, indent=1))
    found = audit(repo, "--rerun")
    assert [r for _, _, r in found] == ["results/not-reproduced"]


@pytest.mark.parametrize("line,rules", [
    ("now = datetime.now(UTC)", ["results/wall-clock"]),               # known-positive
    ("t = time.time()", ["results/wall-clock"]),
    ("d = date.today()", ["results/wall-clock"]),
    ("now = datetime.fromtimestamp(Path(p).stat().st_mtime)", ["results/wall-clock"]),  # file time
    ("m = os.path.getmtime(p)", ["results/wall-clock"]),
    ("now = datetime.fromisoformat(os.environ['OSAUDIT_NOW'])", []),   # known-negative
    ("# datetime.now() would be wrong here", []),
    ("t = time.localtime(stamp)", []),                                  # boundary: not the clock
    ("now = datetime.now(UTC)  # osaudit: allow results/wall-clock -- replay time, recorded",
     []),
    ("now = datetime.now(UTC)  # osaudit: allow results/wall-clock", ["results/wall-clock"]),
    ("x = 1  # osaudit: allow results/wall-clock -- stale", ["results/unused"]),
])
def test_wall_clock(repo: Path, line: str, rules: list[str]) -> None:
    (repo / "probe.py").write_text(f"import time\n{line}\n")
    found = [(f, n, r) for f, n, r in audit(repo) if f == "probe.py"]
    assert found == [("probe.py", 2, r) for r in rules]


def test_manual_results(repo: Path) -> None:
    (repo / "results/review.json").write_text('{"verdicts_checked": 20, "owner_agrees": 20}\n')
    toml = repo / "osaudit.toml"
    toml.write_text(AUDIT + '\n[[results.manual]]\nfile = "results/review.json"\nby = "M"\n'
                    'date = "2026-10-17"\nreason = "the author checked 20 labels"\n')
    assert audit(repo) == []
    toml.write_text(toml.read_text().replace("results/review.json", "results/gone.json"))
    assert sorted(r for _, _, r in audit(repo)) == ["results/no-provenance", "results/unused"]


def test_manual_needs_reason(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "osaudit.toml").write_text(AUDIT + '\n[[results.manual]]\nfile = "results/r.json"\n')
    assert main(["results", "--root", str(repo)]) == 2
    assert "by, date, reason mandatory" in capsys.readouterr().err


def test_directory_hash(tmp_path: Path) -> None:
    d = tmp_path / "store"
    (d / "a").mkdir(parents=True)
    (d / "a" / "s1.jsonl").write_text("x\n")
    before = sha256(d)
    assert sha256(d) == before                      # deterministic
    (d / "a" / "s2.jsonl").write_text("y\n")        # a live store gains a session
    assert sha256(d) != before


def test_not_a_repository(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "paper.tex").write_text("x\n")
    (tmp_path / "osaudit.toml").write_text(AUDIT)
    (tmp_path / "results").mkdir()
    (tmp_path / "inst.py").write_text("")
    (tmp_path / "results/r.json").write_text(json.dumps({"provenance": {
        "command": ["x"], "inputs": [{"path": "d", "sha256": "0" * 64}],
        "commit": "0" * 40, "now": "2026-01-01T00:00:00+00:00"}}))
    assert main(["results", "--root", str(tmp_path)]) == 2
    assert "git" in capsys.readouterr().err


def test_command_infers_instrument_dependencies(repo: Path) -> None:
    (repo / "other.py").write_text("print('{}')\n")
    commit(repo)
    assert audit(repo) == []  # recorded command names inst.py, not unrelated other.py
    (repo / "inst.py").write_text(INSTRUMENT + "# changed\n")
    assert [r for _, _, r in audit(repo)] == ["results/stale"]


def test_unmatched_command_falls_back_to_all(repo: Path) -> None:
    doc = json.loads((repo / "results/r.json").read_text())
    doc["provenance"]["command"] = ["python", "-m", "legacy"]
    (repo / "results/r.json").write_text(json.dumps(doc))
    (repo / "other.py").write_text("print('{}')\n")
    commit(repo)
    assert [r for _, _, r in audit(repo)] == ["results/stale"]


# Inputs others can resolve (issue #12)
def test_outside_input_refused(repo: Path, tmp_path_factory: pytest.TempPathFactory,
                               capsys: pytest.CaptureFixture[str]) -> None:  # known-positive
    outside = tmp_path_factory.mktemp("scratch") / "data.txt"
    outside.write_text("x\n")
    assert main(["run", "--input", str(outside), "-o", "results/o.json", "--",
                 sys.executable, "inst.py", str(outside)]) == 2
    err = capsys.readouterr().err
    assert "outside the repository" in err and f"--external {outside} SOURCE" in err
    assert not (repo / "results/o.json").exists()


def test_external_input_recorded_with_source(
        repo: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    outside = tmp_path_factory.mktemp("scratch") / "data.txt"
    outside.write_text("x\n")
    url = "https://zenodo.org/records/1/data.txt"
    assert main(["run", "--external", str(outside), url, "-o", "results/o.json", "--",
                 sys.executable, "inst.py", str(outside)]) == 0
    inputs = json.loads((repo / "results/o.json").read_text())["provenance"]["inputs"]
    assert inputs == [{"path": str(outside.resolve()), "sha256": sha256(outside), "source": url}]
    assert audit(repo, "--inputs") == []  # parses, and the input is still there


def test_external_inside_repository_refused(
        repo: Path, capsys: pytest.CaptureFixture[str]) -> None:  # boundary
    assert main(["run", "--external", "data.txt", "here", "-o", "results/o.json", "--",
                 sys.executable, "inst.py", "data.txt"]) == 2
    assert "inside the repository: declare it with --input" in capsys.readouterr().err


def test_empty_source_refused(repo: Path, tmp_path_factory: pytest.TempPathFactory,
                              capsys: pytest.CaptureFixture[str]) -> None:
    outside = tmp_path_factory.mktemp("scratch") / "data.txt"
    outside.write_text("x\n")
    assert main(["run", "--external", str(outside), " ", "-o", "results/o.json", "--",
                 sys.executable, "inst.py", str(outside)]) == 2
    assert "needs a SOURCE" in capsys.readouterr().err


# A run without data (issue #6)
def test_no_input_needs_a_reason(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    gen = [sys.executable, "-c", "print('{\"n\": 3}')"]
    assert main(["run", "-o", "results/g.json", "--", *gen]) == 2
    assert "--no-input REASON" in capsys.readouterr().err  # known-positive: still refused
    assert main(["run", "--no-input", "stimuli in the code", "--input", "data.txt",
                 "-o", "results/g.json", "--", *gen]) == 2  # boundary: both
    assert main(["run", "--no-input", "stimuli are in the command", "-o", "results/g.json",
                 "--", *gen]) == 0
    p = json.loads((repo / "results/g.json").read_text())["provenance"]
    assert p["inputs"] == [] and p["no_input"] == "stimuli are in the command"
    assert audit(repo, "--inputs", "--rerun") == []  # known-negative


def test_empty_inputs_without_reason_is_malformed(repo: Path) -> None:
    doc = json.loads((repo / "results/r.json").read_text())
    doc["provenance"]["inputs"] = []
    (repo / "results/r.json").write_text(json.dumps(doc))
    assert ("results/r.json", 1, "results/no-provenance") in audit(repo)


# A verified rerun clears staleness (issue #7)
def verify(*flags: str) -> int:
    return main(["run", "--verify", "-o", "results/r.json", *flags])


def test_verified_rerun_clears_stale(repo: Path) -> None:
    (repo / "inst.py").write_text(INSTRUMENT + "# a --tag option that cannot change r.json\n")
    commit(repo)
    assert [r for _, _, r in audit(repo)] == ["results/stale"]  # known-positive
    before = json.loads((repo / "results/r.json").read_text())["provenance"]
    assert verify() == 0
    after = json.loads((repo / "results/r.json").read_text())["provenance"]
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True,
                          text=True, check=True).stdout.strip()
    assert after["verified"] == [{"commit": head, "osaudit": after["osaudit"]}]
    assert (after["commit"], after["now"]) == (before["commit"], before["now"])  # history kept
    commit(repo)
    assert audit(repo) == []  # known-negative
    assert verify() == 0  # boundary: nothing new to verify, nothing appended
    assert len(json.loads((repo / "results/r.json").read_text())["provenance"]["verified"]) == 1
    (repo / "inst.py").write_text(INSTRUMENT + "# again\n")
    commit(repo)
    assert any("(verified rerun)" in m for m in
               [f["message"] for f in json.loads(results_json(repo))])


def results_json(root: Path) -> str:
    import contextlib
    import io

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        main(["results", "--root", str(root), "--json"])
    return buf.getvalue()


def test_verify_refuses_different_results(repo: Path,
                                          capsys: pytest.CaptureFixture[str]) -> None:
    text = (repo / "results/r.json").read_text()
    (repo / "inst.py").write_text(INSTRUMENT.replace("len(lines)", "len(lines) + 1"))
    commit(repo)
    assert verify() == 2
    assert "not reproduced: the rerun differs at lines" in capsys.readouterr().err
    assert (repo / "results/r.json").read_text() == text  # unchanged


def test_verify_refuses_changed_input_and_dirty_tree(
        repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "inst.py").write_text(INSTRUMENT + "# edit\n")
    assert verify() == 2
    assert "commit first" in capsys.readouterr().err
    commit(repo)
    (repo / "data.txt").write_text("changed\n")
    assert verify() == 2
    assert "no longer has its recorded sha256" in capsys.readouterr().err


# The remote environment in the provenance (issue #5)
ENV_INSTRUMENT = """\
import json, os, sys
env = {"python": "3.12.3", "packages": {"vllm": os.environ["VLLM"]},
       "models": {os.environ["MODEL"]: os.environ["REV"]}, "host": "gpu1"}
print(json.dumps({"score": 0.5, "environment": env}))
"""


def env_run(monkeypatch: pytest.MonkeyPatch, out: str, vllm: str = "0.6.3",
            model: str = "org/llama", rev: str = "abc") -> int:
    monkeypatch.setenv("VLLM", vllm)
    monkeypatch.setenv("MODEL", model)
    monkeypatch.setenv("REV", rev)
    return main(["run", "--no-input", "stimuli in env.py", "-o", out, "--",
                 sys.executable, "env.py"])


def test_environment_moves_into_provenance(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (repo / "env.py").write_text(ENV_INSTRUMENT)
    commit(repo)
    monkeypatch.setenv("OSAUDIT_NOW", "2026-03-03T00:00:00+00:00")
    assert env_run(monkeypatch, "results/e1.json") == 0
    doc = json.loads((repo / "results/e1.json").read_text())
    assert "environment" not in doc and doc["score"] == 0.5
    assert doc["provenance"]["environment"]["packages"] == {"vllm": "0.6.3"}
    # another model is not a drift (known-negative); a moved revision or package is
    monkeypatch.setenv("OSAUDIT_NOW", "2026-03-04T00:00:00+00:00")
    assert env_run(monkeypatch, "results/e2.json", model="org/qwen", rev="zzz") == 0
    assert audit(repo, "--rerun") == []
    monkeypatch.setenv("OSAUDIT_NOW", "2026-03-05T00:00:00+00:00")
    assert env_run(monkeypatch, "results/e3.json", vllm="0.7.0", rev="def") == 0
    found = json.loads(results_json(repo))
    [drift] = [f for f in found if f["rule"] == "results/env-drift"]
    assert drift["file"] == "results/e3.json"
    assert drift["message"].endswith(
        "results/e1.json, a run of the same study and instruments: "
        "packages.vllm 0.6.3 -> 0.7.0; models.org/llama abc -> def")


def test_environment_must_be_an_object(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "bad.py").write_text('print(\'{"x": 1, "environment": "gpu1"}\')\n')
    commit(repo)
    assert main(["run", "--no-input", "none", "-o", "results/b.json", "--",
                 sys.executable, "bad.py"]) == 2
    assert "environment must be a JSON object" in capsys.readouterr().err
