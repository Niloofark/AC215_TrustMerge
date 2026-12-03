import pandas as pd
import pytest

from trustmerge_eval.matching_eval import MembershipError, evaluate_membership


def test_a_record_listed_twice_is_an_error(tmp_path) -> None:
    twice = pd.DataFrame({"record_id": ["a", "a"], "source": "x", "cluster_id": ["1", "2"]})
    with pytest.raises(MembershipError, match="more than once"):
        evaluate_membership(twice, tmp_path, "validation")


def test_a_membership_without_cluster_ids_is_an_error(tmp_path) -> None:
    with pytest.raises(MembershipError, match="lacks the column"):
        evaluate_membership(pd.DataFrame({"record_id": ["a"], "source": ["x"]}), tmp_path, "validation")
