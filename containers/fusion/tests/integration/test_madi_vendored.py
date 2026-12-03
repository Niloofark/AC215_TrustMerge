"""The vendored MaDI-Bench evaluation files are byte-identical to the pinned clone."""

import filecmp
import subprocess
from pathlib import Path

import fusion_engine._madi as vendored
from fusion_engine.config import MADI_COMMIT


def test_vendored_files_identical(bench):
    # only check the commit when bench is its own git repository (not a folder inside ours)
    top = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], cwd=bench, capture_output=True, text=True
    ).stdout.strip()
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=bench, capture_output=True, text=True
    ).stdout.strip()
    if top and Path(top).resolve() == bench.resolve():
        assert head == MADI_COMMIT, f"clone is at {head}, the team guide pins {MADI_COMMIT}"
    here = Path(vendored.__file__).parent
    for name in ("fusion_rules.py", "fusion_gold.py", "fusion_score.py"):
        assert filecmp.cmp(here / name, bench / "madi_bench/evaluation" / name, shallow=False), name
