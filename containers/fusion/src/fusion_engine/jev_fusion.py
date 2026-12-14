"""The `jev` fusion method: Jev answers one question per attribute of each cluster, and its probabilities become scores.

The tuned rules still make the pick inside the option Jev prefers, so a fused value is always a value a source gave
(keypeople: a union of source lists). Record ids are never sent to Jev.

Two choices made on the validation split (docs/evidence/ms5-jev/README.md):
- Jev's pick is used only for JEV_PICK_ATTRIBUTES, where it was more accurate than the tuned rules; for the other
  attributes the tuned rules' value stays.
- A value keeps Jev's probability as its confidence only when Jev and the tuned rules chose the same value. When they
  disagree, the confidence is 0, so the value goes to review.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

import pandas as pd

from .baseline import RuleChoice
from .config import ATTRIBUTES, DEFAULT_SOURCE_PRIORITY
from .decision import FusionDecision, explain
from .jev_client import JevAnswer, JevClient
from .rules import Candidate, apply_rule, norm_text, to_list
from .scoring import values_agree
from .train import chosen_confidence

log = logging.getLogger(__name__)

JEV_MAX_OPTIONS = 10
# The app accepts nothing at its null-threshold default of 1.0, so no Jev score may reach it.
SCORE_CAP = 0.9999
TASK = (
    "Several data sources describe what should be one company. Each record lists one source's values. "
    "Judge each value as of about 2016, when the sources were published."
)
# The benchmark's target schema: names without legal suffixes (docs/team_guide.md, section 6).
ATTRIBUTE_TEXT = {
    "name": "name (without legal suffixes such as Inc, Ltd, AG or PLC)",
    "founded": "founding year",
    "country": "headquarters country",
    "city": "headquarters city",
    "industry": "GICS industry",
    "assets": "total assets in US dollars",
    "revenue": "annual revenue in US dollars",
    "keypeople": "key people",
}
# An extra option on every choice question, so Jev can say that no source gives the right value. It is never picked:
# its probability only lowers the confidence of the value that is picked.
NONE_OPTION = "none"
NONE_TEXT = "None of these values is correct"
NOT_SENT = "Not sent to Jev (--limit), so the value is the tuned rules' pick."
NOT_ANSWERED = "Jev gave no usable answer, so the value is the tuned rules' pick."
NONE_JUDGED = "Jev judged none of the source values correct, so the value is the tuned rules' pick."
DISAGREE = "Jev and the tuned rules chose different values, so this value goes to review."
RULES_NO_VALUE = "The tuned rules gave no value to compare with Jev's pick, so this value goes to review."
# Jev picks the value only for these attributes; it was more accurate than the tuned rules on them on the validation
# split (founded +0.056, city +0.050, industry +0.010) and less accurate on name (-0.090). Frozen before the test split.
JEV_PICK_ATTRIBUTES = frozenset({"city", "founded", "industry"})

Key = tuple[str, str]


@dataclass
class Question:
    attribute: str
    kind: Literal["choice", "noul"]
    options: list[list[int]]  # candidate row labels of each option, in option order
    values: list[str]  # the value shown for each option


def option_key(i: int) -> str:
    return chr(ord("a") + i)


def _order(source: str, priority: Sequence[str]) -> int:
    return list(priority).index(source) if source in priority else len(priority)


def _candidates(rows: pd.DataFrame) -> list[Candidate]:
    return [
        Candidate(
            value=str(r.value),
            source=r.source,
            record_id=str(r.record_id),
            weak=bool(getattr(r, "weak", False)),
        )
        for r in rows.itertuples()
    ]


def plan_questions(rows: pd.DataFrame, choices: dict[str, RuleChoice]) -> list[Question]:
    """The questions for one cluster's candidate rows: a choice for 2+ options, a noul for one."""
    questions = []
    for attribute in ATTRIBUTES:
        sub = rows[rows["attribute"] == attribute]
        if sub.empty:
            continue
        choice = choices[attribute]
        ordered = sorted(
            sub.index,
            key=lambda i: (_order(sub.at[i, "source"], choice.priority), str(sub.at[i, "record_id"])),
        )
        if attribute == "keypeople":  # one question on the rule's value, whatever the lists say
            value, _ = apply_rule(choice.rule, _candidates(sub.loc[ordered]), list(choice.priority))
            if value is not None:
                questions.append(Question(attribute, "noul", [ordered], [value]))
            continue
        options: list[list[int]] = []
        for i in ordered:
            for option in options:
                if values_agree(attribute, sub.at[i, "value"], sub.at[option[0], "value"]):
                    option.append(i)
                    break
            else:
                options.append([i])
        if len(options) > JEV_MAX_OPTIONS:  # keep the options most sources back; earlier wins a tie
            backing = [len({sub.at[i, "source"] for i in option}) for option in options]
            keep = sorted(sorted(range(len(options)), key=lambda k: (-backing[k], k))[:JEV_MAX_OPTIONS])
            options = [options[k] for k in keep]
        kind = "choice" if len(options) > 1 else "noul"
        questions.append(Question(attribute, kind, options, [str(sub.at[o[0], "value"]) for o in options]))
    return questions


def _records(rows: pd.DataFrame) -> list[dict[str, str]]:
    """One dict per source record: source, source date and its values. No record id."""
    records = []
    for record_id, group in rows.groupby("record_id", sort=False):
        first = group.iloc[0]
        record = {"source": first["source"]}
        if "source_date" in group and not pd.isna(first["source_date"]):
            record["source_date"] = str(first["source_date"])
        values = dict(zip(group["attribute"], group["value"], strict=True))
        record.update({a: str(values[a]) for a in ATTRIBUTES if a in values})
        records.append(
            ((_order(first["source"], DEFAULT_SOURCE_PRIORITY), first["source"], str(record_id)), record)
        )
    return [record for _, record in sorted(records, key=lambda t: t[0])]


def _question_body(q: Question) -> dict[str, Any]:
    text = ATTRIBUTE_TEXT[q.attribute]
    if q.kind == "choice":
        criteria = {option_key(k): value for k, value in enumerate(q.values)}
        criteria[NONE_OPTION] = NONE_TEXT
        return {
            "type": "choice",
            "instructions": f"Which value is the company's {text}? If none of them is correct, choose none.",
            "criteria": criteria,
        }
    if q.attribute == "keypeople":
        instructions = f"Are all of these people key people of the company: {q.values[0]}?"
    else:
        instructions = f"Is {json.dumps(q.values[0], ensure_ascii=False)} the company's {text}?"
    criteria = {"true": "Yes, this value is correct", "false": "No, it is wrong or out of date"}
    return {"type": "noul", "instructions": instructions, "criteria": criteria}


def build_request(model: str, rows: pd.DataFrame, questions: list[Question]) -> dict[str, Any]:
    return {
        "model": model,
        "state": {"task": TASK, "records": _records(rows)},
        "questions": {q.attribute: _question_body(q) for q in questions},
    }


def _prob(value: object) -> float | None:
    """A probability from 0 to 1, capped below the app's accept-nothing value; None if it is not one."""
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0.0 <= value <= 1.0:
        return None
    return round(min(float(value), SCORE_CAP), 4)


def _is_source_value(attribute: str, value: str, values: list[str]) -> bool:
    if value in values:
        return True
    if attribute == "keypeople":  # a union of the sources' lists
        known = {norm_text(item) for v in values for item in to_list(v)}
        return all(norm_text(item) in known for item in to_list(value))
    return False


def _pick(attribute: str, rows: pd.DataFrame, option: list[int], choice: RuleChoice) -> str:
    """The tuned rule's value within one option. If the rule would make a value no source gave, the option's first."""
    sub = rows.loc[option]
    value, _ = apply_rule(choice.rule, _candidates(sub), list(choice.priority))
    if value is not None and _is_source_value(attribute, value, [str(v) for v in sub["value"]]):
        return value
    return str(sub.iloc[0]["value"])


def read_answers(
    questions: list[Question],
    answers: dict[str, dict[str, Any]],
    rows: pd.DataFrame,
    choices: dict[str, RuleChoice],
) -> tuple[dict[int, float], dict[str, str | None]]:
    """Per row label the score Jev gave it, and per attribute the picked value (None: no usable answer)."""
    scores: dict[int, float] = {}
    picks: dict[str, str | None] = {}
    for q in questions:
        answer = answers.get(q.attribute)
        answer = answer if isinstance(answer, dict) else {}
        if q.kind == "noul":
            p = _prob(answer.get("noul"))
            scores.update({i: p or 0.0 for i in q.options[0]})
            picks[q.attribute] = (
                None if p is None else _pick(q.attribute, rows, q.options[0], choices[q.attribute])
            )
            continue
        given = answer.get("probabilities")
        given = given if isinstance(given, dict) else {}
        probs = [_prob(given.get(option_key(k))) for k in range(len(q.options))]
        for option, p in zip(q.options, probs, strict=True):
            scores.update({i: p or 0.0 for i in option})
        keys = [option_key(k) for k in range(len(q.options))]
        # A "none" answer is no pick: the value stays the most probable source value, and the probability Jev gave
        # "none" is already missing from that value's score, so it goes to review. If no source value got any
        # probability (left out or 0.0), there is no most probable one: the tuned rules' pick stays.
        if answer.get("choice") == NONE_OPTION and not any(probs):
            winner = None
        elif answer.get("choice") in keys:
            winner = keys.index(answer["choice"])
        elif any(p is not None for p in probs):
            winner = max(range(len(probs)), key=lambda k: (-1.0 if probs[k] is None else probs[k], -k))
        else:
            winner = None
        picks[q.attribute] = (
            None if winner is None else _pick(q.attribute, rows, q.options[winner], choices[q.attribute])
        )
    return scores, picks


@dataclass
class JevResult:
    scores: pd.Series  # one per candidate row; 0.0 for rows Jev did not score
    picks: dict[Key, str | None]
    answers: list[JevAnswer]
    sent: set[str] = field(default_factory=set)  # clusters Jev answered, new or from the cache
    none_judged: set[Key] = field(default_factory=set)  # values Jev gave no source value any probability


def score_with_jev(
    cands: pd.DataFrame,
    choices: dict[str, RuleChoice],
    client: JevClient,
    cluster_order: list[str],
    limit: int | None = None,
    workers: int = 4,
) -> JevResult:
    """Ask Jev about each cluster, in `cluster_order`. At most `limit` requests miss the cache; cached ones are read."""
    by_cluster = {str(cid): g for cid, g in cands.groupby("cluster_id", sort=False)}
    plans, new = [], 0
    for cid in cluster_order:
        rows = by_cluster.get(str(cid))
        if rows is None:
            continue
        questions = plan_questions(rows, choices)
        if not questions:
            continue
        request = build_request(client.model, rows, questions)
        if client.is_cached(request):
            plans.append((str(cid), rows, questions, request))
        elif limit is None or new < limit:
            plans.append((str(cid), rows, questions, request))
            new += 1
    log.info("jev: %d clusters to read (%d not yet answered), model %s", len(plans), new, client.model)
    answers = client.decide_many([p[3] for p in plans], workers=workers)
    score_map: dict[int, float] = {}
    picks: dict[Key, str | None] = {}
    none_judged: set[Key] = set()
    for (cid, rows, questions, _), answer in zip(plans, answers, strict=True):
        got, chosen = read_answers(questions, answer.answers, rows, choices)
        score_map.update(got)
        picks.update({(cid, attribute): value for attribute, value in chosen.items()})
        for attribute, value in chosen.items():  # a "none" answer with nothing for the source values
            given = answer.answers.get(attribute)
            if value is None and isinstance(given, dict) and given.get("choice") == NONE_OPTION:
                none_judged.add((cid, attribute))
    scores = pd.Series(0.0, index=cands.index, name="score")
    if score_map:
        scores.loc[list(score_map)] = list(score_map.values())
    return JevResult(scores, picks, answers, {p[0] for p in plans}, none_judged)


def clusters_fully_answered(decisions: dict[Key, FusionDecision], result: JevResult) -> set[str]:
    """Clusters where every value got a Jev pick, not the tuned rules' fallback."""
    missing = {cid for (cid, _), pick in result.picks.items() if pick is None}
    asked = {cid for cid, _ in decisions}
    return (result.sent & asked) - missing


def apply_picks(
    decisions: dict[Key, FusionDecision],
    cands: pd.DataFrame,
    result: JevResult,
    model_version: str,
    *,
    upload_clusters: set[str] | None = None,
    label_prefix: str = "jev",
    ms5_rules: bool = True,
) -> None:
    """Set each decision's value, confidence and scores from Jev's answers, in place. `cands` has its `score` column.

    With ms5_rules (the default), Jev's pick replaces the tuned rules' value only for JEV_PICK_ATTRIBUTES, and when
    Jev and the tuned rules disagree (or Jev gave no usable pick), the value's candidate scores are set to 0 in
    `cands`, so its confidence is 0 here and in the app, which recomputes it from candidates.csv. Without them (the
    MS4 behaviour, kept for comparison), Jev picks every value and its probability is always the confidence.
    `label_prefix` names the answering model in `method` (jev, or llm for a general LLM)."""
    # The scores, confidence and reason below repeat calibrated.apply_scores on purpose; keep them in step.
    weak = cands["weak"].astype(bool) if "weak" in cands.columns else pd.Series(False, index=cands.index)
    groups = {k: g for k, g in cands.assign(_weak=weak).groupby(["cluster_id", "attribute"])}
    label = f"{label_prefix}:" + model_version.split("/")[-1]
    for key, d in decisions.items():
        g = groups.get(key)
        if g is None:
            continue
        answered = key[0] in result.sent and result.picks.get(key) is not None
        rules_value = d.chosen_value
        agree = (
            answered and rules_value is not None and values_agree(d.attribute, result.picks[key], rules_value)
        )
        jev_picks = not ms5_rules or d.attribute in JEV_PICK_ATTRIBUTES
        if answered and (agree or jev_picks):
            if jev_picks:
                d.chosen_value = result.picks[key]
            d.method = label
        if ms5_rules and not agree:  # no Jev confidence for a value the two methods did not both choose
            cands.loc[g.index, "score"] = 0.0
            g = g.assign(score=0.0)
        agreeing = [
            s
            for s, v, w in zip(g["source"], g["value"], g["_weak"], strict=True)
            if not w and values_agree(d.attribute, v, d.chosen_value)
        ]
        d.supporting_sources = sorted(set(agreeing))
        conf = chosen_confidence(d.attribute, d.chosen_value, g["value"], g["score"], g["_weak"])
        d.confidence = None if pd.isna(conf) else round(float(conf), 4)
        d.confidence_type = "jev"
        d.model_version = model_version
        best: dict[str, float] = {}
        for v, s in zip(g["value"], g["score"], strict=True):
            best[norm_text(v)] = max(best.get(norm_text(v), 0.0), float(s))
        for view in d.candidates:
            view.score = best.get(norm_text(view.value))
        d.reason = explain(
            d.candidates,
            d.chosen_value,
            d.confidence,
            len(d.supporting_sources),
            len(set(g["source"])),
            int(g.loc[g["_weak"], "source"].nunique()),
            d.attribute,
        )
        if ms5_rules and answered and not agree and d.chosen_value is not None:
            d.reason = RULES_NO_VALUE if rules_value is None else DISAGREE
        if not answered and d.chosen_value is not None:
            if key[0] not in result.sent:
                d.reason = NOT_SENT
            else:
                d.reason = NONE_JUDGED if key in result.none_judged else NOT_ANSWERED
            if upload_clusters is not None and key[0] not in upload_clusters:
                d.reason = "This company has no uploaded record. The tuned rules chose its value."
