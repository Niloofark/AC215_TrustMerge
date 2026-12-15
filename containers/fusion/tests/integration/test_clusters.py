import pandas as pd

from fusion_engine.clusters import complete, from_pydi_fused


def test_p1_fused_sources_become_clusters_and_rest_are_singletons(tmp_path):
    fused = tmp_path / "fused.csv"
    pd.DataFrame(
        {
            "_id": ["a", "b"],
            "_fusion_sources": [
                "['http://www.forbes.com/companies/x/', 'fullcontact_1']",
                "['http://dbpedia.org/resource/Y', 'fullcontact_1']",
            ],
        }
    ).to_csv(fused, index=False)
    raw = from_pydi_fused(fused)
    records = pd.Series(
        [
            "http://www.forbes.com/companies/x/",
            "fullcontact_1",
            "http://dbpedia.org/resource/Y",
            "fullcontact_2",
        ]
    )
    m = complete(raw, records)
    assert list(m.columns) == ["record_id", "source", "cluster_id"]
    assert m["record_id"].is_unique and set(m["record_id"]) == set(records)  # every record exactly once
    by = dict(zip(m["record_id"], m["cluster_id"], strict=False))
    assert by["http://www.forbes.com/companies/x/"] == by["fullcontact_1"] == "p1_a"  # first cluster kept
    assert by["fullcontact_2"] == "single_fullcontact_2"
    assert set(m["source"]) == {"forbes", "fullcontact", "dbpedia"}
