"""Combine the two CI reports and enforce each component's coverage floor."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


def combine(part: str, reports: Path, root: Path) -> None:
    project = root / "containers" / part
    dest = reports / "combined" / part
    dest.mkdir(parents=True, exist_ok=True)
    for suite in ("unit", "integration"):
        source = reports / f"test-reports-{part}-{suite}" / "coverage-data"
        shutil.copyfile(source, dest / f".coverage.{suite}")
    env = {**os.environ, "COVERAGE_FILE": str(dest / ".coverage")}
    cmd = [sys.executable, "-m", "coverage"]
    for args in (
        ["combine", str(dest)],
        ["xml", "-o", str(dest / "coverage.xml")],
        ["html", "-d", str(dest / "htmlcov")],
        ["report", "--fail-under=50"],
    ):
        subprocess.run([*cmd, *args], cwd=project, env=env, check=True)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        subprocess.run(
            [
                sys.executable,
                str(root / "scripts/test_summary.py"),
                f"{part} integration results and combined coverage",
                str(reports / f"test-reports-{part}-integration/report.xml"),
                str(dest / "coverage.xml"),
            ],
            stdout=summary,
            check=True,
        )


if __name__ == "__main__":
    for component in json.loads(os.environ["PYTHON_PARTS"]):
        combine(
            component, Path(sys.argv[1]).resolve(), Path(__file__).resolve().parents[1]
        )
