"""How the MS5 Jev rules were chosen, recomputed from the MS4 validation runs' graded values (../ms4-jev/).

    containers/fusion/docker-shell.sh python /repo/docs/evidence/ms5-jev/choose.py    # from the repo root

1. The agreement rule: Jev's confidence only where Jev and the tuned rules chose the same value, else 0.
2. The picking rule: Jev picks an attribute's value only where it was more accurate than the tuned rules.
Both on the 100 validation companies (614 graded values), clusters of matching before PR #92. Each choice is also
checked "honestly": chosen on 4/5 of the companies and scored on the other 1/5 (5 folds by company, 20 repeats).
Every number in README.md is asserted below.
"""

from pathlib import Path

import numpy as np
import pandas as pd

from fusion_engine.agreement import accuracy_coverage_curve, threshold_for_tolerance

MS4 = Path(__file__).parent.parent / "ms4-jev"
KEY = ["anchor_id", "attribute"]


def load() -> pd.DataFrame:
    t = pd.read_csv(MS4 / "tuned_cells.csv", dtype={"chosen_value": str})
    j = pd.read_csv(MS4 / "jev_after_cells.csv", dtype={"chosen_value": str})
    m = t.merge(j, on=KEY, suffixes=("_t", "_j"))
    scored = m["confidence_t"].notna() & m["confidence_j"].notna()
    m["agree"] = scored & (m["chosen_value_t"] == m["chosen_value_j"])
    m["c_agree"] = np.where(m["agree"], m["confidence_j"], 0.0)
    return m


def accepted(m: pd.DataFrame, conf: str, correct: str, tol: float) -> tuple[int, int]:
    d = m[[conf, correct]].rename(columns={conf: "confidence", correct: "correct"}).dropna()
    t = threshold_for_tolerance(accuracy_coverage_curve(d), tol)
    return (t["accepted"], round(t["accepted"] * t["error_rate"])) if t["threshold"] else (0, 0)


def folds(m: pd.DataFrame, rep: int) -> dict:
    companies = m["anchor_id"].unique()
    rng = np.random.default_rng(rep)
    return dict(zip(companies, rng.permutation(len(companies)) % 5, strict=True))


def honest_threshold(
    m: pd.DataFrame, conf: str, correct: str, tol: float, reps: int = 20
) -> tuple[float, float]:
    """Mean accepted and wrong over repeats, the threshold chosen on 4/5 of the companies, used on the other 1/5."""
    acc = wrong = 0
    for rep in range(reps):
        f = m["anchor_id"].map(folds(m, rep))
        for k in range(5):
            train, test = m[f != k], m[f == k]
            d = train[[conf, correct]].rename(columns={conf: "confidence", correct: "correct"}).dropna()
            th = threshold_for_tolerance(accuracy_coverage_curve(d), tol)["threshold"]
            if th is not None:
                kept = test[test[conf] >= th]
                acc += len(kept)
                wrong += int((~kept[correct].astype(bool)).sum())
    return round(acc / reps, 1), round(wrong / reps, 1)


def per_attribute(m: pd.DataFrame) -> pd.DataFrame:
    g = m.groupby("attribute")
    return pd.DataFrame({"n": g.size(), "rules": g["correct_t"].mean(), "jev": g["correct_j"].mean()}).round(
        3
    )


def honest_pick(m: pd.DataFrame, reps: int = 20) -> list[float]:
    out = []
    for rep in range(reps):
        f = m["anchor_id"].map(folds(m, rep))
        right = 0
        for k in range(5):
            table = per_attribute(m[f != k])
            jev = set(table.index[table["jev"] > table["rules"]])
            test = m[f == k]
            right += int(np.where(test["attribute"].isin(jev), test["correct_j"], test["correct_t"]).sum())
        out.append(right / len(m))
    return out


if __name__ == "__main__":
    m = load()
    agree = m[m["agree"]]
    print(
        "agree",
        len(agree),
        "accuracy",
        round(agree["correct_t"].mean(), 3),
        "| differ",
        int((m["confidence_t"].notna() & m["confidence_j"].notna() & ~m["agree"]).sum()),
    )
    rows = {
        "tuned rules": ("confidence_t", "correct_t"),
        "Jev": ("confidence_j", "correct_j"),
        "Jev, only when it agrees": ("c_agree", "correct_j"),
    }
    table = {name: [accepted(m, c, k, tol) for tol in (0.05, 0.08)] for name, (c, k) in rows.items()}
    honest = {name: [honest_threshold(m, c, k, tol) for tol in (0.05, 0.08)] for name, (c, k) in rows.items()}
    print(table, honest, sep="\n")
    attrs = per_attribute(m)
    print(attrs)
    pick = set(attrs.index[attrs["jev"] > attrs["rules"]])
    picked = np.where(m["attribute"].isin(pick), m["correct_j"], m["correct_t"]).mean()
    hp = honest_pick(m)
    print(
        "pick",
        sorted(pick),
        round(picked, 3),
        "honest",
        round(float(np.mean(hp)), 3),
        round(min(hp), 3),
        round(max(hp), 3),
    )

    assert (len(agree), round(agree["correct_t"].mean(), 3)) == (545, 0.851)
    assert table == {
        "tuned rules": [(0, 0), (136, 3)],
        "Jev": [(0, 0), (199, 9)],
        "Jev, only when it agrees": [(124, 2), (296, 15)],
    }
    assert honest["Jev, only when it agrees"] == [(53.7, 3.4), (286.3, 14.9)]
    assert honest["Jev"][1] == (187.6, 9.8)
    assert pick == {"city", "founded", "industry"}
    assert (round(picked, 3), round(float(np.mean(hp)), 3)) == (0.796, 0.792)
    print("All numbers in README.md match.")
