#!/usr/bin/env python3
"""
Test launcher for BSFC.

History: this used to be a separate, hand-rolled smoke harness that duplicated
the pytest suite. The two copies drifted apart from the source (and from each
other), which is how the project ended up reporting "all tests passing" while
the real suite was red. To avoid that failure mode, this script now simply
delegates to the canonical pytest suite in this directory.

Usage:
    python tests/run_tests.py            # run the full pytest suite
    python tests/run_tests.py -k junk    # forward extra args to pytest

If pytest is not installed, it falls back to the stdlib integration smoke test
(tests/test_integration.py), preserving the original "runs without pytest"
promise for at least basic coverage.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent


def _run_pytest(extra_args: list[str]) -> int:
    return subprocess.call([sys.executable, "-m", "pytest", str(TESTS_DIR), *extra_args])


def _run_stdlib_fallback() -> int:
    sys.path.insert(0, str(TESTS_DIR.parent / "src"))
    sys.path.insert(0, str(TESTS_DIR))
    from test_integration import run_integration_test  # type: ignore

    print("[run_tests] pytest not found — running stdlib integration smoke test only.\n")
    return 0 if run_integration_test(verbose=True) else 1


def main(argv: list[str]) -> int:
    try:
        import pytest  # noqa: F401
    except ImportError:
        return _run_stdlib_fallback()
    return _run_pytest(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
