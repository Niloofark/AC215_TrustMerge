"""Borrow clusters from a published MaDI-Bench pipeline while our own matcher is not ready.

Writes a membership.csv (record_id, source, cluster_id) that fusion reads with `--clusters pipeline`:
    p1  from P1's stored fused.csv: each row's `_fusion_sources` lists the records of one cluster
    p4  from P4's (Claude Code) stored membership.csv
Every normalized record not in any cluster becomes a cluster of its own, as a matcher's output would.
Running our fusion on the same clusters as P1 or P4 compares the fusion step alone.

Usage:
    fusion-clusters --from p1 --madi ../../data/raw/MaDI-Bench --normalized-dir ../../data/normalized \
        --out ../../data/matching/v0_p1/membership.csv
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

import pandas as pd

from ._madi.fusion_gold import parse_id_list
from .candidates import load_normalized
from .config import TASK_SUBDIR, source_of

log = logging.getLogger("fusion.clusters")

STORED = {
    "p1": Path(TASK_SUBDIR) / "output" / "data_fusion" / "fused.csv",
    "p4": Path("results") / "claude code" / "companies" / "baseline" / "membership.csv",
}


def from_pydi_fused(path: str | Path) -> pd.DataFrame:
    """Membership from a PyDI fused table (`_id` = cluster, `_fusion_sources` = its records)."""
    fused = pd.read_csv(path, dtype=str, usecols=["_id", "_fusion_sources"])
    rows = [
        {"record_id": rid, "cluster_id": f"p1_{cid}"}
        for cid, sources in zip(fused["_id"], fused["_fusion_sources"], strict=False)
        for rid in parse_id_list(sources)
    ]
    return pd.DataFrame(rows, columns=["record_id", "cluster_id"])


def from_membership(path: str | Path, prefix: str) -> pd.DataFrame:
    m = pd.read_csv(path, dtype=str, usecols=["record_id", "cluster_id"])
    return m.assign(cluster_id=prefix + m["cluster_id"])


def complete(membership: pd.DataFrame, record_ids: pd.Series) -> pd.DataFrame:
    """One cluster per record: drop records listed twice (keep first), add singletons for unclustered records."""
    m = membership.dropna().drop_duplicates("record_id", keep="first")
    m = m[m["record_id"].isin(set(record_ids))]
    missing = sorted(set(record_ids) - set(m["record_id"]))
    m = pd.concat(
        [m, pd.DataFrame({"record_id": missing, "cluster_id": [f"single_{r}" for r in missing]})],
        ignore_index=True,
    )
    m["source"] = m["record_id"].map(source_of)
    return m[["record_id", "source", "cluster_id"]]


def build(which: str, madi: str | Path, normalized_dir: str | Path) -> pd.DataFrame:
    path = Path(madi) / STORED[which]
    if not path.is_file():
        raise FileNotFoundError(
            f"{path} not found: --madi must be a full MaDI-Bench clone (with stored outputs)"
        )
    raw = from_pydi_fused(path) if which == "p1" else from_membership(path, "p4_")
    return complete(raw, load_normalized(normalized_dir)["record_id"])


def cli(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="which", choices=sorted(STORED), required=True)
    ap.add_argument("--madi", required=True, help="full MaDI-Bench clone (stored outputs)")
    ap.add_argument("--normalized-dir", default="/data/normalized")
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    m = build(args.which, args.madi, args.normalized_dir)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    m.to_csv(out, index=False)
    sizes = m.groupby("cluster_id").size()
    log.info(
        "%s clusters: %d records in %d clusters (%d with 2+ records) -> %s",
        args.which,
        len(m),
        len(sizes),
        int((sizes > 1).sum()),
        out,
    )


if __name__ == "__main__":
    cli()
