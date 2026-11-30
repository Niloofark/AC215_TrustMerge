"""System tests: real HTTP calls to the API running in its container, as Compose starts it.

The pattern of the course's CI tutorial (Lecture 21, dlops-io/cheese-app-ci-cd, tests/system): the API runs
as a server and the tests call it over the network, so they cover what the in-process TestClient tests
cannot: the image, its start-up, its settings and the bundled sample run. The Playwright tests in
containers/frontend/e2e extend this to the reviewer's flow in the browser.

`scripts/check.sh e2e` starts the app (scripts/app.sh up, with an empty in-memory review log) and runs
these with TM_SYSTEM_API_URL set to the API's address. Without that variable, e.g. in
`scripts/check.sh api`, they are skipped; with it, a server that does not answer fails them.
"""

import csv
import io
import os

import httpx
import pytest

BASE_URL = os.environ.get("TM_SYSTEM_API_URL")
RUN = "p1_sample"

pytestmark = pytest.mark.skipif(
    not BASE_URL, reason="system tests: set TM_SYSTEM_API_URL (scripts/check.sh e2e)"
)


@pytest.fixture(scope="module")
def api():
    with httpx.Client(base_url=BASE_URL, timeout=30) as client:
        yield client


def test_health(api: httpx.Client) -> None:
    response = api.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["runs"] >= 1


def test_the_sample_run_is_listed(api: httpx.Client) -> None:
    runs = {run["run_id"]: run for run in api.get("/api/runs").raise_for_status().json()}
    assert RUN in runs
    assert runs[RUN]["is_sample"] is True
    assert runs[RUN]["n_entities"] == 39


def test_the_review_queue_is_least_confident_first(api: httpx.Client) -> None:
    page = api.get(f"/api/runs/{RUN}/cells", params={"limit": 20}).raise_for_status().json()
    assert page["total"] > 0
    assert 0 < len(page["items"]) <= 20
    # The API sorts a cell without a confidence (no source value) first, as if it were -1, then by confidence.
    keys = [-1.0 if cell["confidence"] is None else cell["confidence"] for cell in page["items"]]
    assert keys == sorted(keys)


def test_a_decision_is_saved_counted_and_exported(api: httpx.Client) -> None:
    before = api.get(f"/api/runs/{RUN}").raise_for_status().json()["counts"]
    cell = api.get(f"/api/runs/{RUN}/cells", params={"reviewed": False, "limit": 1}).raise_for_status().json()
    cell = cell["items"][0]

    response = api.post(
        f"/api/runs/{RUN}/decisions",
        json={
            "cell_id": cell["cell_id"],
            "action": "edit",
            "value": "System Test Co",
            "reviewer": "system-test",
        },
    )
    assert response.status_code == 201
    saved = response.json()
    assert (saved["cell_id"], saved["action"], saved["value"]) == (cell["cell_id"], "edit", "System Test Co")

    after = api.get(f"/api/runs/{RUN}").raise_for_status().json()["counts"]
    assert after["reviewed"] == before["reviewed"] + 1
    assert after["pending_review"] == before["pending_review"] - 1

    log = api.get(f"/api/runs/{RUN}/decisions").raise_for_status().json()
    assert any(d["decision_id"] == saved["decision_id"] for d in log)

    # The export shows the reviewer's value with its status.
    rows = list(csv.DictReader(io.StringIO(api.get(f"/api/runs/{RUN}/export.csv").raise_for_status().text)))
    assert len(rows) == 39
    row = next(r for r in rows if r["entity_key"] == cell["entity_key"])
    assert row[cell["attribute"]] == "System Test Co"
    assert row[f"{cell['attribute']}_status"] == "reviewer_edited"


def test_an_invalid_decision_is_refused(api: httpx.Client) -> None:
    response = api.post(f"/api/runs/{RUN}/decisions", json={"cell_id": "no-such-cell", "action": "accept"})
    assert response.status_code == 404
    assert api.get("/api/runs/no-such-run").status_code == 404
