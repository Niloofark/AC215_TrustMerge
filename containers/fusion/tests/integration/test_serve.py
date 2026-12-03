"""Prediction service (fusion_engine.serve): /health, /predict, /metrics on a tiny trained model."""

import json
import logging
import shutil
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from fusion_engine.features import FEATURE_COLUMNS
from fusion_engine.model import ConfidenceModel
from fusion_engine.serve import JsonFormatter, create_app
from fusion_engine.train import copy_schema

REPO = Path(__file__).resolve().parents[4]
BENCH = REPO / "data" / "raw" / "madi"  # input files tracked in Git, so this also runs in CI
THRESHOLD = 0.6
CITY = {
    "attribute": "city",
    "candidates": [
        {"value": "Wolfsburg", "source": "forbes"},
        {"value": "Wolfsburg", "source": "dbpedia"},
        {"value": "Berlin", "source": "fullcontact"},
    ],
}


def training_rows(seed=0):
    rng = np.random.default_rng(seed)
    rows = []
    for c in range(40):
        for a in ["name", "city", "industry"]:
            agree = int(rng.integers(1, 4))
            for s in ["forbes", "dbpedia", "fullcontact"]:
                row = {col: 0 for col in FEATURE_COLUMNS}
                row.update(
                    {
                        "cluster_id": f"c{c}",
                        "attribute": a,
                        "source": s,
                        "n_sources": 3,
                        "n_records": 3,
                        "n_agree_sources": agree,
                        "agree_share": agree / 3,
                        "unanimous": int(agree == 3),
                        "valid": 1,
                        "match_prob": 1.0,
                        "match_prob_min": 1.0,
                        "match_prob_mean": 1.0,
                        "cluster_size": 3,
                        "cluster_n_sources": 3,
                        "source_set": "dbpedia+forbes+fullcontact",
                        "label": int(rng.random() < 0.15 + 0.28 * agree),
                    }
                )
                rows.append(row)
    return pd.DataFrame(rows)


@pytest.fixture
def model_dir(fixtures, tmp_path):
    folder = tmp_path / "model"
    folder.mkdir()
    joblib.dump(ConfidenceModel(kind="logreg", seed=0, c=1.0).fit(training_rows()), folder / "model.joblib")
    (folder / "model.json").write_text(
        json.dumps(
            {
                "model_version": "test-model",
                "tolerance": 0.05,
                "thresholds": {"0.01": None, "0.02": 0.9, "0.05": THRESHOLD},
            }
        )
    )
    shutil.copyfile(fixtures / "validation_run" / "tuned_rules.json", folder / "tuned_rules.json")
    copy_schema(BENCH, folder / "schema", required=True)  # the inputs are in Git, so this never skips
    return folder


@pytest.fixture
def client(model_dir):
    return TestClient(create_app(model_dir))


def test_health_names_the_model(client):
    body = client.get("/health").json()
    assert body["status"] == "ok" and body["model_version"] == "test-model"
    assert body["tolerance"] == 0.05 and body["threshold"] == THRESHOLD


def test_predict_returns_value_confidence_decision_and_scores(client):
    r = client.post("/predict", json=CITY)
    assert r.status_code == 200
    body = r.json()
    assert body["value"] == "Wolfsburg"  # voting: two of three sources
    assert 0 < body["confidence"] < 1 and body["model_version"] == "test-model"
    assert body["decision"] == ("accept" if body["confidence"] >= THRESHOLD else "review")
    assert [c["value"] for c in body["candidates"]] == ["Wolfsburg", "Wolfsburg", "Berlin"]
    scores = {c["source"]: c["score"] for c in body["candidates"]}
    assert all(0 <= s <= 1 for s in scores.values())
    assert body["confidence"] == pytest.approx(max(scores["forbes"], scores["dbpedia"]), abs=1e-4)


def test_tolerance_without_threshold_accepts_nothing(model_dir):
    client = TestClient(create_app(model_dir, tolerance=0.01))
    assert client.post("/predict", json=CITY).json()["decision"] == "review"


@pytest.mark.skipif(not BENCH.is_dir(), reason="needs data/raw/madi for the GICS taxonomy")
def test_value_backed_only_by_an_ambiguous_industry_label_is_review(client):
    # "Electronics" maps to a GICS industry only ambiguously (resources/industry_to_gics.csv), so it never supports
    body = client.post(
        "/predict",
        json={"attribute": "industry", "candidates": [{"value": "Electronics", "source": "forbes"}]},
    ).json()
    assert body["value"] == "Electronic Equipment Instruments & Components"
    assert body["confidence"] == 0.0 and body["decision"] == "review"
    assert body["candidates"][0]["value"] == "Electronics"  # shown as the source wrote it


@pytest.mark.parametrize(
    "bad",
    [
        {"attribute": "ceo", "candidates": [{"value": "x", "source": "forbes"}]},  # unknown attribute
        {"attribute": "city", "candidates": []},  # nothing to decide
        {"attribute": "city", "candidates": [{"value": "", "source": "forbes"}]},  # empty value
        {
            "attribute": "city",
            "candidates": [{"value": "Paris", "source": "forbes", "match_probability": 1.5}],
        },
    ],
)
def test_invalid_requests_are_refused(client, bad):
    assert client.post("/predict", json=bad).status_code == 422


def test_metrics_count_predictions_and_latency(client):
    for _ in range(3):
        client.post("/predict", json=CITY)
    client.get("/health")
    m = client.get("/metrics").json()
    assert m["predictions"] == 3 and sum(m["decisions"].values()) == 3
    assert m["requests"]["/predict"] == 3 and m["requests"]["/health"] == 1
    assert m["predict_latency_ms"]["p50"] is not None and m["predict_latency_ms"]["window"] == 3
    assert m["server_errors"] == 0


def test_request_log_line_is_json_without_candidate_values(client, caplog):
    caplog.set_level(logging.INFO, logger="trustmerge.fusion.serve")
    client.post("/predict", json=CITY)
    record = next(r for r in caplog.records if getattr(r, "fields", {}).get("route") == "/predict")
    line = json.loads(JsonFormatter().format(record))
    assert line["severity"] == "INFO" and line["status"] == 200 and line["decision"] in ("accept", "review")
    assert line["latency_ms"] >= 0 and line["model_version"] == "test-model"
    assert "Wolfsburg" not in json.dumps(line)  # no data values in logs


def test_a_model_folder_without_schema_is_refused_unless_allowed(model_dir, monkeypatch):
    # Without the value checks every value would count as valid, unlike in training: refuse rather than skew
    shutil.rmtree(model_dir / "schema", ignore_errors=True)
    with pytest.raises(FileNotFoundError, match="schema"):
        create_app(model_dir)
    monkeypatch.setenv("TM_ALLOW_NO_SCHEMA", "1")
    assert TestClient(create_app(model_dir)).get("/health").json()["schema"] is False


def test_health_says_the_value_checks_are_loaded(client):
    assert client.get("/health").json()["schema"] is True


def test_metrics_count_unknown_paths_in_one_bucket(client):
    for path in ("/nope", "/wp-login.php", "/.env"):
        client.get(path)
    requests = client.get("/metrics").json()["requests"]
    assert requests["unmatched"] == 3
    assert not {"/nope", "/wp-login.php", "/.env"} & set(requests)


def test_a_default_record_id_never_collides_with_a_given_one(client):
    body = {
        "attribute": "city",
        "candidates": [
            {"value": "Wolfsburg", "source": "forbes"},
            {"value": "Berlin", "source": "dbpedia", "record_id": "forbes_0"},
        ],
    }
    ids = [c["record_id"] for c in client.post("/predict", json=body).json()["candidates"]]
    assert len(set(ids)) == 2 and "forbes_0" in ids


def test_the_industry_taxonomy_is_read_once(client):
    from fusion_engine import industry

    industry.read_taxonomy.cache_clear()
    body = {
        "attribute": "industry",
        "candidates": [{"value": "Banks", "source": "forbes"}, {"value": "Banks", "source": "dbpedia"}],
    }
    for _ in range(3):
        assert client.post("/predict", json=body).status_code == 200
    assert industry.read_taxonomy.cache_info().misses == 1
