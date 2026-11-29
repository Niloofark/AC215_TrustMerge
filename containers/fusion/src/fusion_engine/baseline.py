"""Rule-based fusion baselines (MS2): naive and tuned.

    naive  one rule for every attribute: favour_sources forbes > dbpedia > fullcontact
    tuned  per attribute, the rule (and source order) with the best accuracy on VALIDATION gold cells
           (same design as the benchmark's P1/P2 fusion). Its choices are saved to tuned_rules.json and
           reused unchanged on test.

Every fused value becomes a FusionDecision with agreement confidence.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from .agreement import agreement_confidence
from .config import ATTRIBUTE_TYPES, ATTRIBUTES, DEFAULT_SOURCE_PRIORITY, RULES_BY_TYPE, SOURCE_ORDERS_TO_TRY
from .decision import CandidateView, FusionDecision, decide, explain
from .rules import Candidate, apply_rule, norm_text
from .scoring import Scorer, values_agree

Key = tuple[str, str]  # (cluster_id, attribute)


@dataclass(frozen=True)
class RuleChoice:
    rule: str
    priority: tuple[str, ...] = tuple(DEFAULT_SOURCE_PRIORITY)

    @property
    def label(self) -> str:
        if self.rule == "favour_sources":
            return f"rule:favour_sources[{'>'.join(self.priority)}]"
        return f"rule:{self.rule}"

    def to_dict(self) -> dict:
        return {"rule": self.rule, "priority": list(self.priority), "label": self.label}

    @classmethod
    def from_dict(cls, d: dict) -> RuleChoice:
        return cls(d["rule"], tuple(d["priority"]))


def naive_choices() -> dict[str, RuleChoice]:
    return {a: RuleChoice("favour_sources", tuple(DEFAULT_SOURCE_PRIORITY)) for a in ATTRIBUTES}


def save_choices(choices: dict[str, RuleChoice], path: Path, meta: dict) -> None:
    path.write_text(
        json.dumps({**meta, "rules": {a: c.to_dict() for a, c in choices.items()}}, indent=2),
        encoding="utf-8",
    )


def load_choices(path: str | Path) -> tuple[dict[str, RuleChoice], dict]:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    return {a: RuleChoice.from_dict(c) for a, c in d["rules"].items()}, {
        k: v for k, v in d.items() if k != "rules"
    }


# ---------------------------------------------------------------- fusing


def group_candidates(cands: pd.DataFrame) -> dict[Key, list[Candidate]]:
    groups: dict[Key, list[Candidate]] = {}
    has_date = "source_date" in cands.columns
    has_prob = "match_probability" in cands.columns
    has_weak = "weak" in cands.columns
    for row in cands.itertuples(index=False):
        prob = row.match_probability if has_prob else None
        groups.setdefault((str(row.cluster_id), row.attribute), []).append(
            Candidate(
                value=str(row.value),
                source=row.source,
                record_id=str(row.record_id),
                source_date=row.source_date if has_date else None,
                match_probability=None if prob is None or pd.isna(prob) else float(prob),
                weak=bool(row.weak) if has_weak else False,
            )
        )
    return groups


def candidate_views(cands: list[Candidate]) -> list[CandidateView]:
    by_value: dict[str, CandidateView] = {}
    for c in cands:
        view = by_value.setdefault(
            norm_text(c.value), CandidateView(value=c.value, sources=[], record_ids=[])
        )
        if c.source not in view.sources:
            view.sources.append(c.source)
        view.record_ids.append(c.record_id)
    for v in by_value.values():
        v.sources.sort()
    return list(by_value.values())


def fuse_one(
    run_id: str,
    cluster_id: str,
    attribute: str,
    cands: list[Candidate],
    choice: RuleChoice,
    threshold: float | None = None,
    tolerance: float | None = None,
) -> FusionDecision:
    chosen, _ = apply_rule(choice.rule, cands, list(choice.priority))
    views = candidate_views(cands)
    # count sources, not records; a source supports the value when it states the same fact (as in the app)
    total_sources = len({c.source for c in cands})
    support = (
        sorted({c.source for c in cands if not c.weak and values_agree(attribute, c.value, chosen)})
        if chosen is not None
        else []
    )
    conf = agreement_confidence(len(support), total_sources) if chosen is not None else None
    return FusionDecision(
        run_id=run_id,
        cluster_id=cluster_id,
        attribute=attribute,
        candidates=views,
        chosen_value=chosen,
        supporting_sources=support,
        method=choice.label,
        confidence=None if conf is None else round(conf, 4),
        confidence_type="agreement",
        decision=decide(conf, chosen, threshold),
        reason=explain(
            views,
            chosen,
            conf,
            len(support),
            total_sources,
            weak_sources=len({c.source for c in cands if c.weak}),
            attribute=attribute,
        ),
        tolerance=tolerance,
        threshold=threshold,
    )


def fuse_all(
    groups: dict[Key, list[Candidate]], choices: dict[str, RuleChoice], run_id: str
) -> dict[Key, FusionDecision]:
    return {key: fuse_one(run_id, key[0], key[1], cands, choices[key[1]]) for key, cands in groups.items()}


def fused_table(decisions: dict[Key, FusionDecision], cluster_ids) -> pd.DataFrame:
    """fused.csv: _id + the 8 attributes, one row per cluster (MaDI-Bench submission format)."""
    rows = {cid: {"_id": cid} for cid in cluster_ids}
    for (cid, attr), d in decisions.items():
        rows.setdefault(cid, {"_id": cid})[attr] = d.chosen_value
    return pd.DataFrame(list(rows.values()), columns=["_id", *ATTRIBUTES])


# ---------------------------------------------------------------- scoring against gold cells


def score_cells(
    gold: pd.DataFrame,
    anchor_to_cluster: dict[str, str],
    groups: dict[Key, list[Candidate]],
    decisions: dict[Key, FusionDecision],
    scorer: Scorer,
) -> pd.DataFrame:
    """One row per graded gold cell. A gold entity without a cluster, or a cell without candidates,
    counts as wrong (as the benchmark's all-gold accuracy)."""
    rows = []
    for g in gold.itertuples(index=False):
        cid = anchor_to_cluster.get(str(g.anchor_id))
        key = (cid, g.attribute) if cid is not None else None
        cands = groups.get(key, []) if key else []
        d = decisions.get(key) if key else None
        chosen = d.chosen_value if d else None
        rows.append(
            {
                "anchor_id": g.anchor_id,
                "gold_id": g.gold_id,
                "cluster_id": cid,
                "attribute": g.attribute,
                "gold_value": g.gold_value,
                "chosen_value": chosen,
                "method": d.method if d else None,
                "confidence": d.confidence if d else None,
                "n_values": len(d.candidates) if d else 0,
                "n_sources": len({c.source for c in cands}),
                "gold_in_candidates": any(
                    scorer.is_correct(g.attribute, c.value, g.gold_value) for c in cands
                ),
                "correct": scorer.is_correct(g.attribute, chosen, g.gold_value),
            }
        )
    return pd.DataFrame(rows)


def tune_choices(
    gold: pd.DataFrame,
    anchor_to_cluster: dict[str, str],
    groups: dict[Key, list[Candidate]],
    scorer: Scorer,
    run_id: str,
) -> tuple[dict[str, RuleChoice], pd.DataFrame]:
    """Per attribute, try every applicable rule on the given (VALIDATION) gold cells and keep the best.
    Ties keep the earlier rule in config order (stable sort)."""
    trials = []
    for attribute in ATTRIBUTES:
        gold_a = gold[gold["attribute"] == attribute]
        if gold_a.empty:
            continue
        keys = {(anchor_to_cluster.get(str(a)), attribute) for a in gold_a["anchor_id"]}
        sub = {k: groups[k] for k in keys if k in groups}
        for rule in RULES_BY_TYPE[ATTRIBUTE_TYPES[attribute]]:
            orders = SOURCE_ORDERS_TO_TRY if rule == "favour_sources" else [DEFAULT_SOURCE_PRIORITY]
            for order in orders:
                choice = RuleChoice(rule, tuple(order))
                dec = {k: fuse_one(run_id, k[0], k[1], c, choice) for k, c in sub.items()}
                cells = score_cells(gold_a, anchor_to_cluster, sub, dec, scorer)
                trials.append(
                    {
                        "attribute": attribute,
                        "method": choice.label,
                        "accuracy": cells["correct"].mean(),
                        "n_cells": len(cells),
                        "choice": choice,
                    }
                )
    trials_df = pd.DataFrame(trials)
    best = (
        trials_df.sort_values(["attribute", "accuracy"], ascending=[True, False], kind="stable")
        .groupby("attribute")
        .head(1)
    )
    choices = {r.attribute: r.choice for r in best.itertuples()}
    for attribute in ATTRIBUTES:  # attributes without gold cells fall back to the naive rule
        choices.setdefault(attribute, naive_choices()[attribute])
    return choices, trials_df.drop(columns="choice")
