"""Run the full integration suite against a disposable engine configured in .env.test."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import pytest

SUITE = Path(__file__).resolve().parents[1] / "tests" / "integration"


class CompatibilityRun:
    """Count completed tests separately from collection and fixture errors."""

    def __init__(self) -> None:
        self.selected = 0
        self.deselected = 0
        self.passed = 0
        self.failed = 0
        self.errors = 0
        self.skipped = 0
        self.xpassed = 0
        self._passed_calls: set[str] = set()

    def pytest_collection_finish(self, session: pytest.Session) -> None:
        self.selected = len(session.items)

    def pytest_deselected(self, items: list[pytest.Item]) -> None:
        self.deselected += len(items)

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        # A skipped module never appears in session.items.
        self.skipped += report.skipped
        self.errors += report.failed

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if report.skipped:  # Includes expected failures (xfail).
            self.skipped += 1
        elif report.failed:
            if report.when == "call":
                self.failed += 1
            else:
                self.errors += 1
        elif report.when == "call" and report.passed:
            if hasattr(report, "wasxfail"):
                self.xpassed += 1
            else:
                self._passed_calls.add(report.nodeid)
        elif (
            report.when == "teardown"
            and report.passed
            and report.nodeid in self._passed_calls
        ):
            self._passed_calls.remove(report.nodeid)
            self.passed += 1

    def complete(self) -> bool:
        return self.selected == self.passed > 0 and not any(
            (self.failed, self.errors, self.skipped, self.xpassed, self.deselected)
        )

    def counts(self) -> str:
        return (
            f"selected={self.selected} passed={self.passed} failed={self.failed} "
            f"errors={self.errors} skipped={self.skipped} xpassed={self.xpassed} "
            f"deselected={self.deselected}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    if os.environ.get("PYTEST_ADDOPTS", "").strip():
        parser.error("unset PYTEST_ADDOPTS to verify the full integration suite")

    run = CompatibilityRun()
    status = pytest.main(
        [
            "-q",
            "--tb=short",
            "-o",
            "addopts=",
            "-o",
            "strict_database_cleanup=true",
            str(SUITE),
        ],
        plugins=[run],
    )
    counts = run.counts()
    print(f"Engine compatibility: {counts}")
    if output := os.environ.get("GITHUB_OUTPUT"):
        # Only fixed labels and numbers go to the job summary.
        try:
            with Path(output).open("a", encoding="utf-8") as stream:
                print(f"counts={counts}", file=stream)
        except OSError:
            print(
                "Could not write compatibility counts to GITHUB_OUTPUT.",
                file=sys.stderr,
            )
            return int(status) or 1

    if status:
        return int(status)
    if not run.complete():
        print(
            "Incomplete run. Check .env.test and run every integration test.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
