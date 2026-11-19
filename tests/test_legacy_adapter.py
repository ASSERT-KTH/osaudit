"""The standard adapter for Python verifiers that expose a structured ``result``."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from osaudit._legacy_adapter import main


def run_adapter(root: Path, source: str) -> tuple[int, str, str]:
    import contextlib
    import io

    script = root / "verify.py"
    script.write_text(source)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main([str(script)])
    return code, out.getvalue(), err.getvalue()


def test_subprocess_contract(tmp_path: Path) -> None:
    """The real module entry point isolates verifier stdout from structured stdout."""
    script = tmp_path / "verify.py"
    script.write_text('print("log")\nresult = {"ok": True}\n')
    package = Path(__file__).resolve().parent.parent
    run = subprocess.run([sys.executable, "-m", "osaudit._legacy_adapter", str(script)],
                         cwd=package, text=True, capture_output=True)
    assert run.returncode == 0
    assert run.stderr == "log\n"
    assert json.loads(run.stdout) == {"ok": True}


def test_dictionary_result_and_diagnostics(tmp_path: Path) -> None:  # known-positive
    code, out, err = run_adapter(tmp_path, """\
import json
assert 2 + 2 == 4
print("diagnostic from the original verifier")
result = {"count": 4, "ratio": 1.0}
print(json.dumps({"ignored": "diagnostic, not result"}))
""")
    assert code == 0
    assert json.loads(out) == {"count": 4, "ratio": 1.0}
    assert len(out.splitlines()) == 1
    assert "diagnostic from the original verifier" in err
    assert '"ignored"' in err


def test_zero_argument_result_function(tmp_path: Path) -> None:
    code, out, err = run_adapter(tmp_path, """\
def result():
    print("computing the declared result")
    assert True
    return {"answer": 42}
""")
    assert (code, json.loads(out)) == (0, {"answer": 42})
    assert "computing the declared result" in err


def test_result_function_with_required_arguments_is_rejected(tmp_path: Path) -> None:  # boundary
    code, out, err = run_adapter(tmp_path, "def result(unexpected):\n    return {}\n")
    assert code == 1
    assert out == ""
    assert "zero-argument" in err


def test_assertion_failure_executes_and_emits_no_result(tmp_path: Path) -> None:  # known-fail
    code, out, err = run_adapter(tmp_path, """\
assert 2 + 2 == 5, "the original assertion must run"
result = {"must_not_be_emitted": True}
""")
    assert code == 1
    assert out == ""
    assert "AssertionError" in err and "the original assertion must run" in err


def test_missing_result_is_rejected(tmp_path: Path) -> None:
    code, out, err = run_adapter(tmp_path, 'print("nothing structured")\n')
    assert code == 1
    assert out == ""
    assert "nothing structured" in err
    assert "result" in err


def test_non_object_result_is_rejected(tmp_path: Path) -> None:
    code, out, err = run_adapter(tmp_path, "result = [1, 2]\n")
    assert code == 1
    assert out == ""
    assert "JSON object" in err


@pytest.mark.parametrize("value", ["{'x': object()}", "{'x': float('nan')}"])
def test_invalid_json_is_rejected(tmp_path: Path, value: str) -> None:
    code, out, err = run_adapter(tmp_path, f"result = {value}\n")
    assert code == 1
    assert out == ""
    assert "JSON" in err


def test_sibling_import_and_legacy_arguments(tmp_path: Path) -> None:
    (tmp_path / "helper.py").write_text("VALUE = 7\n")
    (tmp_path / "verify.py").write_text("""\
import sys
from helper import VALUE
assert sys.argv == [__file__, "input.csv"]
result = {"value": VALUE, "argument": sys.argv[1]}
""")
    import contextlib
    import io

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main([str(tmp_path / "verify.py"), "input.csv"])
    assert code == 0 and err.getvalue() == ""
    assert json.loads(out.getvalue()) == {"value": 7, "argument": "input.csv"}
