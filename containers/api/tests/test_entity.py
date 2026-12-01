from conftest import write_run


def test_entity_finds_a_record_and_returns_candidates(client):
    response = client.get("/api/runs/tiny/entity", params={"record_id": "r1"})
    assert response.status_code == 200
    body = response.json()
    assert body["record_id"] == "r1"
    assert body["values"][0]["attribute"] == "name"


def test_entity_rejects_missing_record_and_run(client):
    assert client.get("/api/runs/tiny/entity", params={"record_id": "missing"}).status_code == 404
    assert client.get("/api/runs/missing/entity", params={"record_id": "r1"}).status_code == 404


def test_entity_reports_conflict_and_reviewer_decision(client, runs_dir):
    write_run(
        runs_dir,
        run_id="pasted",
        fused="_id,name,city\nc1,Air Canada,Montreal\n",
        candidates=(
            "cluster_id,attribute,record_id,source,value\n"
            "c1,name,web_text:entry-0a1b2c3d,web_text,Air Canada\n"
            "c1,name,forbes:r1,forbes,Air Canada\n"
            "c1,name,dbpedia:r2,dbpedia,Air Canada\n"
            "c1,city,web_text:entry-0a1b2c3d,web_text,Montreal\n"
            "c1,city,forbes:r1,forbes,Toronto\n"
            "c1,city,dbpedia:r2,dbpedia,Montreal\n"
        ),
    )
    params = {"record_id": "web_text:entry-0a1b2c3d"}
    before = client.get("/api/runs/pasted/entity", params=params).json()
    values = {value["attribute"]: value for value in before["values"]}
    assert before["record_id"] == params["record_id"]
    assert values["name"]["conflict"] is False
    assert values["city"]["conflict"] is True
    sources = {candidate["source"] for candidate in values["city"]["candidates"]}
    assert sources == {"web_text", "forbes", "dbpedia"}
    reply = client.post(
        "/api/runs/pasted/decisions",
        json={"cell_id": values["city"]["cell_id"], "action": "edit", "value": "Toronto"},
    )
    assert reply.status_code == 201
    after = client.get("/api/runs/pasted/entity", params=params).json()
    city = next(value for value in after["values"] if value["attribute"] == "city")
    assert (city["value"], city["status"]) == ("Toronto", "reviewer_edited")
