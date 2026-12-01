def test_entity_finds_a_record_and_returns_candidates(client):
    response = client.get("/api/runs/tiny/entity", params={"record_id": "r1"})
    assert response.status_code == 200
    body = response.json()
    assert body["record_id"] == "r1"
    assert body["values"][0]["attribute"] == "name"


def test_entity_rejects_missing_record_and_run(client):
    assert client.get("/api/runs/tiny/entity", params={"record_id": "missing"}).status_code == 404
    assert client.get("/api/runs/missing/entity", params={"record_id": "r1"}).status_code == 404


def test_entity_reports_conflict_and_reviewer_decision(client):
    before = client.get("/api/runs/tiny/entity", params={"record_id": "r1"}).json()
    founded = next(value for value in before["values"] if value["attribute"] == "founded")
    assert founded["conflict"] is True and len(founded["candidates"]) == 2
    reply = client.post(
        "/api/runs/tiny/decisions", json={"cell_id": founded["cell_id"], "action": "edit", "value": "1924"}
    )
    assert reply.status_code == 201
    after = client.get("/api/runs/tiny/entity", params={"record_id": "r1"}).json()
    assert next(value for value in after["values"] if value["attribute"] == "founded")["value"] == "1924"
