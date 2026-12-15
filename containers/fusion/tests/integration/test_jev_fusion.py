"""`fusion-run --method jev` against a fake Jev only: no live calls, no real key."""

import json
import logging
import os
import shutil
import socket
import threading
import time
from pathlib import Path

import jsonschema
import pandas as pd
import pytest

from fusion_engine import run_baseline
from fusion_engine.baseline import RuleChoice, fuse_all, group_candidates
from fusion_engine.config import ATTRIBUTES
from fusion_engine.decision import decide
from fusion_engine.jev_client import DEFAULT_RESPONSE_MODEL, JevBudgetExceeded, JevClient, request_key
from fusion_engine.jev_fusion import (
    DISAGREE,
    JEV_PICK_ATTRIBUTES,
    NONE_JUDGED,
    NONE_OPTION,
    NONE_TEXT,
    NOT_ANSWERED,
    RULES_NO_VALUE,
    SCORE_CAP,
    apply_picks,
    build_request,
    plan_questions,
    read_answers,
    score_with_jev,
)
from fusion_engine.scoring import values_agree

REPO = Path(__file__).resolve().parents[4]
SHARED = REPO / "docs" / "shared_formats"
FIXTURES = Path(__file__).parents[1] / "fixtures"
KEY = "fake-key-not-secret-0123456789"
MODEL = "typesafe/jev-1.13"
COLUMNS = [
    "cluster_id",
    "attribute",
    "record_id",
    "source",
    "value",
    "source_date",
    "match_probability",
    "raw_value",
    "industry_mapping",
    "weak",
]
FORBES, DBPEDIA, FULLCONTACT = (
    "http://www.forbes.com/companies/acme/",
    "http://dbpedia.org/resource/Acme",
    "fullcontact_9",
)


class FakeJev:
    """Answers each question from the request itself: the first option 0.9, the rest share 0.1, a noul 0.8."""

    def __init__(self, choice_p=0.9, noul_p=0.8, cost=0.0001, model=DEFAULT_RESPONSE_MODEL, mutate=None):
        self.choice_p, self.noul_p, self.cost, self.model, self.mutate = choice_p, noul_p, cost, model, mutate
        self.requests = []
        self._lock = threading.Lock()

    def __call__(self, url, body, headers, timeout):
        request = json.loads(body)
        with self._lock:
            self.requests.append(request)
        answers = {}
        for name, q in request["questions"].items():
            if q["type"] == "choice":
                keys = list(q["criteria"])
                rest = (1 - self.choice_p) / max(len(keys) - 1, 1)
                probs = {k: (self.choice_p if i == 0 else rest) for i, k in enumerate(keys)}
                answers[name] = {"choice": keys[0], "probabilities": probs}
            else:
                answers[name] = {"noul": self.noul_p}
        reply = {
            "model": self.model,
            "answers": answers,
            "usage": {"input_tokens": 50, "output_tokens": 4, "cost": self.cost},
        }
        if self.mutate:
            self.mutate(reply)
        return 200, {}, json.dumps(reply).encode()

    @property
    def calls(self) -> int:
        return len(self.requests)


@pytest.fixture(autouse=True)
def fake_world(monkeypatch):
    """No outside network, and a fake key in the environment, as the worker would set one."""
    real_connect, real_getaddrinfo = socket.socket.connect, socket.getaddrinfo

    def connect(self, address, *args, **kwargs):
        host = address[0] if isinstance(address, tuple) else address
        if self.family != socket.AF_UNIX and host not in ("127.0.0.1", "::1"):
            raise AssertionError(f"a test tried to reach {address!r}")
        return real_connect(self, address, *args, **kwargs)

    def getaddrinfo(host, *args, **kwargs):
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise AssertionError(f"a test tried to look up {host!r}")
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    for name in ("TM_JEV_BASE_URL", "TM_JEV_MODEL", "TM_JEV_RESPONSE_MODEL", "TM_JEV_CACHE_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)


# ---- hand-made candidate frames


def row(cid, attribute, record_id, source, value, weak=False, date=None):
    return {
        "cluster_id": cid,
        "attribute": attribute,
        "record_id": record_id,
        "source": source,
        "value": value,
        "source_date": date,
        "match_probability": None,
        "raw_value": value,
        "industry_mapping": "ambiguous" if weak else "exact",
        "weak": weak,
    }


def frame(rows) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=COLUMNS)


def choices(**rules) -> dict[str, RuleChoice]:
    return {a: RuleChoice(rules.get(a, "voting")) for a in ATTRIBUTES}


def client_for(tmp_path, transport, **kwargs) -> JevClient:
    return JevClient(tmp_path / "cache.jsonl", transport=transport, sleep=lambda s: None, **kwargs)


def run_on(cands, rules, tmp_path, transport=None, order=None, limit=None, **kwargs):
    """What run_baseline does after fusing: ask Jev, set the scores, apply the picks."""
    transport = transport or FakeJev()
    client = client_for(tmp_path, transport, **kwargs)
    decisions = fuse_all(group_candidates(cands), rules, "run")
    order = order or sorted(set(cands["cluster_id"]))
    result = score_with_jev(cands, rules, client, order, limit)
    cands["score"] = result.scores
    apply_picks(decisions, cands, result, client.expected_model)
    return decisions, result, transport


ACME = [
    row("c1", "name", FORBES, "forbes", "Acme Corp", date="2013-12-31"),
    row("c1", "name", DBPEDIA, "dbpedia", "Acme Corp", date="2014-04-30"),
    row("c1", "founded", DBPEDIA, "dbpedia", "1921-01-01", date="2014-04-30"),
    row("c1", "name", FULLCONTACT, "fullcontact", "Acme Corp", date="2014-06-01"),
    row("c1", "founded", FULLCONTACT, "fullcontact", "1925-01-01", date="2014-06-01"),
]


# ---- questions and requests


def test_request_never_contains_record_or_cluster_ids():
    cands = frame(ACME)
    text = json.dumps(build_request(MODEL, cands, plan_questions(cands, choices())))
    assert "forbes.com/companies" not in text and "dbpedia.org" not in text and "fullcontact_9" not in text
    assert '"c1"' not in text


def test_request_is_identical_whatever_the_row_order():
    cands = frame(ACME)
    shuffled = cands.sample(frac=1, random_state=1)
    one = build_request(MODEL, cands, plan_questions(cands, choices()))
    two = build_request(MODEL, shuffled, plan_questions(shuffled, choices()))
    assert request_key(one) == request_key(two)


def test_agreeing_values_form_one_option_and_get_a_noul():
    cands = frame(
        [
            row("c1", "founded", "a", "forbes", "1921-01-01"),
            row("c1", "founded", "b", "dbpedia", "1921-05-01"),
        ]
    )
    (q,) = plan_questions(cands, choices())
    assert q.kind == "noul" and len(q.options) == 1 and q.values == ["1921-01-01"]


def test_different_values_get_a_choice_with_one_option_each():
    (q,) = plan_questions(
        frame(
            [
                row("c1", "founded", "a", "forbes", "1921-01-01"),
                row("c1", "founded", "b", "dbpedia", "1925-01-01"),
            ]
        ),
        choices(),
    )
    assert q.kind == "choice" and len(q.options) == 2


def test_the_example_request_is_what_the_code_builds():
    cands = frame(ACME)
    request = build_request(MODEL, cands, plan_questions(cands, choices()))
    assert request == json.loads((SHARED / "jev" / "decision_request.example.json").read_text())
    assert sorted(q["type"] for q in request["questions"].values()) == ["choice", "noul"]


def test_more_than_ten_options_keeps_the_ten_best_supported():
    rows = [row("c1", "name", f"r{i}", f"s{i}", f"Company {chr(65 + i)} Ltd") for i in range(11)]
    rows += [row("c1", "name", "x1", "s20", "Zeta Holdings"), row("c1", "name", "x2", "s21", "Zeta Holdings")]
    (q,) = plan_questions(frame(rows), choices())
    assert q.kind == "choice" and len(q.options) == 10 and "Zeta Holdings" in q.values
    assert sorted(len(option) for option in q.options) == [1] * 9 + [2]  # the earliest singles are kept


def test_dropped_options_score_zero(tmp_path):
    rows = [row("c1", "name", f"r{i}", f"s{i}", f"Company {chr(65 + i)} Ltd") for i in range(11)]
    rows += [row("c1", "name", "x1", "s20", "Zeta Holdings"), row("c1", "name", "x2", "s21", "Zeta Holdings")]
    cands = frame(rows)
    kept = {i for option in plan_questions(cands, choices())[0].options for i in option}
    _, result, _ = run_on(cands, choices(), tmp_path)
    assert all(result.scores[i] > 0 for i in kept) and all(
        result.scores[i] == 0 for i in set(cands.index) - kept
    )


def test_keypeople_asks_one_noul_on_the_rules_value():
    cands = frame(
        [
            row("c1", "keypeople", "a", "forbes", '["Ann Lee"]'),
            row("c1", "keypeople", "b", "dbpedia", '["Bob Ray"]'),
        ]
    )
    (q,) = plan_questions(cands, choices(keypeople="union"))
    assert q.kind == "noul" and json.loads(q.values[0]) == ["Ann Lee", "Bob Ray"]
    assert "key people" in build_request(MODEL, cands, [q])["questions"]["keypeople"]["instructions"]


# ---- answers, picks and scores


def founded_cands(extra=()):
    return frame(
        [
            row("c1", "founded", "a", "forbes", "1921-01-01"),
            row("c1", "founded", "b", "dbpedia", "1925-01-01"),
            row("c1", "founded", "c", "fullcontact", "1925-06-01"),
            *extra,
        ]
    )


def test_pick_is_a_value_of_the_winning_option_and_scores_are_its_probabilities():
    cands = founded_cands()
    (q,) = plan_questions(cands, choices())
    answer = {"founded": {"choice": "b", "probabilities": {"a": 0.1, "b": 0.9}}}
    scores, picks = read_answers([q], answer, cands, choices())
    assert picks["founded"] in {"1925-01-01", "1925-06-01"}
    assert [scores[i] for i in q.options[0]] == [0.1] and {scores[i] for i in q.options[1]} == {0.9}


def test_a_choice_without_a_valid_key_falls_back_to_the_highest_probability():
    cands = founded_cands()
    (q,) = plan_questions(cands, choices())
    _, picks = read_answers(
        [q], {"founded": {"choice": "zz", "probabilities": {"a": 0.2, "b": 0.7}}}, cands, choices()
    )
    assert picks["founded"] in {"1925-01-01", "1925-06-01"}


def test_the_task_says_values_are_judged_as_of_2016_and_names_without_legal_suffixes():
    cands = frame(ACME)
    request = build_request(MODEL, cands, plan_questions(cands, choices()))
    assert "as of about 2016" in request["state"]["task"]
    assert "without legal suffixes" in request["questions"]["name"]["instructions"]
    assert "legal name" not in json.dumps(request)


def test_only_a_choice_question_offers_none():
    cands = frame(ACME)
    questions = build_request(MODEL, cands, plan_questions(cands, choices()))["questions"]
    assert questions["founded"]["type"] == "choice"
    assert list(questions["founded"]["criteria"]) == ["a", "b", NONE_OPTION]
    assert questions["founded"]["criteria"][NONE_OPTION] == NONE_TEXT
    assert questions["name"]["type"] == "noul" and NONE_OPTION not in questions["name"]["criteria"]


def test_when_jev_says_none_the_pick_is_the_most_probable_source_value_with_its_low_score():
    cands = founded_cands()
    (q,) = plan_questions(cands, choices())
    answer = {"founded": {"choice": NONE_OPTION, "probabilities": {"a": 0.1, "b": 0.3, NONE_OPTION: 0.6}}}
    scores, picks = read_answers([q], answer, cands, choices())
    assert picks["founded"] in {"1925-01-01", "1925-06-01"}
    assert {scores[i] for i in q.options[1]} == {0.3} and [scores[i] for i in q.options[0]] == [0.1]
    assert decide(0.3, picks["founded"], 0.5) == "review"


@pytest.mark.parametrize(
    "probabilities",
    [{NONE_OPTION: 1.0}, {"a": 0.0, "b": 0.0, NONE_OPTION: 1.0}],
    ids=["values-left-out", "values-at-zero"],
)
def test_none_never_becomes_a_value_even_when_it_is_all_jev_gives(tmp_path, probabilities):
    def only_none(reply):
        reply["answers"]["founded"] = {"choice": NONE_OPTION, "probabilities": probabilities}

    cands = founded_cands()
    decisions, _, _ = run_on(cands, choices(), tmp_path, transport=FakeJev(mutate=only_none))
    d = decisions[("c1", "founded")]
    assert d.chosen_value in set(cands["value"]) and d.chosen_value != NONE_OPTION
    assert d.confidence == 0.0 and decide(d.confidence, d.chosen_value, 0.0) != "accept"
    assert d.reason == NONE_JUDGED  # Jev did answer: no source value is correct
    assert d.method.startswith("rule:")  # the tuned rules' pick, not an option Jev gave nothing


def test_an_unusable_answer_is_not_reported_as_a_none_judgement(tmp_path):
    def spoil(reply):
        reply["answers"]["founded"] = {"choice": "q", "probabilities": {"a": "high"}}

    decisions, result, _ = run_on(founded_cands(), choices(), tmp_path, transport=FakeJev(mutate=spoil))
    assert decisions[("c1", "founded")].reason == NOT_ANSWERED and not result.none_judged


@pytest.mark.parametrize("rule", ["average", "median"])
def test_pick_is_a_source_value_even_when_the_rule_would_make_a_new_number(rule):
    cands = frame([row("c1", "assets", "a", "forbes", "100"), row("c1", "assets", "b", "dbpedia", "101")])
    (q,) = plan_questions(cands, choices(assets=rule))
    assert q.kind == "noul"
    _, picks = read_answers([q], {"assets": {"noul": 0.8}}, cands, choices(assets=rule))
    assert picks["assets"] in {"100", "101"}


def test_scores_never_reach_the_apps_accept_nothing_value(tmp_path):
    cands = founded_cands([row("c1", "name", "a", "forbes", "Acme Corp")])
    decisions, result, _ = run_on(cands, choices(), tmp_path, transport=FakeJev(choice_p=1.0, noul_p=1.0))
    assert result.scores.max() == SCORE_CAP < 1.0
    assert max(d.confidence for d in decisions.values()) < 1.0
    assert all(decide(d.confidence, d.chosen_value, 1.0) != "accept" for d in decisions.values())


def test_confidence_is_what_the_api_will_show(tmp_path):
    cands = founded_cands()
    decisions, _, _ = run_on(cands, choices(), tmp_path)
    d = decisions[("c1", "founded")]
    agreeing = [values_agree("founded", v, d.chosen_value) for v in cands["value"]]
    assert d.confidence == cands.loc[agreeing, "score"].max() == 0.9
    assert d.confidence_type == "jev" and d.method == "jev:" + DEFAULT_RESPONSE_MODEL.split("/")[-1]
    assert d.model_version == DEFAULT_RESPONSE_MODEL and all(v.score is not None for v in d.candidates)


def test_weak_only_winner_gets_zero_confidence_and_is_never_accepted(tmp_path):
    cands = frame(
        [
            row("c1", "industry", "a", "forbes", "Banks", weak=True),
            row("c1", "industry", "b", "dbpedia", "Banks", weak=True),
        ]
    )
    decisions, _, _ = run_on(cands, choices(industry="favour_sources"), tmp_path)
    d = decisions[("c1", "industry")]
    assert (
        d.chosen_value == "Banks"
        and d.confidence == 0.0
        and decide(d.confidence, d.chosen_value, 0.0001) == "review"
    )


def prefer(attribute, value, p=0.9):
    """Wraps a FakeJev so that Jev chooses the option showing `value`, with probability p."""

    def transport_for(fake):
        real = fake.__call__

        def call(url, body, headers, timeout):
            status, h, raw = real(url, body, headers, timeout)
            request, reply = json.loads(body), json.loads(raw)
            criteria = request["questions"][attribute]["criteria"]
            key = next(k for k, v in criteria.items() if v == value)
            rest = (1 - p) / (len(criteria) - 1)
            reply["answers"][attribute] = {
                "choice": key,
                "probabilities": {k: (p if k == key else rest) for k in criteria},
            }
            return status, h, json.dumps(reply).encode()

        return call

    return transport_for


def name_cands():
    return frame(
        [
            row("c1", "name", "a", "forbes", "Acme"),
            row("c1", "name", "b", "dbpedia", "Acme"),
            row("c1", "name", "c", "fullcontact", "Acme Holdings"),
        ]
    )


def test_jev_picks_only_where_it_beat_the_rules_on_validation():
    assert JEV_PICK_ATTRIBUTES == {"city", "founded", "industry"}


def test_when_jev_and_the_rules_agree_the_confidence_is_jevs(tmp_path):
    cands = founded_cands()
    rules_value = fuse_all(group_candidates(cands), choices(), "run")[("c1", "founded")].chosen_value
    transport = prefer("founded", rules_value)(FakeJev())
    decisions, _, _ = run_on(cands, choices(), tmp_path, transport=transport)
    d = decisions[("c1", "founded")]
    assert values_agree("founded", d.chosen_value, rules_value) and d.confidence == 0.9
    assert d.method.startswith("jev:") and d.reason != DISAGREE


def test_when_jev_disagrees_on_a_jev_attribute_its_value_is_kept_with_confidence_zero(tmp_path):
    cands = founded_cands()
    rules_value = fuse_all(group_candidates(cands), choices(), "run")[("c1", "founded")].chosen_value
    other = next(v for v in cands["value"] if not values_agree("founded", v, rules_value))
    transport = prefer("founded", other)(FakeJev())
    decisions, _, _ = run_on(cands, choices(), tmp_path, transport=transport)
    d = decisions[("c1", "founded")]
    assert d.chosen_value == other and d.method.startswith("jev:")
    assert d.confidence == 0.0 and d.reason == DISAGREE
    assert decide(d.confidence, d.chosen_value, 0.0001) == "review"
    # the app recomputes the confidence from candidates.csv: it must also be 0 there
    assert (cands["score"] == 0.0).all() and all(v.score == 0.0 for v in d.candidates)


def test_when_jev_disagrees_on_a_name_the_rules_value_stays_with_confidence_zero(tmp_path):
    cands = name_cands()
    rules_value = fuse_all(group_candidates(cands), choices(), "run")[("c1", "name")].chosen_value
    assert rules_value == "Acme"
    transport = prefer("name", "Acme Holdings")(FakeJev())
    decisions, result, _ = run_on(cands, choices(), tmp_path, transport=transport)
    d = decisions[("c1", "name")]
    assert result.picks[("c1", "name")] == "Acme Holdings"  # Jev's answer is kept in the result
    assert d.chosen_value == "Acme" and d.method.startswith("rule:")
    assert d.confidence == 0.0 and d.reason == DISAGREE


def test_raw_mode_keeps_the_ms4_behaviour_for_comparison(tmp_path):
    cands = name_cands()
    rules = choices()
    client = client_for(tmp_path, prefer("name", "Acme Holdings")(FakeJev()))
    decisions = fuse_all(group_candidates(cands), rules, "run")
    result = score_with_jev(cands, rules, client, ["c1"])
    cands["score"] = result.scores
    apply_picks(decisions, cands, result, client.expected_model, ms5_rules=False, label_prefix="llm")
    d = decisions[("c1", "name")]
    assert d.chosen_value == "Acme Holdings" and d.confidence == 0.9 and d.reason != DISAGREE
    assert d.method == "llm:" + DEFAULT_RESPONSE_MODEL.split("/")[-1]


def test_when_the_rules_gave_no_value_the_reason_says_so(tmp_path):
    cands = founded_cands()
    rules = choices()
    client = client_for(tmp_path, FakeJev())
    decisions = fuse_all(group_candidates(cands), rules, "run")
    decisions[("c1", "founded")].chosen_value = None  # the tuned rules made no pick
    result = score_with_jev(cands, rules, client, ["c1"])
    cands["score"] = result.scores
    apply_picks(decisions, cands, result, client.expected_model)
    d = decisions[("c1", "founded")]
    assert d.chosen_value == result.picks[("c1", "founded")] and d.confidence == 0.0
    assert d.reason == RULES_NO_VALUE


def test_a_disagreement_in_one_attribute_leaves_the_others_scores_alone(tmp_path):
    cands = founded_cands(
        [row("c1", "name", "a", "forbes", "Acme"), row("c1", "name", "b", "dbpedia", "Acme")]
    )
    rules_value = fuse_all(group_candidates(cands), choices(), "run")[("c1", "founded")].chosen_value
    founded = cands.loc[cands["attribute"] == "founded", "value"]
    other = next(v for v in founded if not values_agree("founded", v, rules_value))
    transport = prefer("founded", other)(FakeJev(noul_p=0.8))
    decisions, _, _ = run_on(cands, choices(), tmp_path, transport=transport)
    assert decisions[("c1", "founded")].confidence == 0.0
    assert decisions[("c1", "name")].confidence == 0.8
    assert (cands.loc[cands["attribute"] == "name", "score"] == 0.8).all()


def test_an_answer_that_is_not_usable_keeps_the_tuned_pick_with_confidence_zero(tmp_path):
    def spoil(reply):
        reply["answers"]["founded"] = {"choice": "q", "probabilities": {"a": "high"}}

    cands = founded_cands()
    decisions, result, _ = run_on(cands, choices(), tmp_path, transport=FakeJev(mutate=spoil))
    d = decisions[("c1", "founded")]
    assert result.picks[("c1", "founded")] is None and d.confidence == 0.0 and d.reason == NOT_ANSWERED
    assert d.method.startswith("rule:") and d.chosen_value in set(cands["value"])


def test_limit_sends_the_first_clusters_only_and_cached_ones_are_always_read(tmp_path):
    def two():
        return frame([row("c1", "name", "a", "forbes", "Acme"), row("c2", "name", "b", "forbes", "Bolt")])

    decisions, result, fake = run_on(two(), choices(), tmp_path, order=["c2", "c1"], limit=1)
    assert result.sent == {"c2"} and fake.calls == 1
    assert decisions[("c1", "name")].confidence == 0.0 and "--limit" in decisions[("c1", "name")].reason
    assert decisions[("c2", "name")].confidence == 0.8
    _, result, _ = run_on(two(), choices(), tmp_path, transport=fake, order=["c2", "c1"], limit=1)
    assert result.sent == {"c1", "c2"} and fake.calls == 2  # c2 came from the cache, c1 was sent


def test_estimate_over_the_cap_raises_before_sending(tmp_path):
    fake = FakeJev()
    with pytest.raises(JevBudgetExceeded, match="nothing was sent"):
        run_on(frame(ACME), choices(), tmp_path, transport=fake, max_usd=0.0)
    assert fake.calls == 0


# ---- the command


COMMON = [
    "--split",
    "none",
    "--clusters",
    "pipeline",
    "--normalized-dir",
    str(FIXTURES / "normalized"),
    "--membership",
    str(FIXTURES / "membership.csv"),
    "--pairs",
    str(FIXTURES / "pairs.csv"),
    "--bench",
    "no-bench",
    "--n-boot",
    "20",
]


def jev_args(
    tmp_path, *extra, run_id="20261129-1200_jev_none_pipeline", from_run=FIXTURES / "validation_run"
):
    return [
        "--method",
        "jev",
        *COMMON,
        "--from-run",
        str(from_run),
        "--out-root",
        str(tmp_path / "runs"),
        "--run-id",
        run_id,
        "--jev-cache",
        str(tmp_path / "jev" / "cache.jsonl"),
        *extra,
    ]


def run_jev(tmp_path, fake, *extra, **kwargs) -> Path:
    return run_baseline.main(jev_args(tmp_path, *extra, **kwargs), jev_transport=fake)


@pytest.fixture
def jev_run(tmp_path):
    fake = FakeJev()
    return run_jev(tmp_path, fake), fake


def decisions_of(out):
    return [json.loads(line) for line in (out / "fusion_decisions.jsonl").read_text().splitlines()]


def test_split_none_with_a_tuned_from_run_writes_the_api_run_files(jev_run):
    out, _ = jev_run
    for name in (
        "fused.csv",
        "candidates.csv",
        "membership.csv",
        "run.json",
        "fusion_decisions.jsonl",
        "tuned_rules.json",
    ):
        assert (out / name).is_file()
    cands = pd.read_csv(out / "candidates.csv")
    assert {"cluster_id", "attribute", "record_id", "source", "value", "score"} <= set(cands.columns)
    assert cands["score"].between(0, 1).all() and cands["score"].max() < 1.0
    assert list(pd.read_csv(out / "fused.csv").columns) == ["_id", *ATTRIBUTES]


def test_run_json_has_threshold_null_and_the_jev_block(jev_run):
    out, fake = jev_run
    info = json.loads((out / "run.json").read_text())
    assert "threshold" in info and info["threshold"] is None
    assert info["model_version"] == DEFAULT_RESPONSE_MODEL and "jev" in info["method"]
    assert {"model", "requests", "cached", "cost_usd", "latency_p50_s", "latency_p95_s"} <= set(info["jev"])
    assert info["jev"]["requests"] == fake.calls == 2 and info["jev"]["cached"] == 0
    metrics = json.loads((out / "metrics.json").read_text())
    assert metrics["jev"] == info["jev"] and metrics["decision_threshold"]["threshold"] is None
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["params"]["jev_model"] == MODEL and manifest["params"]["jev_cache_sha256"]
    assert KEY not in json.dumps([info, metrics, manifest])


def test_decisions_match_the_schema_say_jev_and_accept_nothing(jev_run):
    out, _ = jev_run
    schema = json.loads((SHARED / "fusion_decision.schema.json").read_text())
    decisions = decisions_of(out)
    assert decisions
    for d in decisions:
        jsonschema.validate(d, schema)
        assert d["confidence_type"] == "jev" and d["threshold"] is None
        assert d["method"] == "jev:jev-1.13-20260917" and d["decision"] in ("review", "unresolved")
    assert json.loads((out / "metrics.json").read_text())["app_view"]["auto_accepted"] == 0


def test_every_fused_value_is_a_value_a_source_gave(jev_run):
    out, _ = jev_run
    cands = pd.read_csv(out / "candidates.csv", dtype=str, keep_default_na=False)
    fused = pd.read_csv(out / "fused.csv", dtype=str, keep_default_na=False)
    given = cands.groupby(["cluster_id", "attribute"])["fusion_value"].agg(set)
    checked = 0
    for r in fused.to_dict("records"):
        for attribute in ATTRIBUTES:
            value = r[attribute]
            if not value:
                continue
            if attribute == "keypeople":  # the union of the sources' lists
                assert set(json.loads(value)) <= {
                    n for v in given[(r["_id"], attribute)] for n in json.loads(v)
                }
            else:
                assert value in given[(r["_id"], attribute)], (r["_id"], attribute, value)
            checked += 1
    assert checked >= 10


def test_a_rerun_with_the_same_cache_makes_no_calls(tmp_path):
    fake = FakeJev()
    run_jev(tmp_path, fake, run_id="20261129-1200_jev_none_pipeline")
    calls = fake.calls
    out = run_jev(tmp_path, fake, run_id="20261129-1201_jev_none_pipeline")
    assert fake.calls == calls
    info = json.loads((out / "run.json").read_text())["jev"]
    assert info["cached"] == info["requests"] and info["spent_usd"] == 0.0


def test_limit_makes_a_trial_that_sends_only_that_many_requests(tmp_path):
    fake = FakeJev()
    out = run_jev(tmp_path, fake, "--limit", "1")
    assert fake.calls == 1 and json.loads((out / "run.json").read_text())["jev"]["clusters_sent"] == 1
    assert {d["confidence"] for d in decisions_of(out) if "--limit" in d["reason"]} == {0.0}


def test_upload_scope_scores_all_members_of_matched_and_unmatched_companies(tmp_path):
    normalized = tmp_path / "normalized"
    shutil.copytree(FIXTURES / "normalized", normalized)
    (normalized / "my_list.csv").write_text(
        "record_id,source,name\nmy_list:1,my_list,Acme Ltd\nmy_list:2,my_list,New Ltd\n"
    )
    membership = tmp_path / "membership.csv"
    membership.write_text(
        (FIXTURES / "membership.csv").read_text().rstrip()
        + "\nmy_list:1,my_list,c_acme\nmy_list:2,my_list,c_new\n"
    )
    fake = FakeJev()
    out = run_jev(
        tmp_path,
        fake,
        "--normalized-dir",
        str(normalized),
        "--membership",
        str(membership),
        "--added-source",
        "my_list",
        "--jev-upload-only",
    )
    info = json.loads((out / "run.json").read_text())
    assert info["threshold"] is None and info["jev"]["scope"] == "upload"
    assert info["jev"]["clusters_sent"] == info["jev"]["upload_clusters"] == fake.calls == 2
    sources = [{r["source"] for r in request["state"]["records"]} for request in fake.requests]
    assert {"my_list"} in sources and {"my_list", "forbes", "dbpedia", "fullcontact"} in sources
    decisions = [d for d in decisions_of(out) if d["cluster_id"] == "c_vw" and d["chosen_value"]]
    assert decisions and all("no uploaded record" in d["reason"] and d["confidence"] == 0 for d in decisions)


def stopped(tmp_path, capsys, fake, *extra) -> tuple[int, str]:
    with pytest.raises(SystemExit) as stop:
        run_baseline.cli(jev_args(tmp_path, *extra), jev_transport=fake)
    assert not (tmp_path / "runs" / "20261129-1200_jev_none_pipeline").exists()  # no half-written run
    return stop.value.code, capsys.readouterr().err


def test_a_missing_key_exits_4_before_any_call(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("OPENROUTER_API_KEY")
    fake = FakeJev()
    code, err = stopped(tmp_path, capsys, fake)
    assert code == 4 and "OPENROUTER_API_KEY is not set" in err and fake.calls == 0


def test_a_spent_budget_exits_3_and_keeps_the_answers(tmp_path, capsys):
    fake = FakeJev(cost=2.0)
    code, err = stopped(tmp_path, capsys, fake, "--jev-max-usd", "0.5", "--jev-workers", "1")
    assert code == 3 and "cap" in err and KEY not in err and fake.calls == 1
    assert len((tmp_path / "jev" / "cache.jsonl").read_text().splitlines()) == 1


def test_a_provider_that_keeps_failing_exits_5(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    code, err = stopped(tmp_path, capsys, lambda *a: (503, {}, b""))
    assert code == 5 and "did not answer" in err and KEY not in err


@pytest.mark.parametrize(
    "argv",
    [
        ["--method", "jev", "--split", "none", "--clusters", "pipeline"],
        ["--method", "jev", "--split", "test", "--from-run", "x"],  # the test split needs --final
        ["--method", "tuned", "--limit", "5", "--split", "validation"],
        ["--method", "tuned", "--jev-max-usd", "1", "--split", "validation"],
        ["--method", "jev", "--model", "m", "--from-run", "x"],
        [
            "--method",
            "jev",
            "--split",
            "none",
            "--clusters",
            "pipeline",
            "--from-run",
            "x",
            "--jev-upload-only",
        ],
        ["--method", "jev", "--from-run", "x", "--added-source", "s", "--jev-upload-only"],
    ],
)
def test_invalid_jev_combinations_are_refused(argv):
    with pytest.raises(SystemExit) as stop:
        run_baseline.parse_args(argv)
    assert stop.value.code == 2


def test_a_naive_run_cannot_supply_the_rules(tmp_path):
    prior = tmp_path / "prior"
    shutil.copytree(FIXTURES / "validation_run", prior)
    metrics = json.loads((prior / "metrics.json").read_text())
    (prior / "metrics.json").write_text(json.dumps({**metrics, "method": "naive"}))
    with pytest.raises(SystemExit, match="validation run of method tuned, calibrated or jev"):
        run_jev(tmp_path, FakeJev(), from_run=prior)


def test_older_methods_write_what_they_always_did(tmp_path):
    out = run_baseline.main(
        [
            "--method",
            "tuned",
            *COMMON,
            "--from-run",
            str(FIXTURES / "validation_run"),
            "--out-root",
            str(tmp_path),
            "--run-id",
            "20261129-1200_tuned_none_pipeline",
        ]
    )
    info = json.loads((out / "run.json").read_text())
    assert "jev" not in info and info["threshold"] == 0.75 and "model_version" not in info
    cands = pd.read_csv(out / "candidates.csv")
    assert "score" not in cands.columns and list(cands.columns)[-1] == "fusion_value"
    assert {d["confidence_type"] for d in decisions_of(out)} == {"agreement"}
    assert not (tmp_path / "jev").exists()


def test_logs_never_hold_the_key(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    out = run_jev(tmp_path, FakeJev())
    assert KEY not in caplog.text and KEY not in (out / "run.log").read_text()


def test_the_question_text_quotes_the_value_as_json_not_python():
    cands = frame([row("c1", "name", "a", "forbes", 'Acme "Best" Co')])
    (q,) = plan_questions(cands, choices())
    text = build_request(MODEL, cands, [q])["questions"]["name"]["instructions"]
    assert (
        text
        == 'Is "Acme \\"Best\\" Co" the company\'s name (without legal suffixes such as Inc, Ltd, AG or PLC)?'
    )
    simple = frame([row("c1", "name", "a", "forbes", "Acme Corp")])
    assert (
        'Is "Acme Corp" the company'
        in build_request(MODEL, simple, plan_questions(simple, choices()))["questions"]["name"][
            "instructions"
        ]
    )


def test_a_cache_that_cannot_be_written_exits_5_with_few_calls_and_no_run_folder(tmp_path, capsys):
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o500)
    if os.access(locked, os.W_OK):
        locked.chmod(0o700)
        pytest.skip("this user can write to a read-only folder")
    fake = FakeJev()
    try:
        argv = jev_args(tmp_path, "--jev-workers", "3")
        argv[argv.index("--jev-cache") + 1] = str(locked / "sub" / "cache.jsonl")
        with pytest.raises(SystemExit) as stop:
            run_baseline.cli(argv, jev_transport=fake)
    finally:
        locked.chmod(0o700)
    err = capsys.readouterr().err
    assert stop.value.code == 5 and "cannot write the Jev cache" in err and KEY not in err
    assert fake.calls == 0 and not (tmp_path / "runs" / "20261129-1200_jev_none_pipeline").exists()


def test_a_cache_file_that_cannot_be_read_exits_5_and_leaves_no_run_folder(tmp_path, capsys):
    cache = tmp_path / "jev" / "cache.jsonl"
    cache.parent.mkdir()
    cache.write_text("")
    cache.chmod(0)
    try:
        if os.access(cache, os.R_OK):
            pytest.skip("this user can read any file")
        with pytest.raises(SystemExit) as stop:
            run_baseline.cli(jev_args(tmp_path), jev_transport=FakeJev())
    finally:
        cache.chmod(0o600)
    assert stop.value.code == 5 and "cannot read the Jev cache" in capsys.readouterr().err
    assert not (tmp_path / "runs" / "20261129-1200_jev_none_pipeline").exists()


BENCH = REPO / "data" / "raw" / "madi"


def gold_args(tmp_path, run_id, *extra, membership=None):
    if not (BENCH / "use cases").is_dir():
        pytest.fail(f"benchmark inputs not found at {BENCH}")
    clusters = ["--clusters", "gold"]
    if membership is not None:
        clusters = ["--clusters", "pipeline", "--membership", str(membership)]
    return [
        *("--method", "jev", "--split", "validation", "--bench", str(BENCH)),
        *clusters,
        *(
            "--normalized-dir",
            str(REPO / "data" / "normalized"),
            "--from-run",
            str(FIXTURES / "validation_run"),
        ),
        *("--out-root", str(tmp_path / "runs"), "--run-id", run_id, "--n-boot", "20"),
        *("--jev-cache", str(tmp_path / "jev" / "cache.jsonl"), *extra),
    ]


def test_pipeline_trial_asks_about_graded_clusters_first(tmp_path):
    membership = tmp_path / "membership.csv"
    membership.write_text(
        "record_id,source,cluster_id\n"
        "http://www.forbes.com/companies/icbc/,forbes,c00000\n"
        "http://www.forbes.com/companies/deutsche-telekom/,forbes,c00001\n"
        "http://www.forbes.com/companies/industrial-alliance-insurance/,forbes,c00002\n"
    )
    fake = FakeJev()
    out = run_baseline.main(
        gold_args(tmp_path, "jev-validation-pipeline", "--limit", "1", membership=membership),
        jev_transport=fake,
    )
    jev = json.loads((out / "metrics.json").read_text())["jev"]
    assert jev["graded_clusters"] == 2
    assert fake.calls == jev["clusters_sent"] == 1
    assert jev["graded_clusters_sent"] == jev["graded_clusters_answered"] == 1
    answered_clusters = {
        d["cluster_id"] for d in decisions_of(out) if d["confidence_type"] == "jev" and d["confidence"] > 0
    }
    assert answered_clusters == {"c00001"}


def test_a_gold_trial_run_says_how_many_graded_companies_got_a_jev_pick(tmp_path):
    fake = FakeJev()
    out = run_baseline.main(
        gold_args(tmp_path, "20261129-1200_jev_validation_gold", "--limit", "5"), jev_transport=fake
    )
    info = json.loads((out / "run.json").read_text())
    jev = info["jev"]
    assert fake.calls == jev["clusters_sent"] == 5
    assert jev["graded_clusters_sent"] == jev["graded_clusters_answered"] == 5 and jev["graded_clusters"] > 5
    assert (
        f"Only 5 of {jev['graded_clusters']} graded companies got a Jev pick for every value"
        in info["description"]
    )
    assert "mix Jev picks and tuned picks" in info["description"]
    assert json.loads((out / "metrics.json").read_text())["jev"] == jev
    assert info["threshold"] is None


def jev_validation_run(tmp_path, threshold):
    """A Jev validation run whose 5% threshold is set to `threshold`, as the test split will read it."""
    args = gold_args(tmp_path, "20261212-1200_jev_validation_gold", "--limit", "5")
    out = run_baseline.main(args, jev_transport=FakeJev())
    metrics = json.loads((out / "metrics.json").read_text())
    for t in metrics["thresholds"]["ucb"]:
        t["threshold"] = threshold if t["tolerance"] == 0.05 else None
    (out / "metrics.json").write_text(json.dumps(metrics))
    return out


def final_test_args(tmp_path, from_run, run_id):
    args = gold_args(tmp_path, run_id, "--limit", "5", "--final", "--tolerance", "0.05")
    args[args.index("validation")] = "test"
    args[args.index(str(FIXTURES / "validation_run"))] = str(from_run)
    return args


def test_the_test_split_uses_the_threshold_frozen_on_the_jev_validation_run(tmp_path):
    prior = jev_validation_run(tmp_path, 0.85)
    fake = FakeJev()
    out = run_baseline.main(
        final_test_args(tmp_path, prior, "20261212-1300_jev_test_gold"), jev_transport=fake
    )
    info = json.loads((out / "run.json").read_text())
    metrics = json.loads((out / "metrics.json").read_text())
    cells = pd.read_csv(out / "cells.csv")
    assert info["threshold"] == 0.85 and metrics["split"] == "test" and fake.calls == 5
    frozen = metrics["test_at_validation_threshold"]
    assert frozen["accepted"] == int((cells["confidence"].fillna(-1) >= 0.85).sum())
    assert set(cells.loc[cells["confidence"].fillna(-1) >= 0.85, "decision"]) <= {"accept"}


def test_the_test_split_refuses_rules_from_a_run_that_is_not_jev(tmp_path):
    with pytest.raises(SystemExit, match="Jev validation run"):
        run_baseline.main(final_test_args(tmp_path, FIXTURES / "validation_run", "20261212-1300_jev_test"))


def test_the_test_split_refuses_a_jev_run_made_before_ms5(tmp_path):
    prior = jev_validation_run(tmp_path, 0.85)
    metrics = json.loads((prior / "metrics.json").read_text())
    del metrics["jev"]["raw"]  # MS4 runs did not record it: their thresholds used the MS4 confidence
    (prior / "metrics.json").write_text(json.dumps(metrics))
    with pytest.raises(SystemExit, match="same --jev-raw"):
        run_baseline.main(final_test_args(tmp_path, prior, "20261213-1300_jev_test"), jev_transport=FakeJev())


def test_the_test_split_refuses_a_threshold_frozen_with_the_other_rules(tmp_path):
    prior = jev_validation_run(tmp_path, 0.85)  # made with the MS5 rules
    args = [*final_test_args(tmp_path, prior, "20261213-1300_jev_test"), "--jev-raw"]
    with pytest.raises(SystemExit, match="same --jev-raw"):
        run_baseline.main(args, jev_transport=FakeJev())


def test_a_gold_run_that_asked_about_every_graded_company_needs_no_such_warning(tmp_path):
    fake = FakeJev()
    out = run_baseline.main(
        gold_args(tmp_path, "20261129-1201_jev_validation_gold", "--limit", "100000"), jev_transport=fake
    )
    info = json.loads((out / "run.json").read_text())
    jev = info["jev"]
    assert jev["graded_clusters_sent"] == jev["graded_clusters_answered"] == jev["graded_clusters"] > 5
    assert "mix Jev picks" not in info["description"]


def test_graded_companies_sent_to_jev_but_not_fully_answered_are_counted_apart(tmp_path):
    def spoil(reply):
        reply["answers"]["name"] = {}  # no usable answer for one value of every company

    fake = FakeJev(mutate=spoil)
    out = run_baseline.main(
        gold_args(tmp_path, "20261129-1202_jev_validation_gold", "--limit", "100000"), jev_transport=fake
    )
    info = json.loads((out / "run.json").read_text())
    jev = info["jev"]
    assert jev["graded_clusters_sent"] == jev["graded_clusters"] > 5 and jev["graded_clusters_answered"] == 0
    assert (
        f"Only 0 of {jev['graded_clusters']} graded companies got a Jev pick for every value"
        in info["description"]
    )
    assert "mix Jev picks and tuned picks" in info["description"]


def test_a_key_with_a_line_break_in_it_exits_4_with_no_call_and_never_prints_it(
    tmp_path, monkeypatch, capsys, caplog
):
    caplog.set_level(logging.DEBUG)
    bad = "fake-key-not-secret\nX-Injected: 1"
    monkeypatch.setenv("OPENROUTER_API_KEY", bad)
    fake = FakeJev()
    with pytest.raises(SystemExit) as stop:
        run_baseline.cli(jev_args(tmp_path), jev_transport=fake)
    err = capsys.readouterr().err
    assert stop.value.code == 4 and "has spaces or control characters" in err and fake.calls == 0
    assert "fake-key-not-secret" not in err + caplog.text and "X-Injected" not in err + caplog.text
    assert not (tmp_path / "runs" / "20261129-1200_jev_none_pipeline").exists()


def test_a_folder_as_the_jev_cache_exits_5_and_leaves_no_run_folder(tmp_path, capsys):
    folder = tmp_path / "jev"
    folder.mkdir()
    argv = jev_args(tmp_path)
    argv[argv.index("--jev-cache") + 1] = str(folder)
    with pytest.raises(SystemExit) as stop:
        run_baseline.cli(argv, jev_transport=FakeJev())
    assert stop.value.code == 5 and "is a folder" in capsys.readouterr().err
    assert not (tmp_path / "runs" / "20261129-1200_jev_none_pipeline").exists()
