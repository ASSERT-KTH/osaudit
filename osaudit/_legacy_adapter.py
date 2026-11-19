"""Adapt a legacy Python verifier to the JSON contract of ``osaudit run``.

The verifier executes normally, then its global ``result`` dictionary (or zero-argument
``result()`` function) becomes the sole stdout object. Its original stdout is diagnostics and
is redirected to stderr; failures and an absent or invalid result produce no stdout object.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import inspect
import json
import sys
import traceback
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType
from typing import Any, cast


class AdapterError(Exception):
    """The verifier did not expose one serializable result object."""


def _load(path: Path) -> ModuleType:
    """Run a Python file as ``__main__``, including its directory on the import path."""
    spec = importlib.util.spec_from_file_location("__main__", path)
    if spec is None or spec.loader is None:
        raise AdapterError(f"{path}: cannot load as a Python module")
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(path.parent.resolve()))
    sys.modules["__main__"] = module
    spec.loader.exec_module(module)
    return module


def adapt(path: Path, argv: Sequence[str] = ()) -> dict[str, Any]:
    """Execute a verifier and return its declared result, without writing to real stdout."""
    module = _load(path)
    declared = getattr(module, "result", None)
    if declared is None:
        raise AdapterError(f"{path}: declare a result dictionary or zero-argument result()")
    if inspect.isfunction(declared):
        try:
            inspect.signature(declared).bind()
        except TypeError as e:
            raise AdapterError("result() must be a zero-argument function") from e
        value = declared()
    elif isinstance(declared, dict):
        value = declared
    else:
        raise AdapterError("result must be a JSON object dictionary or a zero-argument function")
    if not isinstance(value, dict):
        raise AdapterError("result() must return a JSON object")
    try:
        encoded = json.dumps(value, allow_nan=False)
    except (TypeError, ValueError) as e:
        raise AdapterError(f"result is not valid JSON: {e}") from e
    return cast(dict[str, Any], json.loads(encoded))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m osaudit._legacy_adapter",
        description="Run VERIFY.py, preserve its diagnostics on stderr, and print its declared "
                    "result dictionary (or zero-argument result()) as one JSON object.",
    )
    parser.add_argument("verifier", type=Path, help="legacy Python verifier to execute")
    parser.add_argument("args", nargs=argparse.REMAINDER,
                        help="arguments passed unchanged to the verifier")
    args = parser.parse_args(argv)
    path = args.verifier.resolve()
    saved_argv = sys.argv
    saved_path = sys.path.copy()
    saved_main = sys.modules.get("__main__")
    sys.argv = [str(path), *args.args]
    try:
        with contextlib.redirect_stdout(sys.stderr):
            result = adapt(path, args.args)
    except AdapterError as e:
        print(f"legacy adapter: {e}", file=sys.stderr)
        return 1
    except Exception:
        traceback.print_exc(file=sys.stderr)
        return 1
    finally:
        sys.argv = saved_argv
        sys.path[:] = saved_path
        if saved_main is None:
            sys.modules.pop("__main__", None)
        else:
            sys.modules["__main__"] = saved_main
    print(json.dumps(result, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
