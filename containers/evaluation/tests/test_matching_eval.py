import pandas as pd

from trustmerge_eval.matching_eval import evaluate_membership, load_pairs


def _membership_from_true_pairs(pairs: pd.DataFrame) -> pd.DataFrame:
    """Clusters made from the labelled matches (records linked by a true pair end up in one cluster)."""
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for l, r in pairs.loc[pairs["label"], ["record_id_l", "record_id_r"]].itertuples(index=False):
        parent[find(l)] = find(r)
    return pd.DataFrame([(x, "x", find(x)) for x in list(parent)], columns=["record_id", "source", "cluster_id"])


def test_validation_pairs_load(bench):
    pairs = load_pairs(bench / "use cases/companies/base", "validation")
    assert len(pairs) > 0 and pairs["label"].any() and (~pairs["label"]).any()
    assert set(pairs["pair_file"]) == {"forbes_2_dbpedia", "forbes_2_fullcontact"}


def test_perfect_clusters_score_one(bench):
    task = bench / "use cases/companies/base"
    pairs = load_pairs(task, "validation")
    scores = evaluate_membership(_membership_from_true_pairs(pairs), task, "validation")
    assert scores["overall"]["recall"] == 1.0
    # linking all true pairs can also join a few labelled non-matches (one record matched to two others)
    assert scores["overall"]["precision"] >= 0.95


def test_every_record_alone_finds_no_matches(bench):
    task = bench / "use cases/companies/base"
    pairs = load_pairs(task, "validation")
    ids = pd.unique(pairs[["record_id_l", "record_id_r"]].values.ravel())
    singletons = pd.DataFrame({"record_id": ids, "source": "x", "cluster_id": ids})
    scores = evaluate_membership(singletons, task, "validation")
    assert scores["overall"]["tp"] == 0 and scores["overall"]["recall"] == 0.0
    assert scores["labelled_records_in_membership"] == 1.0
