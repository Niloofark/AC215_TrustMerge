import pandas as pd
import pytest

from fusion_engine.clusters import STORED, build, cli, complete, from_pydi_fused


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


FORBES_X = "http://www.forbes.com/companies/x/"
DBPEDIA_Y = "http://dbpedia.org/resource/Y"


def normalized(tmp_path):
    """Three tiny normalized tables, one per benchmark source."""
    folder = tmp_path / "normalized"
    folder.mkdir()
    for source, ids in {
        "forbes": [FORBES_X],
        "dbpedia": [DBPEDIA_Y],
        "fullcontact": ["fullcontact_1", "fullcontact_2"],
    }.items():
        pd.DataFrame({"record_id": ids, "source": source, "name": "n"}).to_csv(
            folder / f"{source}.csv", index=False
        )
    return folder


def p4_clone(tmp_path):
    """A MaDI-Bench clone holding only P4's stored membership: one record listed twice, one unknown record."""
    madi = tmp_path / "madi"
    path = madi / STORED["p4"]
    path.parent.mkdir(parents=True)
    pd.DataFrame(
        {
            "record_id": [FORBES_X, "fullcontact_1", FORBES_X, "not_in_the_sources"],
            "cluster_id": ["7", "7", "9", "8"],
        }
    ).to_csv(path, index=False)
    return madi


def test_p4_membership_is_prefixed_deduplicated_and_completed(tmp_path):
    m = build("p4", p4_clone(tmp_path), normalized(tmp_path))
    by = dict(zip(m["record_id"], m["cluster_id"], strict=True))
    assert by == {
        FORBES_X: "p4_7",  # listed twice: the first cluster wins
        "fullcontact_1": "p4_7",
        DBPEDIA_Y: f"single_{DBPEDIA_Y}",
        "fullcontact_2": "single_fullcontact_2",
    }  # the record no source has is dropped


def test_build_needs_the_stored_outputs_of_a_full_clone(tmp_path):
    with pytest.raises(FileNotFoundError, match="full MaDI-Bench clone"):
        build("p1", tmp_path / "empty", normalized(tmp_path))


def test_cli_writes_membership_with_one_row_per_record(tmp_path):
    out = tmp_path / "out" / "membership.csv"
    cli(
        [
            "--from",
            "p4",
            "--madi",
            str(p4_clone(tmp_path)),
            "--normalized-dir",
            str(normalized(tmp_path)),
            "--out",
            str(out),
        ]
    )
    written = pd.read_csv(out, dtype=str)
    assert list(written.columns) == ["record_id", "source", "cluster_id"]
    assert sorted(written["record_id"]) == sorted([FORBES_X, DBPEDIA_Y, "fullcontact_1", "fullcontact_2"])
    assert dict(zip(written["record_id"], written["source"], strict=True))[DBPEDIA_Y] == "dbpedia"
