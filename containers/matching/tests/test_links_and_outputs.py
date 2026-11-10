"""Steps 5 to 7: the cutoff and one-to-one step, clusters, and the files fusion reads."""

import hashlib
import json
from pathlib import Path

import pandas as pd
import pytest

import cli


def _pairs(rows: list[tuple[str, str, float]]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=["id1", "id2", "score"])


def _links(kept: pd.DataFrame) -> set[tuple[str, str]]:
    return set(zip(kept["id1"], kept["id2"]))


def test_each_record_keeps_only_its_strongest_link() -> None:
    pairs = _pairs([("a2", "b1", 0.3), ("a1", "b2", 0.8), ("a1", "b1", 0.9)])
    # Strongest first: a1-b1 (0.9) is kept, so a1-b2 and a2-b1 lose and a2 stays unlinked.
    # Weakest first would keep a2-b1 and a1-b2 instead.
    assert _links(cli.one_to_one(pairs, cutoff=0.01)) == {("a1", "b1")}


def test_a_pair_at_the_cutoff_is_linked_and_one_below_it_is_not() -> None:
    pairs = _pairs([("a1", "b1", 0.5), ("a2", "b2", 0.4999), ("a3", "b3", 0.9)])
    assert _links(cli.one_to_one(pairs, cutoff=0.5)) == {("a1", "b1"), ("a3", "b3")}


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
    assert dict(zip(membership["record_id"], membership["source"]))["x1"] == "fullcontact"


def test_cluster_ids_do_not_depend_on_input_order() -> None:
    raw = _sources(dbpedia=["d1", "d2"], forbes=["f1", "f2"])
    links = pd.DataFrame({"id1": ["d1", "d2"], "id2": ["f2", "f1"]})
    first = cli.build_clusters(raw, links)
    # Forbes first: numbering clusters in the order records are read would make f1's cluster (with d2) c00000
    again = cli.build_clusters(dict(reversed(list(raw.items()))), links.iloc[::-1])
    pd.testing.assert_frame_equal(first.reset_index(drop=True), again.reset_index(drop=True))
    assert _clusters(first) == {"c00000": ["d1", "f2"], "c00001": ["d2", "f1"]}


def test_without_links_every_record_is_its_own_cluster() -> None:
    membership = cli.build_clusters(_sources(dbpedia=["d1"], forbes=["f1", "f2"]),
                                    pd.DataFrame(columns=["id1", "id2"]))
    assert membership["record_id"].tolist() == ["d1", "f1", "f2"]
    assert membership["cluster_id"].tolist() == ["c00000", "c00001", "c00002"]


def test_outputs_use_fusions_column_names_and_record_where_they_came_from(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_SHA", "abc123")
    source = tmp_path / "forbes.csv"
    source.write_text("record_id,source\nf1,forbes\n")
    pairs = pd.DataFrame({"id1": ["d2", "d1"], "id2": ["f1", "f2"], "score": [0.12345678, 0.9]})
    membership = pd.DataFrame({"record_id": ["d1", "f2"], "source": ["dbpedia", "forbes"],
                               "cluster_id": ["c00000", "c00000"]})
    metrics = {"dbpedia__forbes": {"cutoff": 0.2, "links_after_one_to_one": 1}}
    out = tmp_path / "out"
    cli.write_outputs(out, pairs, membership, metrics, {}, [source], 0.2)

    written = pd.read_csv(out / "pairs.csv")
    # The names fusion reads with --clusters pipeline; sorted by record, probabilities to 6 decimals
    assert written.columns.tolist() == ["record_id_l", "record_id_r", "match_probability"]
    assert written.values.tolist() == [["d1", "f2", 0.9], ["d2", "f1", 0.123457]]
    pd.testing.assert_frame_equal(pd.read_csv(out / "membership.csv"), membership)
    assert json.loads((out / "metrics.json").read_text()) == metrics

    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["git_sha"] == "abc123"
    assert manifest["params"]["cutoff"] == 0.2
    assert manifest["params"]["min_pair_probability"] == cli.MIN_PAIR_PROBABILITY
    assert manifest["inputs"] == {str(source): hashlib.sha256(source.read_bytes()).hexdigest()}
    assert manifest["outputs"] == {str(out / name): hashlib.sha256((out / name).read_bytes()).hexdigest()
                                   for name in ("pairs.csv", "membership.csv", "metrics.json")}


def test_a_borrowed_link_never_gives_a_company_two_records_of_one_source() -> None:
    raw = _sources(dbpedia=["d1", "d2"], forbes=["f1", "f2"], upload=["u1"])
    trained = _pairs([("d1", "f1", 0.9), ("d2", "f2", 0.9)])
    borrowed = pd.DataFrame({"id1": ["d1", "f2"], "id2": ["u1", "u1"], "score": [0.8, 0.7],
                             "pair": ["dbpedia__upload", "forbes__upload"]})
    accepted, dropped = cli.add_borrowed_links(raw, trained, borrowed)
    # u1 joins d1's company (d1, f1); joining f2 as well would put f1 and f2 in one company
    assert accepted[["id1", "id2"]].values.tolist() == [["d1", "u1"]]
    assert dropped == {"forbes__upload": 1}


def test_borrowed_links_may_join_records_of_different_sources() -> None:
    raw = _sources(dbpedia=["d1"], forbes=["f1"], upload=["u1"])
    borrowed = pd.DataFrame({"id1": ["d1", "f1"], "id2": ["u1", "u1"], "score": [0.8, 0.7],
                             "pair": ["dbpedia__upload", "forbes__upload"]})
    accepted, dropped = cli.add_borrowed_links(raw, _pairs([]), borrowed)
    assert len(accepted) == 2 and dropped == {}
