"""`osaudit run --prereg/--explore` and `osaudit study` on git repositories in temporary dirs.

The study mirrors the ways a confirmatory claim goes wrong: no pre-registration, a run of
another experiment or on other data, a bar moved without an amendment or after the data was
seen, and data already looked at during exploration.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from osaudit._cli import main

EXPERIMENT = """\
import json, pathlib, sys
p = pathlib.Path(sys.argv[1])
files = sorted(p.rglob("*.csv")) if p.is_dir() else [p]
rows = [r for f in files for r in f.read_text().splitlines()]
print(json.dumps({"rows": len(rows), "share": 0.625}))
"""

PREREG = """\
+++
schema = "https://github.com/ASSERT-KTH/assert-research-agent/blob/main/schemas/prereg-v1.json"
mode = "confirmatory"
hypothesis = "the share is above one half"
null = "the share is at most one half"
experiments = ["experiments/count.py"]
data = ["data/test"]
statistic = "one-sided binomial test"
alpha = 0.05
m = 1
correction = "none"
go = "p < 0.05"
stop = "p >= 0.05"
disaster = "rows = 0"
{amendments}+++

# count
"""

LOG = """\
+++
schema = "https://github.com/ASSERT-KTH/assert-research-agent/blob/main/schemas/exploration-log-v1.json"
mode = "exploratory"
holdout = ["data/test"]
data_seen = ["data/train.csv"]
+++

# look
"""

AUDIT = """\
schema = "https://github.com/ASSERT-KTH/assert-research-agent/blob/main/schemas/audit-v1.json"

[paper]
tex = ["paper.tex"]

[results]
files = ["results/*.json"]
instruments = ["experiments/*.py"]
"""


COMMIT_DATE = "2026-03-01T00:00:00+00:00"  # before the runs' anchored now (OSAUDIT_NOW, 2026-03-02)


def git(root: Path, *args: str, date: str = COMMIT_DATE) -> None:
    env = {**os.environ, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t",
                    *args], check=True, capture_output=True, env=env)


def commit(root: Path, date: str = COMMIT_DATE) -> None:
    git(root, "add", "-A", date=date)
    git(root, "commit", "-q", "-m", "x", date=date)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for d in ("experiments", "data/test", "prereg", "explore", "results"):
        (tmp_path / d).mkdir(parents=True)
    (tmp_path / "experiments/count.py").write_text(EXPERIMENT)
    (tmp_path / "experiments/other.py").write_text(EXPERIMENT)
    (tmp_path / "data/train.csv").write_text("a\nb\n")
    (tmp_path / "data/test/part.csv").write_text("c\nd\ne\n")
    (tmp_path / "prereg/count.md").write_text(PREREG.format(amendments=""))
    (tmp_path / "explore/look.md").write_text(LOG)
    (tmp_path / "paper.tex").write_text("No numbers.\n")
    (tmp_path / "osaudit.toml").write_text(AUDIT)
    git(tmp_path, "init", "-q")
    commit(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OSAUDIT_NOW", "2026-03-02T00:00:00+00:00")
    return tmp_path


def run(*flags: str, data: str = "data/test", script: str = "experiments/count.py",
        out: str = "results/count.json") -> int:
    return main(["run", "--input", data, "-o", out, *flags, "--", sys.executable, script, data])


def audit(root: Path, check: str = "study") -> list[tuple[str, str]]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = main([check, "--root", str(root), "--json"])
    found = [(f["rule"], f["message"]) for f in json.loads(buf.getvalue())]
    assert code == (1 if found else 0)
    return found


def rules(root: Path, check: str = "study") -> list[str]:
    return [r for r, _ in audit(root, check)]


def explore_train(repo: Path) -> None:
    assert run("--explore", "explore/look.md", data="data/train.csv",
               out="results/look.json") == 0


def test_confirmatory_run_records_mode_and_is_clean(repo: Path) -> None:  # known-negative
    explore_train(repo)
    assert run("--prereg", "prereg/count.md") == 0
    p = json.loads((repo / "results/count.json").read_text())["provenance"]
    assert (p["mode"], p["study"]) == ("confirmatory", "prereg/count.md")
    commit(repo)
    assert audit(repo) == []


def test_exploratory_run_records_mode(repo: Path) -> None:
    explore_train(repo)
    p = json.loads((repo / "results/look.json").read_text())["provenance"]
    assert (p["mode"], p["study"]) == ("exploratory", "explore/look.md")


def test_explore_without_log_refused(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run("--explore", "explore/none.md", data="data/train.csv", out="results/l.json") == 2
    assert "no exploration log" in capsys.readouterr().err


def test_unlabelled_results_stay_silent(repo: Path) -> None:  # backward compatible
    assert run() == 0
    commit(repo)
    assert audit(repo) == []


def refused(capsys: pytest.CaptureFixture[str], rule: str) -> None:
    err = capsys.readouterr().err
    assert "refused" in err and rule in err, err


def test_run_refuses_invalid_prereg(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "prereg/count.md").write_text("# count\nno front matter\n")
    commit(repo)
    assert run("--prereg", "prereg/count.md") == 2
    refused(capsys, "study/not-preregistered")


def test_run_refuses_uncommitted_prereg(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "prereg/new.md").write_text(PREREG.format(amendments=""))
    assert run("--prereg", "prereg/new.md") == 2
    refused(capsys, "not committed")


def test_run_refuses_other_experiment(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run("--prereg", "prereg/count.md", script="experiments/other.py") == 2
    refused(capsys, "study/prereg-mismatch")


def test_run_refuses_unregistered_data(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run("--prereg", "prereg/count.md", data="data/train.csv") == 2
    refused(capsys, "study/prereg-mismatch")


def test_run_refuses_data_seen_in_log(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "explore/look.md").write_text(LOG.replace('"data/train.csv"', '"data/test/part.csv"'))
    commit(repo)
    assert run("--prereg", "prereg/count.md") == 2
    refused(capsys, "study/data-reused")


def test_run_refuses_data_seen_by_hash(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # The exploration read a copy of the test data under another name: same sha256.
    # Its log reserves nothing: `run --explore` refuses a copy of its own holdout.
    (repo / "explore/look.md").write_text(LOG.replace('["data/test"]', "[]"))
    (repo / "data/copy").mkdir()
    (repo / "data/copy/part.csv").write_text("c\nd\ne\n")
    commit(repo)
    assert run("--explore", "explore/look.md", data="data/copy", out="results/look.json") == 0
    assert run("--prereg", "prereg/count.md") == 2
    refused(capsys, "study/data-reused")


def confirmed(repo: Path) -> None:
    assert run("--prereg", "prereg/count.md") == 0
    commit(repo)


AMENDMENT = """\
[[amendments]]
date = "2026-03-01"
data_seen = {seen}
what = "alpha"
why = "a reviewer asked"
"""


def test_amendment_before_data_is_clean(repo: Path) -> None:
    (repo / "prereg/count.md").write_text(
        PREREG.format(amendments=AMENDMENT.format(seen="false")).replace("0.05", "0.01"))
    commit(repo)
    confirmed(repo)
    assert audit(repo) == []


def fake_confirmatory(repo: Path) -> None:
    """A confirmatory results file written by hand at HEAD, as `run --prereg` would have."""
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True,
                          text=True, check=True).stdout.strip()
    prov = {"command": ["python", "experiments/count.py", "data/test"], "cwd": ".",
            "commit": head, "inputs": [{"path": "data/test", "sha256": "1" * 64}],
            "now": "2026-03-02T00:00:00+00:00", "mode": "confirmatory",
            "study": "prereg/count.md"}
    (repo / "results/fake.json").write_text(json.dumps({"n": 1, "provenance": prov}))


def test_change_without_amendment(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "prereg/count.md").write_text(PREREG.format(amendments="").replace("0.05", "0.1"))
    commit(repo)
    assert run("--prereg", "prereg/count.md") == 2
    refused(capsys, "study/amended")
    fake_confirmatory(repo)
    assert rules(repo) == ["study/amended"]


def test_amendment_after_data_seen(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "prereg/count.md").write_text(
        PREREG.format(amendments=AMENDMENT.format(seen="true")))
    commit(repo)
    assert run("--prereg", "prereg/count.md") == 2
    refused(capsys, "after data was seen")
    fake_confirmatory(repo)
    assert rules(repo) == ["study/amended"]


def test_later_prereg_edit_does_not_touch_earlier_result(repo: Path) -> None:
    confirmed(repo)
    (repo / "prereg/count.md").write_text(PREREG.format(amendments="").replace("0.05", "0.1"))
    commit(repo)
    assert audit(repo) == []  # the result is judged by the prereg at its own commit


def test_audit_catches_hand_written_confirmatory(repo: Path) -> None:
    # A results file claiming to be confirmatory, never produced by `run --prereg`.
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True,
                          text=True, check=True).stdout.strip()
    prov = {"command": ["python", "experiments/count.py"], "cwd": ".", "commit": head,
            "inputs": [{"path": "data/train.csv", "sha256": "0" * 64}],
            "now": "2026-03-02T00:00:00+00:00", "mode": "confirmatory",
            "study": "prereg/missing.md"}
    (repo / "results/fake.json").write_text(json.dumps({"n": 1, "provenance": prov}))
    assert rules(repo) == ["study/not-preregistered"]
    prov["study"] = "prereg/count.md"
    (repo / "results/fake.json").write_text(json.dumps({"n": 1, "provenance": prov}))
    # data/train.csv is outside the registered data, and the exploration log saw it.
    assert rules(repo) == ["study/data-reused", "study/prereg-mismatch"]


def paper(repo: Path, text: str) -> list[str]:
    (repo / "paper.tex").write_text(text)
    return [r for r in rules(repo, "numbers") if r == "numbers/exploratory-unlabelled"]


def test_exploratory_number_must_say_so(repo: Path) -> None:
    explore_train(repo)
    assert run("--prereg", "prereg/count.md") == 0
    commit(repo)
    assert paper(repo, "The training split has 2 rows.\n") == ["numbers/exploratory-unlabelled"]
    assert paper(repo, "In an exploratory look,\nthe training split has 2 rows.\n") == []
    # Another paragraph saying it does not label this one.
    assert paper(repo, "This is exploratory.\n\nThe split has 2 rows.\n") == [
        "numbers/exploratory-unlabelled"]
    assert paper(repo, "The confirmatory test read 3 rows.\n") == []


def test_derivation_with_exploratory_operand_is_exploratory(repo: Path) -> None:
    explore_train(repo)
    assert run("--prereg", "prereg/count.md") == 0
    commit(repo)
    with (repo / "osaudit.toml").open("a") as f:
        f.write('\n[[numbers.derive]]\nvalue = "5"\nexpr = "look.rows + count.rows"\n')
    assert paper(repo, "Together 5 rows.\n") == ["numbers/exploratory-unlabelled"]


def test_no_exploratory_results_no_rule(repo: Path) -> None:  # backward compatible
    assert run() == 0
    commit(repo)
    assert paper(repo, "It has 3 rows.\n") == []


def test_exploration_after_the_confirmatory_run_is_not_reuse(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Looking at a confirmatory result's data afterwards (a confound check) leaves it intact."""
    confirmed(repo)  # now 2026-03-02
    monkeypatch.setenv("OSAUDIT_NOW", "2026-03-05T00:00:00+00:00")
    assert run("--explore", "explore/look.md", out="results/after.json") == 0  # the same data/test
    commit(repo, date="2026-03-05T00:00:00+00:00")
    assert audit(repo) == []


def test_log_committed_after_the_confirmatory_run_is_not_reuse(repo: Path) -> None:
    confirmed(repo)
    (repo / "explore/later.md").write_text(LOG.replace('"data/train.csv"', '"data/test"'))
    commit(repo, date="2026-03-05T00:00:00+00:00")
    assert audit(repo) == []


def test_data_explored_after_a_confirmation_is_spent_for_a_new_one(
        repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    confirmed(repo)
    monkeypatch.setenv("OSAUDIT_NOW", "2026-03-05T00:00:00+00:00")
    assert run("--explore", "explore/look.md", out="results/after.json") == 0
    commit(repo, date="2026-03-05T00:00:00+00:00")
    monkeypatch.setenv("OSAUDIT_NOW", "2026-03-06T00:00:00+00:00")
    assert run("--prereg", "prereg/count.md", out="results/again.json") == 2
    refused(capsys, "study/data-reused")


def test_rebased_log_still_counts_as_seen(
        repo: Path, capsys: pytest.CaptureFixture[str]) -> None:  # issue #11
    """A rebase resets committer dates: the log looks later than the run, but is in its history."""
    (repo / "explore/peek.md").write_text(LOG.replace('"data/train.csv"', '"data/test"'))
    commit(repo, date="2026-03-05T00:00:00+00:00")  # after the run's now (2026-03-02)
    assert run("--prereg", "prereg/count.md") == 2
    refused(capsys, "study/data-reused")


def test_amended_message_names_commits_and_entry(repo: Path) -> None:  # issue #10
    (repo / "prereg/count.md").write_text(PREREG.format(amendments="").replace("0.05", "0.1"))
    commit(repo)
    changed = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True,
                             text=True, check=True).stdout.strip()
    fake_confirmatory(repo)
    [(rule, msg)] = audit(repo)
    assert rule == "study/amended" and changed[:12] in msg and "(2026-03-01)" in msg
    # data/test was committed with the registration: osaudit cannot tell it was unseen
    assert "data_seen = false only if no one had seen any of its data yet" in msg


def test_amended_message_change_before_data(repo: Path) -> None:
    """A change committed before any of the registered data exists predates the data."""
    fresh = PREREG.format(amendments="").replace('"data/test"', '"data/fresh"')
    (repo / "prereg/count.md").write_text(fresh)
    git(repo, "rm", "-q", "-r", "data/test")
    commit(repo)
    (repo / "prereg/count.md").write_text(fresh.replace("0.05", "0.1"))
    commit(repo)
    (repo / "data/fresh").mkdir()
    (repo / "data/fresh/a.csv").write_text("x\n")
    commit(repo)
    fake_confirmatory(repo)
    doc = json.loads((repo / "results/fake.json").read_text())
    doc["provenance"]["inputs"][0]["path"] = "data/fresh"
    (repo / "results/fake.json").write_text(json.dumps(doc))
    [(rule, msg)] = audit(repo)
    assert "data_seen = false: none of its data was committed yet" in msg


# run --prereg --dry-run (issue #9)
def dry(capsys: pytest.CaptureFixture[str], *flags: str, script: str = "experiments/count.py",
        data: str = "data/test") -> tuple[int, str]:
    capsys.readouterr()
    code = main(["run", "--prereg", "prereg/new.md", "--dry-run", "--input", data,
                 "-o", "results/new.json", *flags, "--", sys.executable, script, data])
    return code, capsys.readouterr().out


def test_dry_run_uncommitted_prereg(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "prereg/new.md").write_text(PREREG.format(amendments=""))
    assert dry(capsys) == (0, "")  # known-negative: matches, not committed, nothing ran
    assert not (repo / "results/new.json").exists()
    code, out = dry(capsys, script="experiments/other.py")  # known-positive
    assert code == 1 and out.startswith("prereg/new.md:1: study/prereg-mismatch: the command")
    code, out = dry(capsys, data="data/train.csv")
    assert code == 1 and "study/prereg-mismatch: input data/train.csv" in out
    assert "study/data-reused" in out  # seen in explore/look.md


def test_dry_run_data_not_there_yet(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "prereg/new.md").write_text(PREREG.format(amendments=""))
    assert dry(capsys, data="data/test/future.csv") == (0, "")  # boundary: checked by path


def test_dry_run_invalid_and_edited_prereg(repo: Path,
                                           capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "prereg/new.md").write_text(PREREG.format(amendments="").replace("m = 1\n", ""))
    code, out = dry(capsys)
    assert code == 1 and "study/not-preregistered" in out and "m must be" in out
    (repo / "prereg/new.md").write_text(PREREG.format(amendments=""))
    commit(repo)
    (repo / "prereg/new.md").write_text(PREREG.format(amendments="").replace("0.05", "0.1"))
    code, out = dry(capsys)
    assert code == 1 and "study/amended" in out and "uncommitted changes" in out


def test_dry_run_needs_prereg(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", "--dry-run", "--input", "data/test", "-o", "results/x.json", "--",
                 sys.executable, "experiments/count.py", "data/test"]) == 2
    assert "give --prereg" in capsys.readouterr().err


# Amendments scoped to the decisions they affect (issue #8)
SCOPED = """\
decisions = ["H1", "H2"]
[checks]
integrity = {gates}
[[amendments]]
date = "2026-03-01"
data_seen = true
what = "integrity tolerance 1e-9 -> 1e-6"
why = "float32 accuracies"
scope = {scope}
"""


def scoped(repo: Path, gates: str = '["H1"]', scope: str = '["integrity"]') -> None:
    (repo / "prereg/count.md").write_text(
        PREREG.format(amendments=SCOPED.format(gates=gates, scope=scope))
        .replace("m = 1\ncorrection = \"none\"", "m = 2\ncorrection = \"holm\""))
    commit(repo)


def test_scoped_amendment_keeps_other_decisions_confirmatory(repo: Path) -> None:
    scoped(repo)
    assert run("--prereg", "prereg/count.md") == 0
    p = json.loads((repo / "results/count.json").read_text())["provenance"]
    assert p["decisions"] == {"H1": "exploratory", "H2": "confirmatory"}
    commit(repo)
    assert audit(repo) == []  # known-negative


def test_scoped_amendment_unmarked_in_provenance(repo: Path) -> None:
    scoped(repo, scope='["H2"]')
    fake_confirmatory(repo)  # written by hand: no decisions
    [(rule, msg)] = audit(repo)
    assert rule == "study/amended" and msg.startswith("H2 of prereg/count.md affected")


def test_scoped_check_gating_everything_is_whole_study(
        repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A moved check launders every decision it lets through."""
    scoped(repo, gates='["H1", "H2"]')
    assert run("--prereg", "prereg/count.md") == 2
    refused(capsys, "affecting every decision: the result is exploratory")


def test_scope_must_name_registered_names(
        repo: Path, capsys: pytest.CaptureFixture[str]) -> None:  # boundary
    scoped(repo, scope='["H3"]')
    assert run("--prereg", "prereg/count.md") == 2
    refused(capsys, "scope of the amendment of 2026-03-01 must list")


# Row-level holdout: an input derived from seen data (issue #4)
PILOT = """\
+++
schema = "https://github.com/ASSERT-KTH/assert-research-agent/blob/main/schemas/exploration-log-v1.json"
mode = "exploratory"
holdout = ["data/test"]
data_seen = ["data/pool.jsonl"]
{keys}+++

# pilot on 2 of 5 problems, drawn with seed 7
"""
SEEN_KEYS = 'seen_keys = [{path = "data/pool.jsonl", key = "id", values = [1, 2]}]\n'
SPLIT = "# writes the held-out problems\nSRC, DST = 'data/pool.jsonl', 'data/test/held.jsonl'\n"


def holdout(repo: Path, held: list[int], keys: str = SEEN_KEYS) -> None:
    (repo / "data/pool.jsonl").write_text("".join(f'{{"id": {i}}}\n' for i in range(1, 6)))
    (repo / "data/test/held.jsonl").write_text("".join(f'{{"id": {i}}}\n' for i in held))
    (repo / "explore/pilot.md").write_text(PILOT.format(keys=keys))
    (repo / "tools").mkdir()
    (repo / "tools/split.py").write_text(SPLIT)
    commit(repo)


def derived_run(*flags: str) -> int:
    return run("--prereg", "prereg/count.md", *flags, data="data/test/held.jsonl")


DERIVED = ("--derived-from", "data/test/held.jsonl", "data/pool.jsonl", "id")


def test_derived_input_of_unseen_rows_is_clean(repo: Path) -> None:  # known-negative
    holdout(repo, [3, 4, 5])
    assert derived_run(*DERIVED) == 0
    i = json.loads((repo / "results/count.json").read_text())["provenance"]["inputs"][0]
    assert i["derived_from"] == {"path": "data/pool.jsonl", "key": "id"}
    commit(repo)
    assert audit(repo) == []


def test_derived_input_with_a_seen_row(repo: Path,
                                       capsys: pytest.CaptureFixture[str]) -> None:
    holdout(repo, [2, 3, 4])  # known-positive: problem 2 was in the pilot
    assert derived_run(*DERIVED) == 2
    refused(capsys, "holds 1 id values of data/pool.jsonl seen by explore/pilot.md: 2")


def test_derived_input_without_seen_keys(repo: Path,
                                         capsys: pytest.CaptureFixture[str]) -> None:
    holdout(repo, [3, 4, 5], keys="")  # boundary: which rows were seen is unknown
    assert derived_run(*DERIVED) == 2
    refused(capsys, "no exploration log records which id values were seen")


def test_undeclared_derivation(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    holdout(repo, [3, 4, 5])
    assert derived_run() == 2
    refused(capsys, "study/derived-undeclared: input data/test/held.jsonl is named by "
                    "tools/split.py, which also names data/pool.jsonl")


def test_derived_from_must_name_an_input(repo: Path,
                                         capsys: pytest.CaptureFixture[str]) -> None:
    holdout(repo, [3, 4, 5])
    assert derived_run("--derived-from", "data/other.jsonl", "data/pool.jsonl", "id") == 2
    assert "not an --input of this run" in capsys.readouterr().err


BAD_LOGS = {
    "front matter": "# look\n",
    "schema": LOG.replace("exploration-log-v1", "exploration-log-v0"),
    "mode": LOG.replace('mode = "exploratory"', 'mode = "confirmatory"'),
    "holdout": LOG.replace('holdout = ["data/test"]\n', ""),
    "data_seen": LOG.replace('data_seen = ["data/train.csv"]', 'data_seen = "data/train.csv"'),
    "seen_keys": LOG.replace('"exploratory"\n', '"exploratory"\nseen_keys = [{path = "data/a"}]\n'),
}


@pytest.mark.parametrize("problem", BAD_LOGS)
def test_explore_with_an_invalid_log_refused(
        repo: Path, capsys: pytest.CaptureFixture[str], problem: str) -> None:
    (repo / "explore/look.md").write_text(BAD_LOGS[problem])
    assert run("--explore", "explore/look.md", data="data/train.csv", out="results/l.json") == 2
    assert problem in capsys.readouterr().err
    assert not (repo / "results/l.json").exists()


@pytest.mark.parametrize("data", ["data/test", "data/test/part.csv", "data", "data/copy",
                                  "data/copy.csv"])
def test_explore_on_its_own_holdout_refused(
        repo: Path, capsys: pytest.CaptureFixture[str], data: str) -> None:
    """The reserved data, a part of it, a directory that holds it, and copies under other names."""
    (repo / "data/copy").mkdir()
    for copy in ("data/copy/part.csv", "data/copy.csv"):
        (repo / copy).write_text((repo / "data/test/part.csv").read_text())
    assert run("--explore", "explore/look.md", data=data, out="results/look.json") == 2
    assert "holdout data/test" in capsys.readouterr().err
    assert not (repo / "results/look.json").exists()


def test_explore_of_a_holdout_not_written_yet(repo: Path) -> None:  # a later round's data
    (repo / "explore/look.md").write_text(LOG.replace('"data/test"', '"data/round-1.csv"'))
    explore_train(repo)
    commit(repo)
    assert audit(repo) == []


def test_study_reports_an_explored_holdout(repo: Path) -> None:
    """The result was made by a tool that did not refuse, or the log changed afterwards."""
    (repo / "explore/look.md").write_text(LOG.replace('"data/test"', '"data/other"'))
    assert run("--explore", "explore/look.md", out="results/look.json") == 0
    commit(repo)
    assert audit(repo) == []
    (repo / "explore/look.md").write_text(LOG)
    commit(repo)
    assert rules(repo) == ["study/holdout-touched"]


def test_unlabelled_number_is_exploratory_among_labelled_results(repo: Path) -> None:
    assert run("--prereg", "prereg/count.md") == 0
    assert run(data="data/train.csv", out="results/plain.json") == 0
    commit(repo)
    assert paper(repo, "The split has 2 rows.\n") == ["numbers/exploratory-unlabelled"]
    assert paper(repo, "In an exploratory look, the split has 2 rows.\n") == []
    assert paper(repo, "The test read 3 rows.\n") == []


def test_manual_results_are_not_unlabelled(repo: Path) -> None:
    """A person's judgment has no run, so no mode to declare."""
    assert run("--prereg", "prereg/count.md") == 0
    (repo / "results/hand.json").write_text('{"agreed": 41}')
    with (repo / "osaudit.toml").open("a") as f:
        f.write('\n[[results.manual]]\nfile = "results/hand.json"\nby = "a"\n'
                'date = "2026-03-02"\nreason = "manual check"\n')
    commit(repo)
    assert paper(repo, "They agreed on 41 items.\n") == []
