#!/usr/bin/env python3
"""Print a Markdown summary of one check's test results, for a CI job's summary page ($GITHUB_STEP_SUMMARY).

Usage: python3 scripts/test_summary.py <title> [<junit.xml> [<coverage.xml>]]
Reads the JUnit report (pytest --junitxml, Vitest's or Playwright's junit reporter) and the Cobertura coverage
report (pytest-cov --cov-report=xml). A file that is missing, e.g. because an earlier step failed, is reported as
such. Standard library only, so it runs on the CI runner without installing anything.
"""

import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def junit_counts(path: Path) -> dict[str, int]:
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    counts = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    for suite in suites:
        for key in counts:
            counts[key] += int(float(suite.get(key, 0) or 0))
    return counts


def coverage_percent(path: Path) -> float:
    return 100 * float(ET.parse(path).getroot().get("line-rate", 0))


def summary(title: str, junit: Path | None, coverage: Path | None) -> str:
    lines = [f"### {title}", ""]
    if junit is None:
        lines.append("No test report for this check.")
    elif not junit.is_file():
        lines.append(f"No test report (`{junit}` was not written; see the job log).")
    else:
        c = junit_counts(junit)
        failed = c["failures"] + c["errors"]
        passed = c["tests"] - failed - c["skipped"]
        mark = "❌" if failed else "✅"
        lines.append(f"{mark} {passed} passed, {failed} failed, {c['skipped']} skipped ({c['tests']} tests)")
    if coverage is not None:
        if coverage.is_file():
            lines.append(f"\nLine coverage: **{coverage_percent(coverage):.1f}%**")
        else:
            lines.append(f"\nNo coverage report (`{coverage}` was not written).")
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    if not 1 <= len(argv) <= 3:
        print(__doc__, file=sys.stderr)
        return 2
    junit = Path(argv[1]) if len(argv) > 1 else None
    coverage = Path(argv[2]) if len(argv) > 2 else None
    print(summary(argv[0], junit, coverage))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
