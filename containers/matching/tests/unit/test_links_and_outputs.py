"""Steps 5 to 7: the cutoff and one-to-one step, clusters, and the files fusion reads."""

import argparse
import hashlib
import json
from pathlib import Path

import duckdb
import pandas as pd
import pytest

import cli


def _pairs(rows: list[tuple[str, str, float]]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=["id1", "id2", "score"])


def _links(kept: pd.DataFrame) -> set[tuple[str, str]]:
    return set(zip(kept["id1"], kept["id2"], strict=False))


def test_each_record_keeps_only_its_strongest_link() -> None:
    pairs = _pairs([("a2", "b1", 0.3), ("a1", "b2", 0.8), ("a1", "b1", 0.9)])
    # Strongest first: a1-b1 (0.9) is kept, so a1-b2 and a2-b1 lose and a2 stays unlinked.
    # Weakest first would keep a2-b1 and a1-b2 instead.
    assert _links(cli.one_to_one(pairs, cutoff=0.01)) == {("a1", "b1")}


def test_a_pair_at_the_cutoff_is_linked_and_one_below_it_is_not() -> None:
    pairs = _pairs([("a1", "b1", 0.5), ("a2", "b2", 0.4999), ("a3", "b3", 0.9)])
    assert _links(cli.one_to_one(pairs, cutoff=0.5)) == {("a1", "b1"), ("a3", "b3")}


def test_tied_scores_link_the_same_records_whatever_the_input_order() -> None:
    # Rounded to 6 decimals, many scores tie (on the benchmark, 16,236 records have two partners at one score). The
    # links must not depend on how a sort orders those ties, which differs between machines: ties go by record ID
    n = 1500
    rows = [(f"a{i:04d}", f"b{(i * 7 + k) % n:04d}", 0.5) for i in range(n) for k in (0, 1)]
    pairs = _pairs(rows)
    # The greedy step by hand: highest score first, then record IDs; a pair is kept if neither record is linked yet
    expected, used = set(), set()
    for a, b, _ in sorted(rows, key=lambda r: (-r[2], r[0], r[1])):
        if a not in used and b not in used:
            expected.add((a, b))
            used |= {a, b}
    for seed in range(3):
        assert _links(cli.one_to_one(pairs.sample(frac=1, random_state=seed), cutoff=0.1)) == expected, seed


def test_nothing_at_or_above_the_cutoff_gives_no_links() -> None:
    kept = cli.one_to_one(_pairs([("a1", "b1", 0.2)]), cutoff=0.5)
    assert kept.empty
    assert {"id1", "id2", "score"} <= set(kept.columns)  # main() still selects these


def _sources(**ids: list[str]) -> dict[str, pd.DataFrame]:
    return {source: pd.DataFrame({"record_id": rids, "source": source}) for source, rids in ids.items()}


def _clusters(membership: pd.DataFrame) -> dict[str, list[str]]:
    return membership.groupby("cluster_id")["record_id"].apply(sorted).to_dict()


def test_records_joined_by_a_chain_of_links_share_a_cluster() -> None:
    raw = _sources(dbpedia=["d1", "d2"], forbes=["f1", "f2"], fullcontact=["x1"])
    membership = cli.build_clusters(raw, pd.DataFrame({"id1": ["d2", "f1"], "id2": ["f1", "x1"]}))
    assert membership.columns.tolist() == ["record_id", "source", "cluster_id"]
    assert sorted(membership["record_id"]) == ["d1", "d2", "f1", "f2", "x1"]  # every record exactly once
    # Numbered by each cluster's smallest record_id: d1 < d2 < f2. Unlinked records are clusters of one.
    assert _clusters(membership) == {"c00000": ["d1"], "c00001": ["d2", "f1", "x1"], "c00002": ["f2"]}
    assert dict(zip(membership["record_id"], membership["source"], strict=False))["x1"] == "fullcontact"


def test_cluster_ids_do_not_depend_on_input_order() -> None:
    raw = _sources(dbpedia=["d1", "d2"], forbes=["f1", "f2"])
    links = pd.DataFrame({"id1": ["d1", "d2"], "id2": ["f2", "f1"]})
    first = cli.build_clusters(raw, links)
    # Forbes first: numbering clusters in the order records are read would make f1's cluster (with d2) c00000
    again = cli.build_clusters(dict(reversed(list(raw.items()))), links.iloc[::-1])
    pd.testing.assert_frame_equal(first.reset_index(drop=True), again.reset_index(drop=True))
    assert _clusters(first) == {"c00000": ["d1", "f2"], "c00001": ["d2", "f1"]}


def test_without_links_every_record_is_its_own_cluster() -> None:
    membership = cli.build_clusters(
        _sources(dbpedia=["d1"], forbes=["f1", "f2"]), pd.DataFrame(columns=["id1", "id2"])
    )
    assert membership["record_id"].tolist() == ["d1", "f1", "f2"]
    assert membership["cluster_id"].tolist() == ["c00000", "c00001", "c00002"]


def test_the_manifest_records_settings_and_file_hashes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_SHA", "abc123")
    source, schema = tmp_path / "forbes.csv", tmp_path / "schema.json"
    source.write_text("record_id,source\nf1,forbes\n")
    schema.write_text("{}")
    out = tmp_path / "out"
    out.mkdir()
    for name in (
        "candidates.parquet",
        "pairs.csv",
        "membership.csv",
        "metrics.json",
        "block.json",
        "score.json",
    ):
        (out / name).write_text(name)
    (out / "block.json").write_text(json.dumps({"candidate_format": "parquet"}))
    args = argparse.Namespace(
        out_dir=out, schema=str(schema), normalized_dir=str(tmp_path), cutoff=0.2, borrowed_cutoff=0.6
    )
    # The score stage's own settings come from score.json: it may have run with other options than cluster
    cli.write_manifest(args, {"forbes": None}, {"cutoff": 0.1, "min_training_pairs": 50, "match_share": 0.5})

    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["git_sha"] == "abc123"
    assert {
        k: manifest["params"][k]
        for k in ("cutoff", "borrowed_cutoff", "score_cutoff", "min_training_pairs", "match_share")
    } == {
        "cutoff": 0.2,
        "borrowed_cutoff": 0.6,
        "score_cutoff": 0.1,
        "min_training_pairs": 50,
        "match_share": 0.5,
    }
    assert manifest["inputs"] == {
        str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in (schema, source)
    }
    assert manifest["outputs"] == {
        str(out / name): hashlib.sha256((out / name).read_bytes()).hexdigest()
        for name in (
            "candidates.parquet",
            "pairs.csv",
            "membership.csv",
            "metrics.json",
            "block.json",
            "score.json",
        )
    }


def test_label_checks_count_true_pairs_and_non_matches_kept(tmp_path: Path) -> None:
    labels = tmp_path / "labels"
    labels.mkdir()
    (labels / "a_2_b_val.csv").write_text("a1,b1,True\na2,b2,True\na3,b3,False\n")
    (labels / "a_2_b_test.csv").write_text("a9,b9,True\n")  # the test split is never read
    loaded = cli.load_labels(labels)
    assert loaded == {
        frozenset({"a1", "b1"}): True,
        frozenset({"a2", "b2"}): True,
        frozenset({"a3", "b3"}): False,
    }
    kept = {frozenset({"b1", "a1"}), frozenset({"a3", "b3"}), frozenset({"a4", "b4"})}  # either order counts
    assert cli.label_check("score", loaded, kept) == {
        "true_pairs_kept": 1,
        "true_pairs": 2,
        "share": 0.5,
        "labelled_non_matches_kept": 1,
    }
    # No labels: no check, and matching runs as before
    assert cli.load_labels(tmp_path / "missing") == {}
    assert cli.label_check("score", {}, kept) is None


def _scored(rows: list[tuple[str, str, float, str]]) -> pd.DataFrame:
    """Links as run_cluster hands them over: id1, id2, score and the pair of sources they come from."""
    return pd.DataFrame(rows, columns=["id1", "id2", "score", "pair"])


def test_a_borrowed_link_never_gives_a_company_two_records_of_one_source() -> None:
    raw = _sources(dbpedia=["d1", "d2"], forbes=["f1", "f2"], upload=["u1"])
    trained = _scored([("d1", "f1", 0.9, "dbpedia__forbes"), ("d2", "f2", 0.9, "dbpedia__forbes")])
    borrowed = _scored([("d1", "u1", 0.8, "dbpedia__upload"), ("f2", "u1", 0.7, "forbes__upload")])
    kept, dropped = cli.keep_one_record_per_source(raw, trained, borrowed)
    # u1 joins d1's company (d1, f1); joining f2 as well would put f1 and f2 in one company
    assert kept[["id1", "id2"]].values.tolist() == [["d1", "f1"], ["d2", "f2"], ["d1", "u1"]]
    assert dropped == {"forbes__upload": 1}


def test_borrowed_links_may_join_records_of_different_sources() -> None:
    raw = _sources(dbpedia=["d1"], forbes=["f1"], upload=["u1"])
    borrowed = _scored([("d1", "u1", 0.8, "dbpedia__upload"), ("f1", "u1", 0.7, "forbes__upload")])
    kept, dropped = cli.keep_one_record_per_source(raw, _scored([]), borrowed)
    assert len(kept) == 2 and dropped == {}


def test_a_weak_link_does_not_chain_two_companies_into_one_cluster() -> None:
    raw = _sources(dbpedia=["d1"], forbes=["f1", "f2"], fullcontact=["x1"])
    links = _scored(
        [
            ("d1", "f1", 0.9, "dbpedia__forbes"),
            ("f2", "x1", 0.9, "forbes__fullcontact"),
            ("d1", "x1", 0.01, "dbpedia__fullcontact"),
        ]
    )
    kept, dropped = cli.keep_one_record_per_source(raw, links)
    # d1-x1 would join (d1, f1) and (f2, x1), and with them two Forbes records
    assert _links(kept) == {("d1", "f1"), ("f2", "x1")}
    assert dropped == {"dbpedia__fullcontact": 1}
    clusters = cli.build_clusters(raw, kept).set_index("record_id")["cluster_id"]
    assert clusters["d1"] == clusters["f1"] and clusters["f2"] == clusters["x1"]
    assert clusters["f1"] != clusters["f2"]


def test_the_strongest_link_decides_which_of_two_that_conflict_survives() -> None:
    raw = _sources(dbpedia=["d1"], forbes=["f1", "f2"], fullcontact=["x1"])
    # Each of d1-x1 and f2-x1 would join x1's company to a Forbes record the other already has
    rows = [
        ("d1", "f1", 0.9, "dbpedia__forbes"),
        ("f2", "x1", 0.5, "forbes__fullcontact"),
        ("d1", "x1", 0.6, "dbpedia__fullcontact"),
    ]
    kept, dropped = cli.keep_one_record_per_source(raw, _scored(rows))
    assert _links(kept) == {("d1", "f1"), ("d1", "x1")}
    assert dropped == {"forbes__fullcontact": 1}
    # With the scores the other way round, the other link survives
    swapped = [
        ("d1", "f1", 0.9, "dbpedia__forbes"),
        ("f2", "x1", 0.6, "forbes__fullcontact"),
        ("d1", "x1", 0.5, "dbpedia__fullcontact"),
    ]
    kept, dropped = cli.keep_one_record_per_source(raw, _scored(swapped))
    assert _links(kept) == {("d1", "f1"), ("f2", "x1")}
    assert dropped == {"dbpedia__fullcontact": 1}


def test_links_that_tie_on_score_are_decided_by_record_id_whatever_the_row_order() -> None:
    raw = _sources(dbpedia=["d1"], forbes=["f1", "f2"], fullcontact=["x1"])
    rows = [
        ("d1", "f1", 0.9, "dbpedia__forbes"),
        ("d1", "x1", 0.5, "dbpedia__fullcontact"),
        ("f2", "x1", 0.5, "forbes__fullcontact"),
    ]
    # Tied at 0.5: ("d1", "x1") sorts before ("f2", "x1"), so d1-x1 is added first and f2-x1 is dropped
    expected = ({("d1", "f1"), ("d1", "x1")}, {"forbes__fullcontact": 1})
    for order in (rows, rows[::-1], [rows[1], rows[2], rows[0]], [rows[2], rows[0], rows[1]]):
        kept, dropped = cli.keep_one_record_per_source(raw, _scored(order))
        assert (_links(kept), dropped) == expected, order
        assert kept.columns.tolist() == ["id1", "id2", "score", "pair"]


def test_the_links_kept_are_in_processing_order() -> None:
    raw = _sources(dbpedia=["d1", "d2"], forbes=["f1", "f2"], upload=["u1"])
    trained = _scored([("d2", "f2", 0.6, "dbpedia__forbes"), ("d1", "f1", 0.9, "dbpedia__forbes")])
    borrowed = _scored([("d1", "u1", 0.99, "dbpedia__upload")])
    kept, _ = cli.keep_one_record_per_source(raw, trained, borrowed)
    # Strongest first within the trained links, then the borrowed ones
    assert kept[["id1", "id2", "score"]].values.tolist() == [
        ["d1", "f1", 0.9],
        ["d2", "f2", 0.6],
        ["d1", "u1", 0.99],
    ]


def test_a_link_inside_a_cluster_that_already_exists_is_kept() -> None:
    raw = _sources(dbpedia=["d1"], forbes=["f1"], fullcontact=["x1"])
    triangle = _scored(
        [
            ("d1", "f1", 0.9, "dbpedia__forbes"),
            ("f1", "x1", 0.8, "forbes__fullcontact"),
            ("d1", "x1", 0.7, "dbpedia__fullcontact"),
        ]
    )
    kept, dropped = cli.keep_one_record_per_source(raw, triangle)
    assert _links(kept) == {("d1", "f1"), ("f1", "x1"), ("d1", "x1")}
    assert dropped == {}


def test_a_borrowed_link_loses_to_a_trained_link_even_with_a_higher_score() -> None:
    raw = _sources(dbpedia=["d1"], forbes=["f1", "f2"], upload=["u1"])
    trained = _scored([("d1", "f1", 0.9, "dbpedia__forbes"), ("f2", "u1", 0.3, "forbes__upload")])
    borrowed = _scored([("d1", "u1", 0.99, "dbpedia__upload")])
    kept, dropped = cli.keep_one_record_per_source(raw, trained, borrowed)
    # f2-u1 (trained, 0.3) is added before d1-u1 (borrowed, 0.99), which would then join f1 and f2
    assert _links(kept) == {("d1", "f1"), ("f2", "u1")}
    assert dropped == {"dbpedia__upload": 1}


def test_a_borrowed_link_is_judged_against_the_clusters_left_after_trained_links_were_dropped() -> None:
    raw = _sources(dbpedia=["d1", "d2"], forbes=["f1"], fullcontact=["x1"], upload=["u1"])
    trained = _scored(
        [
            ("d1", "f1", 0.9, "dbpedia__forbes"),
            ("f1", "x1", 0.8, "forbes__fullcontact"),
            ("d2", "x1", 0.5, "dbpedia__fullcontact"),
        ]
    )
    borrowed = _scored([("d2", "u1", 0.8, "dbpedia__upload"), ("x1", "u1", 0.6, "fullcontact__upload")])
    kept, dropped = cli.keep_one_record_per_source(raw, trained, borrowed)
    # d2-x1 is dropped (x1's cluster already has d1), so d2 is alone when u1 joins it; x1-u1 would then put d1 and d2
    # in one cluster. Had d2-x1 stayed, x1-u1 would have been a link inside one cluster, and kept.
    assert _links(kept) == {("d1", "f1"), ("f1", "x1"), ("d2", "u1")}
    assert dropped == {"dbpedia__fullcontact": 1, "fullcontact__upload": 1}


def test_no_trained_links_and_no_borrowed_links_keep_the_columns() -> None:
    raw = _sources(dbpedia=["d1"], forbes=["f1"])
    for borrowed in (None, _scored([])):
        kept, dropped = cli.keep_one_record_per_source(raw, _scored([]), borrowed)
        assert kept.empty and kept.columns.tolist() == ["id1", "id2", "score", "pair"]
        assert dropped == {}
    # Trained links alone work without borrowed ones
    kept, dropped = cli.keep_one_record_per_source(raw, _scored([("d1", "f1", 0.5, "dbpedia__forbes")]))
    assert _links(kept) == {("d1", "f1")} and dropped == {}


@pytest.mark.parametrize("rows", [[], [("0007", "NULL"), ("0007", "NULL"), ('x,"y', "Élodie\n2")]])
def test_candidate_parquet_keeps_string_ids_row_order_and_empty_schema(tmp_path, rows):
    columns = ["record_id_l", "record_id_r"]
    path = tmp_path / "candidates.parquet"
    cli.write_candidates(tmp_path, pd.DataFrame(rows, columns=columns))
    with duckdb.connect() as con:
        schema = con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [str(path)]).fetchall()
    assert [(name, kind) for name, kind, *_ in schema] == [(name, "VARCHAR") for name in columns]
    assert list(cli.read_candidates(path).itertuples(index=False, name=None)) == rows


def test_parquet_reads_only_the_named_file_and_uses_ids_from_its_columns(tmp_path):
    parent = tmp_path / "record_id_l=directory"
    for name in ("chunk-?", "chunk-1"):
        folder = parent / name
        folder.mkdir(parents=True)
        cli.write_candidates(folder, pd.DataFrame({"record_id_l": [name], "record_id_r": ["001"]}))
    got = cli.read_candidates(parent / "chunk-?" / "candidates.parquet")
    assert list(got.itertuples(index=False, name=None)) == [("chunk-?", "001")]
