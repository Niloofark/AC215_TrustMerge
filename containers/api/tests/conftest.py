"""Shared fixtures: a tiny hand-written run whose expected numbers are worked out in comments."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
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


# A run written by the fusion container (containers/fusion, `fusion-run --split none`), copied
# unchanged. 2 clusters x 8 attributes; the engine threshold is 1.0 at a 1% tolerance.
#   c_acme name      Acme; forbes alone among 3 sources       0.3333  review
#   c_acme founded   1921-01-01; dbpedia of 2                  0.5     review
#   c_vw   name      Volkswagen Group; dbpedia, forbes of 3    0.6667  review
#   c_vw   assets    446900000000; forbes of 2                 0.5     review
#   the other 12 cells                                         1.0     accept
FUSION_FIXTURES = Path(__file__).parent / "fixtures" / "fusion_runs"
FUSION_RUN = "20261013-0000_tuned_none_pipeline"


def edit_decisions(run: Path, change: Callable[[dict], dict]) -> None:
    """Rewrite every line of a run's fusion_decisions.jsonl, as the fusion container writes it."""
    path = run / "fusion_decisions.jsonl"
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line]
    text = "".join(json.dumps(change(d), ensure_ascii=False) + "\n" for d in lines)
    path.write_text(text, encoding="utf-8")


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
def fusion_dir(tmp_path: Path) -> Path:
    """Where the fusion container writes runs; empty unless a test copies the fixture in."""
    return tmp_path / "fusion"


@pytest.fixture
def fusion_run(fusion_dir: Path) -> Path:
    shutil.copytree(FUSION_FIXTURES / FUSION_RUN, fusion_dir / FUSION_RUN)
    return fusion_dir / FUSION_RUN


@pytest.fixture
def settings(tmp_path: Path, runs_dir: Path, fusion_dir: Path) -> Settings:
    return Settings(
        runs_dir=runs_dir,
        fusion_dir=fusion_dir,
        reviews_dir=tmp_path / "reviews",
        sample_runs_dir=None,
        schema_path=SCHEMA,
        default_threshold=0.75,
        cors_origins=("http://localhost:5173",),
    )


@pytest.fixture
def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings))


@pytest.fixture
def fusion_client(settings: Settings, fusion_run: Path) -> TestClient:
    return TestClient(create_app(settings))


def cell_id(client: TestClient, run_id: str, entity: str, attribute: str) -> str:
    page = client.get(
        f"/api/runs/{run_id}/cells", params={"status": "all", "q": entity, "attribute": attribute}
    ).json()
    assert page["total"] == 1, page
    return page["items"][0]["cell_id"]
