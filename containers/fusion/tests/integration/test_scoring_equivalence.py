"""Fusion's per-cell scoring (MadiScorer) reproduces the benchmark's score_fusion exactly.

Checked on a published output (P4, Claude Code pipeline) so the test does not depend on our own fusion."""

import pandas as pd

from fusion_engine._madi.fusion_gold import anchors_by_cluster
from fusion_engine._madi.fusion_score import load_table, score_fusion
from fusion_engine.benchmark_adapter import gold_cells, task_dir
from fusion_engine.scoring import MadiScorer


def test_cell_scoring_matches_score_fusion(bench):
    run = bench / "results/claude code/companies/baseline"
    fused, membership = load_table(run / "fused.csv"), load_table(run / "membership.csv")
    official = score_fusion(task_dir(bench), fused, membership, split="validation")

    gold = gold_cells(bench, "validation")
    a2c = {str(a): str(c) for c, a in anchors_by_cluster(membership, "companies").items()}
    rows = fused.drop_duplicates("_id").set_index(fused.drop_duplicates("_id")["_id"].astype(str))
    s = MadiScorer()
    correct = 0
    for g in gold.itertuples(index=False):
        cid = a2c.get(str(g.anchor_id))
        if cid is None or cid not in rows.index:
            continue
        v = rows.at[cid, g.attribute] if g.attribute in rows.columns else None
        correct += s.is_correct(g.attribute, None if pd.isna(v) else v, g.gold_value)
    assert official["gold_coverage"] == 1.0
    assert correct == official["total_correct"]
    assert correct / len(gold) == official["overall_accuracy_all_gold"]
