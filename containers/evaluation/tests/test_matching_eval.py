import pandas as pd
import pytest

from trustmerge_eval.matching_eval import MembershipError, evaluate_membership, load_pairs


def _membership_from_true_pairs(pairs: pd.DataFrame) -> pd.DataFrame:
    """Clusters made from the labelled matches (records linked by a true pair end up in one cluster)."""
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for left, right in pairs.loc[pairs["label"], ["record_id_l", "record_id_r"]].itertuples(index=False):
        parent[find(left)] = find(right)
    return pd.DataFrame(
        [(x, "x", find(x)) for x in list(parent)], columns=["record_id", "source", "cluster_id"]
    )


def test_validation_pairs_load(bench) -> None:
    pairs = load_pairs(bench / "use cases/companies/base", "validation")
    assert len(pairs) > 0 and pairs["label"].any() and (~pairs["label"]).any()
    assert set(pairs["pair_file"]) == {"forbes_2_dbpedia", "forbes_2_fullcontact"}


def test_perfect_clusters_score_one(bench) -> None:
    task = bench / "use cases/companies/base"
    pairs = load_pairs(task, "validation")
    scores = evaluate_membership(_membership_from_true_pairs(pairs), task, "validation")
    overall = scores["overall"]
    # the validation pairs have 335 true matches; linking them joins no labelled non-match, so the score is exact
    assert overall["tp"] == overall["matches_in_gold"] == 335
    assert overall["fp"] == 0 and overall["fn"] == 0
    assert overall["precision"] == overall["recall"] == overall["f1"] == 1.0


def test_every_record_alone_finds_no_matches(bench) -> None:
    task = bench / "use cases/companies/base"
    pairs = load_pairs(task, "validation")
    ids = pd.unique(pairs[["record_id_l", "record_id_r"]].values.ravel())
    singletons = pd.DataFrame({"record_id": ids, "source": "x", "cluster_id": ids})
    scores = evaluate_membership(singletons, task, "validation")
    assert scores["overall"]["tp"] == 0 and scores["overall"]["recall"] == 0.0
    assert scores["labelled_records_in_membership"] == 1.0


def test_empty_cluster_ids_do_not_become_one_shared_cluster(bench) -> None:
    task = bench / "use cases/companies/base"
    pairs = load_pairs(task, "validation")
    ids = pd.unique(pairs[["record_id_l", "record_id_r"]].values.ravel())
    no_cluster = pd.DataFrame({"record_id": ids, "source": "x", "cluster_id": None})
    scores = evaluate_membership(no_cluster, task, "validation")
    assert scores["overall"]["tp"] == 0 and scores["overall"]["fp"] == 0


def test_a_record_listed_twice_is_an_error(bench) -> None:
    task = bench / "use cases/companies/base"
    twice = pd.DataFrame({"record_id": ["a", "a"], "source": "x", "cluster_id": ["1", "2"]})
    with pytest.raises(MembershipError, match="more than once"):
        evaluate_membership(twice, task, "validation")


def test_a_membership_without_cluster_ids_is_an_error(bench) -> None:
    task = bench / "use cases/companies/base"
    with pytest.raises(MembershipError, match="lacks the column"):
        evaluate_membership(pd.DataFrame({"record_id": ["a"], "source": ["x"]}), task, "validation")
