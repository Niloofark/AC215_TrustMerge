"""The vendored MaDI-Bench scorer is byte-identical to the pinned clone (runs only with a full clone)."""

import filecmp
from pathlib import Path

import trustmerge_eval._madi as vendored


def test_vendored_files_identical(full_clone) -> None:
    here = Path(vendored.__file__).parent
    for name in ("fusion_rules.py", "fusion_gold.py", "fusion_score.py"):
        assert filecmp.cmp(here / name, full_clone / "madi_bench/evaluation" / name, shallow=False), name
