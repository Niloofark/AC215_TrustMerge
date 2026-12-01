def test_entity_finds_a_record_and_returns_candidates(client):
    response = client.get("/api/runs/tiny/entity", params={"record_id": "r1"})
    assert response.status_code == 200
    body = response.json()
    assert body["record_id"] == "r1"
    assert body["values"][0]["attribute"] == "name"


def test_entity_rejects_missing_record_and_run(client):
    assert client.get("/api/runs/tiny/entity", params={"record_id": "missing"}).status_code == 404
    assert client.get("/api/runs/missing/entity", params={"record_id": "r1"}).status_code == 404
