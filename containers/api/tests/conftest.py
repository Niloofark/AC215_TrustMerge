"""Shared fixtures: a tiny hand-written run whose expected numbers are worked out in comments."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from trustmerge_api.config import PACKAGE_DIR, Settings
from trustmerge_api.main import create_app

SCHEMA = PACKAGE_DIR / "resources" / "companies_target_schema.json"

FUSED = """_id,name,founded,country,city,industry,assets,revenue,keypeople
c1,Acme,1921-01-01,United States,Boston,Software,1000000000,500000000,
c2,Globex,,Germany,,Banks,,,
"""

# Confidence = (agreeing sources + 1) / (sources with a value + 2); None when no source has a value
# and nothing was fused.
#   c1 name      Acme vs Acme, ACME (same words)          2/2 -> 0.75   auto_accepted at 0.75
#   c1 founded   1921 vs 1921-05-01 (same year), 1925      1/2 -> 0.5    needs_review
#   c1 country   3 x United States                         3/3 -> 0.8    auto_accepted
#   c1 city      Boston, one source                        1/1 -> 0.667  needs_review
#   c1 industry  no candidates, fused Software             0/0 -> 0.5    needs_review
#   c1 assets    1.000e9 vs 1.000e9, 1.015e9 (1.5% < 2%)   2/2 -> 0.75   auto_accepted
#   c1 revenue   5e8 vs 5e8, 6e8                           1/2 -> 0.5    needs_review
#   c1 keypeople nothing                                   None          unresolved
#   c2 name      Globex, one source                        1/1 -> 0.667  needs_review
#   c2 founded   fused empty, one source has 1950          0.0           needs_review
#   c2 country   Germany vs Germany, Deutschland           1/2 -> 0.5    needs_review
#   c2 industry  no candidates, fused Banks                0/0 -> 0.5    needs_review
#   c2 city, assets, revenue, keypeople: nothing           None          unresolved
# Totals at 0.75: 16 cells, 3 auto_accepted, 8 needs_review, 5 unresolved.
CANDIDATES = """cluster_id,attribute,record_id,source,value
c1,name,r1,forbes,Acme
c1,name,r2,dbpedia,ACME
c1,founded,r2,dbpedia,1921-05-01
c1,founded,r3,fullcontact,1925-01-01
c1,country,r1,forbes,United States
c1,country,r2,dbpedia,United States
c1,country,r3,fullcontact,United States
c1,city,r2,dbpedia,Boston
c1,assets,r1,forbes,1000000000
c1,assets,r2,dbpedia,1015000000
c1,revenue,r1,forbes,500000000
c1,revenue,r2,dbpedia,600000000
c2,name,r4,forbes,Globex
c2,founded,r5,dbpedia,1950-01-01
c2,country,r4,forbes,Germany
c2,country,r5,dbpedia,Deutschland
"""


# A run whose candidates.csv has the fusion-side columns (`score`, `fusion_value`). Fusion keeps an ambiguous
# ("weak") industry label in `value`, so that it does not count as agreement, and the GICS name it compared in
# `fusion_value`. Support and agreement use `value`; the model score, options and provenance use that.
#   m1 industry  dbpedia "Telecommunication" maps to Diversified Telecommunication Services, score 0.1132
#                support 0 of 1 (a weak label is no agreement); confidence 0.1132, the model's score for it
#   m2 industry  forbes "Banks" (own name), dbpedia "Finance" (maps to Diversified Financials); fused Banks
#                support 1 of 2, confidence 0.9; options: Banks [forbes], Diversified Financials [dbpedia]
#   m3 industry  dbpedia "Software" with an empty fusion_value (not mapped); fused Software, confidence 0.8
#   m4 industry  dbpedia "Telecommunication" and forbes "Telecom" both map to Diversified Telecommunication
#                Services; support 0 of 2, confidence = the highest score among them, 0.4
MAPPED_FUSED = """_id,name,founded,country,city,industry,assets,revenue,keypeople
m1,A-Mobile,,,,Diversified Telecommunication Services,,,
m2,Bankco,,,,Banks,,,
m3,Plainco,,,,Software,,,
m4,Telco,,,,Diversified Telecommunication Services,,,
"""

MAPPED_CANDIDATES = """cluster_id,attribute,record_id,source,value,score,fusion_value
m1,industry,r1,dbpedia,Telecommunication,0.1132,Diversified Telecommunication Services
m2,industry,r2,forbes,Banks,0.9,Banks
m2,industry,r3,dbpedia,Finance,0.3,Diversified Financials
m3,industry,r4,dbpedia,Software,0.8,
m4,industry,r5,dbpedia,Telecommunication,0.4,Diversified Telecommunication Services
m4,industry,r6,forbes,Telecom,0.2,Diversified Telecommunication Services
"""


# The same columns without `score`: the API scores a run like this by source agreement, as it did before the
# column existed, so a weak label still does not count.
#   w1 industry  dbpedia "Health care" (weak), forbes "Health Care Providers & Services"; 1 of 2 -> 0.5
#                (counting the weak label would give 2 of 2 -> 0.75 and auto-accept it at 0.75)
#   w2 industry  dbpedia "Health care" (weak) only; 0 of 1 -> 0.3333
WEAK_FUSED = """_id,name,industry
w1,Clinic Co,Health Care Providers & Services
w2,Dental Co,Health Care Providers & Services
"""

WEAK_CANDIDATES = """cluster_id,attribute,record_id,source,value,fusion_value
w1,industry,r1,dbpedia,Health care,Health Care Providers & Services
w1,industry,r2,forbes,Health Care Providers & Services,Health Care Providers & Services
w2,industry,r3,dbpedia,Health care,Health Care Providers & Services
"""


def write_run(
    base: Path,
    run_id: str = "tiny",
    fused: str = FUSED,
    candidates: str | None = CANDIDATES,
    extra: dict[str, str] | None = None,
) -> Path:
    run = base / run_id
    run.mkdir(parents=True, exist_ok=True)
    (run / "fused.csv").write_text(fused)
    if candidates is not None:
        (run / "candidates.csv").write_text(candidates)
    for name, content in (extra or {}).items():
        (run / name).write_text(content)
    return run


@pytest.fixture
def runs_dir(tmp_path: Path) -> Path:
    base = tmp_path / "runs"
    write_run(
        base,
        extra={
            "run.json": '{"method": "Tiny test run", "description": "two entities"}',
            "scores.json": '{"validation": {"overall_accuracy_all_gold": 0.5}}',
        },
    )
    return base


@pytest.fixture
def settings(tmp_path: Path, runs_dir: Path) -> Settings:
    return Settings(
        runs_dir=runs_dir,
        reviews_dir=tmp_path / "reviews",
        sample_runs_dir=None,
        schema_path=SCHEMA,
        default_threshold=0.75,
        cors_origins=("http://localhost:5173",),
    )


@pytest.fixture
def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings))


def cell_id(client: TestClient, run_id: str, entity: str, attribute: str) -> str:
    page = client.get(
        f"/api/runs/{run_id}/cells", params={"status": "all", "q": entity, "attribute": attribute}
    ).json()
    assert page["total"] == 1, page
    return page["items"][0]["cell_id"]


@pytest.fixture
def mapped_run(runs_dir: Path) -> str:
    """Writes the `mapped` run (see MAPPED_CANDIDATES) next to `tiny` and returns its id."""
    write_run(runs_dir, run_id="mapped", fused=MAPPED_FUSED, candidates=MAPPED_CANDIDATES)
    return "mapped"


@pytest.fixture
def weak_run(runs_dir: Path) -> str:
    """Writes the `weak` run (see WEAK_CANDIDATES), scored by agreement, and returns its id."""
    write_run(runs_dir, run_id="weak", fused=WEAK_FUSED, candidates=WEAK_CANDIDATES)
    return "weak"
