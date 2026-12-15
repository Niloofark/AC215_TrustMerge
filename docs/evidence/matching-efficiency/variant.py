"""Run the pinned Parquet matcher with the same 5M sample and seed in every experiment arm."""

import sys
from importlib import import_module
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "containers/matching"))
cli = import_module("cli")

if __name__ == "__main__":
    arm, out = sys.argv[1:3]
    cli.U_SAMPLE_PAIRS = 5_000_000
    cli.SEED = 1
    if arm != "baseline" and sys.argv[3] == "all":
        from optimizations import install

        install(cli, arm, Path(out), sys.argv[3:])
    cli.main(sys.argv[3:])
