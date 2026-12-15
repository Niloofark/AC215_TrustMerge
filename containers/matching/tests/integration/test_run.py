"""The whole run on three small made-up sources: what fusion reads with --clusters pipeline."""

import json
import logging
import shutil
from collections.abc import Iterator
from pathlib import Path

import pandas as pd
import pytest
from splink.internals.dialects import DuckDBDialect

import cli

# Twelve companies every source has: name, country, city, industry, founded, assets, revenue, chief executive
COMPANIES = [
    ("Exelon", "United States", "Chicago", "Electric Utilities", 1999, 90e9, 34e9, "Dana Reyes"),
    ("Gannett", "United States", "McLean", "Publishing", 1923, 8e9, 5e9, "Sam Okafor"),
    ("Toyota Motor", "Japan", "Toyota City", "Automobiles", 1937, 380e9, 250e9, "Kenji Arata"),
    ("Royal Dutch Shell", "Netherlands", "The Hague", "Oil & Gas", 1907, 350e9, 400e9, "Pieter Vos"),
    ("Banco Santander", "Spain", "Santander", "Banks", 1857, 1500e9, 50e9, "Lucia Marin"),
    ("Siemens", "Germany", "Munich", "Industrial Conglomerates", 1847, 140e9, 90e9, "Jonas Keller"),
    ("Nestle", "Switzerland", "Vevey", "Food Products", 1866, 130e9, 95e9, "Elise Favre"),
    (
        "Samsung Electronics",
        "South Korea",
        "Suwon",
        "Technology Hardware",
        1969,
        220e9,
        200e9,
        "Min-jun Park",
    ),
    ("BHP Billiton", "Australia", "Melbourne", "Metals & Mining", 1885, 120e9, 45e9, "Grace Lowe"),
    ("Petrobras", "Brazil", "Rio de Janeiro", "Oil & Gas", 1953, 300e9, 140e9, "Rafael Costa"),
    ("Tata Steel", "India", "Mumbai", "Metals & Mining", 1907, 30e9, 20e9, "Arjun Mehta"),
    ("Unilever", "United Kingdom", "London", "Household Products", 1929, 60e9, 65e9, "Helen Shaw"),
]


def _dbpedia_id(name: str) -> str:
    return f"http://dbpedia.org/resource/{name.replace(' ', '_')}"


def _write_sources(normalized: Path) -> None:
    """The sources write the same companies differently and fill in different columns, as the real ones do:
    DBpedia and FullContact share city and key people, DBpedia and Forbes share assets and revenue."""
    dbpedia, forbes, fullcontact = [], [], []
    for i, (name, country, city, industry, founded, assets, revenue, ceo) in enumerate(COMPANIES):
        dbpedia.append(
            {
                "record_id": _dbpedia_id(name),
                "source": "dbpedia",
                "name": name,
                "country": country,
                "city": city,
                "founded": f"{founded}-01-01",
                "industry": industry,
                "assets": str(int(assets)),
                "revenue": str(int(revenue)),
                "keypeople": json.dumps([ceo]),
            }
        )
        forbes.append(
            {
                "record_id": f"forbes_{i}",
                "source": "forbes",
                "name": f"{name} Inc." if i % 3 == 0 else name,
                "country": country,
                "industry": industry,
                "assets": str(int(assets * 1.003)),
                "revenue": str(int(revenue * 0.998)),
            }
        )
        fullcontact.append(
            {
                "record_id": f"fullcontact_{i}",
                "source": "fullcontact",
                "name": name.upper() if i % 2 else name,
                "country": country,
                "city": city.lower(),
                "founded": str(founded),
                "industry": industry,
                "keypeople": json.dumps([ceo.upper() if i % 2 else ceo, "Chris Ford"]),
            }
        )
    # Only in Forbes: a company no other source has, and one that shares "Toyota" with Toyota Motor
    forbes.append(
        {
            "record_id": "forbes_zurich",
            "source": "forbes",
            "name": "Zurich Insurance",
            "country": "Switzerland",
            "industry": "Insurance",
            "assets": "400000000000",
            "revenue": "70000000000",
        }
    )
    forbes.append(
        {
            "record_id": "forbes_toyota_industries",
            "source": "forbes",
            "name": "Toyota Industries",
            "country": "Japan",
            "industry": "Machinery",
            "assets": "70000000000",
            "revenue": "25000000000",
        }
    )
    normalized.mkdir()
    for source, rows in (("dbpedia", dbpedia), ("forbes", forbes), ("fullcontact", fullcontact)):
        pd.DataFrame(rows).to_csv(normalized / f"{source}.csv", index=False)


@pytest.fixture(scope="module")
def restore_logging() -> Iterator[None]:
    """main() sets up logging for a run (to the screen and run.log); put the test session's back afterwards."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    for handler in root.handlers:
        if handler not in handlers:
            handler.close()
    root.handlers[:], root.level = handlers, level


@pytest.fixture(scope="module")
def normalized(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("matching") / "normalized"
    _write_sources(folder)
    return folder


def _match(normalized: Path, schema: Path, out: Path, *options: str) -> Path:
    # No labelled pairs here, so the read-only checks are skipped. The 12-company sources are far too small for
    # the size checks (they leave some levels untrained): 0 turns them off, so these tests run matching as it ran
    # before the checks
    cli.main(
        [
            "--normalized-dir",
            str(normalized),
            "--schema",
            str(schema),
            "--out-dir",
            str(out),
            "--labels-dir",
            str(out / "no-labels"),
            "--min-training-pairs",
            "0",
            *options,
        ]
    )
    return out


@pytest.fixture(scope="module")
def run(normalized: Path, schema: Path, restore_logging: None) -> Path:
    return _match(normalized, schema, normalized.parent / "default")


def _clusters(out: Path) -> set[frozenset[str]]:
    membership = pd.read_csv(out / "membership.csv", dtype=str)
    return set(membership.groupby("cluster_id")["record_id"].apply(frozenset))


def test_each_company_ends_up_in_one_cluster_and_the_rest_alone(run: Path) -> None:
    membership = pd.read_csv(run / "membership.csv", dtype=str)
    assert membership.columns.tolist() == ["record_id", "source", "cluster_id"]
    assert membership["record_id"].is_unique
    assert len(membership) == 3 * len(COMPANIES) + 2
    expected = {
        frozenset({_dbpedia_id(name), f"forbes_{i}", f"fullcontact_{i}"})
        for i, (name, *_) in enumerate(COMPANIES)
    }
    expected |= {frozenset({"forbes_zurich"}), frozenset({"forbes_toyota_industries"})}
    assert _clusters(run) == expected


def test_pairs_put_the_first_source_on_the_left(run: Path) -> None:
    pairs = pd.read_csv(run / "pairs.csv", dtype={"record_id_l": str, "record_id_r": str})
    assert pairs.columns.tolist() == ["record_id_l", "record_id_r", "match_probability"]
    assert pairs["match_probability"].between(cli.DEFAULT_CUTOFF, 1).all()
    # Fusion reads the probabilities rounded to 6 decimals
    text = (run / "pairs.csv").read_text().splitlines()[1:]
    assert all(len(line.rsplit(",", 1)[1].partition(".")[2]) <= 6 for line in text)
    source = pd.read_csv(run / "membership.csv", dtype=str).set_index("record_id")["source"]
    sides = set(zip(pairs["record_id_l"].map(source), pairs["record_id_r"].map(source), strict=False))
    # Sources are paired in alphabetical order, and each pair's left record comes from the first source
    assert sides == {("dbpedia", "forbes"), ("dbpedia", "fullcontact"), ("forbes", "fullcontact")}


def _pair_metrics(out: Path) -> dict:
    metrics = json.loads((out / "metrics.json").read_text())
    metrics.pop("validation_checks")
    return metrics


def test_each_pair_compares_the_columns_both_sources_have(run: Path) -> None:
    metrics = _pair_metrics(run)
    compared = {pair: m["compared_columns"] for pair, m in metrics.items()}
    # In schema order
    assert compared == {
        "dbpedia__forbes": ["name", "country", "industry", "assets", "revenue"],
        "dbpedia__fullcontact": ["name", "founded", "country", "city", "industry", "keypeople"],
        "forbes__fullcontact": ["name", "country", "industry"],
    }
    assert sorted(p.name for p in (run / "models").iterdir()) == [f"{pair}.json" for pair in sorted(metrics)]


def test_one_to_one_leaves_one_link_per_shared_company(run: Path) -> None:
    metrics = _pair_metrics(run)
    pairs = pd.read_csv(run / "pairs.csv", dtype=str)
    source = pd.read_csv(run / "membership.csv", dtype=str).set_index("record_id")["source"]
    written = (pairs["record_id_l"].map(source) + "__" + pairs["record_id_r"].map(source)).value_counts()
    for pair, m in metrics.items():
        assert m["cutoff"] == cli.DEFAULT_CUTOFF
        assert m["pairs_at_or_above_cutoff"] == written[pair]
        assert m["candidate_pairs"] >= written[pair]
        # Twelve companies are in both sources of every pair
        assert m["links_after_one_to_one"] == len(COMPANIES), pair
    # Toyota Industries scores against FullContact's Toyota Motor, so it is a candidate there; one-to-one drops it
    decoy = pairs[pairs["record_id_l"] == "forbes_toyota_industries"]
    assert decoy["record_id_r"].tolist() == ["fullcontact_2"]


def test_the_cutoff_decides_which_pairs_can_link(run: Path, normalized: Path, schema: Path) -> None:
    pairs = pd.read_csv(run / "pairs.csv")
    assert pairs["match_probability"].max() < 1  # so a cutoff of 1 links nothing
    out = _match(normalized, schema, normalized.parent / "cutoff_1", "--cutoff", "1")
    assert all(len(cluster) == 1 for cluster in _clusters(out))
    metrics = _pair_metrics(out)
    assert {pair: (m["cutoff"], m["links_after_one_to_one"]) for pair, m in metrics.items()} == {
        "dbpedia__forbes": (1.0, 0),
        "dbpedia__fullcontact": (1.0, 0),
        "forbes__fullcontact": (1.0, 0),
    }


def test_a_rerun_gives_the_same_files(run: Path, normalized: Path, schema: Path) -> None:
    again = _match(normalized, schema, normalized.parent / "again")
    for name in ("candidates.parquet", "pairs.csv", "membership.csv", "metrics.json"):
        assert (again / name).read_bytes() == (run / name).read_bytes(), name


def test_a_rerun_that_samples_for_u_gives_the_same_files(
    normalized: Path, schema: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restore_logging: None
) -> None:
    # Fewer than the smallest pair's 144 record pairs, so Splink samples instead of using every pair
    monkeypatch.setattr(cli, "U_SAMPLE_PAIRS", 60)
    clauses = []
    # Private Splink API that builds the sample clause; recheck it when Splink is upgraded
    sample_sql = DuckDBDialect.random_sample_sql

    def spy(self, proportion, *args, **kwargs):
        clauses.append(sample_sql(self, proportion, *args, **kwargs))
        return clauses[-1]

    monkeypatch.setattr(DuckDBDialect, "random_sample_sql", spy)
    first = _match(normalized, schema, tmp_path / "first")
    assert len(clauses) == 3 and all(
        f"REPEATABLE({cli.SEED})" in c for c in clauses
    )  # one seeded sample per pair
    assert json.loads((first / "manifest.json").read_text())["params"]["u_sample_pairs"] == 60
    second = _match(normalized, schema, tmp_path / "second")
    for name in ("candidates.parquet", "pairs.csv", "membership.csv", "metrics.json"):
        assert (second / name).read_bytes() == (first / name).read_bytes(), name


def test_the_stages_one_at_a_time_write_what_all_writes(run: Path, normalized: Path, schema: Path) -> None:
    out = normalized.parent / "stages"
    for stage in ("block", "score", "cluster"):
        _match(normalized, schema, out, stage)
    for name in ("candidates.parquet", "pairs.csv", "membership.csv", "metrics.json"):
        assert (out / name).read_bytes() == (run / name).read_bytes(), name


def test_an_old_csv_block_can_resume_and_then_upgrade(run, normalized, schema, tmp_path):
    out = tmp_path / "legacy"
    out.mkdir()
    blocked = json.loads((run / "block.json").read_text())
    assert blocked.pop("candidate_format") == "parquet"
    (out / "block.json").write_text(json.dumps(blocked))
    csv_path = out / "candidates.csv"
    parquet = out / "candidates.parquet"
    cli.read_candidates(run / parquet.name).to_csv(csv_path, index=False)
    parquet.write_bytes(b"stale file from another run")
    for stage in ("score", "cluster"):
        _match(normalized, schema, out, stage)
    for filename in ("pairs.csv", "membership.csv"):
        assert (out / filename).read_bytes() == (run / filename).read_bytes()
    outputs = json.loads((out / "manifest.json").read_text())["outputs"]
    assert outputs[str(csv_path)] == cli.sha256(csv_path)
    assert str(parquet) not in outputs
    _match(normalized, schema, out, "block")
    assert not csv_path.exists()
    assert parquet.read_bytes() == (run / parquet.name).read_bytes()


def test_cluster_alone_tries_a_stricter_cutoff_but_not_a_looser_one(
    run: Path, normalized: Path, schema: Path
) -> None:
    out = normalized.parent / "recluster"
    _match(normalized, schema, out)
    scored = (out / "pairs.csv").read_bytes()
    # A stricter cutoff reuses the scored pairs: pairs.csv is untouched, and nothing links at 1
    _match(normalized, schema, out, "cluster", "--cutoff", "1")
    assert (out / "pairs.csv").read_bytes() == scored
    assert all(len(cluster) == 1 for cluster in _clusters(out))
    # A looser one needs pairs that were never written
    with pytest.raises(ValueError, match=r"rerun `python cli\.py score --cutoff 0\.0001`"):
        _match(normalized, schema, out, "cluster", "--cutoff", "0.0001")


@pytest.mark.parametrize(
    ("ran", "stage", "earlier"), [(("block",), "score", "block"), (("block", "score"), "cluster", "score")]
)
def test_a_stage_refuses_sources_that_changed_since_the_stage_before(
    ran: tuple[str, ...],
    stage: str,
    earlier: str,
    normalized: Path,
    schema: Path,
    tmp_path: Path,
    restore_logging: None,
) -> None:
    folder = tmp_path / "normalized"
    shutil.copytree(normalized, folder)
    out = tmp_path / "out"
    for step in ran:
        _match(folder, schema, out, step)
    # A source changes (re-ingested, or an upload added) between the stages
    forbes = folder / "forbes.csv"
    forbes.write_text(forbes.read_text() + "forbes_99,forbes,Acme Corp,United States,Retail,,\n")
    with pytest.raises(ValueError, match=f"changed since `{earlier}` ran: rerun `python cli.py {earlier}`"):
        _match(folder, schema, out, stage)


def test_score_removes_models_of_pairs_that_no_longer_exist(
    run: Path, normalized: Path, schema: Path, tmp_path: Path
) -> None:
    out = tmp_path / "out"
    shutil.copytree(run, out)
    (out / "models" / "dbpedia__upload.json").write_text("{}")  # from a run with an upload source
    _match(normalized, schema, out, "score")
    assert sorted(p.name for p in (out / "models").iterdir()) == [
        "dbpedia__forbes.json",
        "dbpedia__fullcontact.json",
        "forbes__fullcontact.json",
    ]


def test_a_score_that_fails_keeps_the_earlier_models(
    run: Path, normalized: Path, schema: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "out"
    shutil.copytree(run, out)
    before = sorted(p.name for p in (out / "models").iterdir())
    assert before  # otherwise an empty folder would pass

    def broken(*args, **kwargs):
        raise KeyError("compared_columns")

    monkeypatch.setattr(cli, "train_and_score", broken)
    with pytest.raises(KeyError):
        _match(normalized, schema, out, "score")
    assert sorted(p.name for p in (out / "models").iterdir()) == before


def test_a_stage_without_the_earlier_files_says_which_to_run(normalized: Path, schema: Path) -> None:
    with pytest.raises(FileNotFoundError, match="run the earlier stage first"):
        _match(normalized, schema, normalized.parent / "empty", "score")


def test_metrics_record_how_each_pair_was_trained(run: Path) -> None:
    pairs = {p: m for p, m in json.loads((run / "metrics.json").read_text()).items() if "__" in p}
    assert len(pairs) == 3
    for pair, m in pairs.items():
        assert m["mode"] == "trained", pair
        assert m["reason"] is None
        assert len(m["training_pairs"]) == 2 and all(n > 0 for n in m["training_pairs"]), pair
        assert 0 < m["prior"] < 1
        assert isinstance(m["untrained_levels"], int)


def test_no_trainable_pair_stops_with_a_clear_message(
    normalized: Path, schema: Path, tmp_path: Path, restore_logging: None
) -> None:
    with pytest.raises(
        ValueError, match="no pair of sources could be trained: dbpedia__forbes: training pass 1"
    ):
        cli.main(
            [
                "--normalized-dir",
                str(normalized),
                "--schema",
                str(schema),
                "--out-dir",
                str(tmp_path / "o"),
                "--min-training-pairs",
                "1000",
            ]
        )


def test_metrics_count_the_links_dropped_to_keep_one_record_per_source(run: Path) -> None:
    pairs = {p: m for p, m in json.loads((run / "metrics.json").read_text()).items() if "__" in p}
    assert len(pairs) == 3
    for pair, m in pairs.items():
        assert isinstance(m["links_dropped_same_source"], int), pair
        assert m["links_dropped_same_source"] == 0, pair  # twelve clean companies: nothing chains


def test_a_weak_link_that_would_chain_two_companies_is_dropped_and_counted(
    run: Path, normalized: Path, schema: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "out"
    shutil.copytree(run, out)
    exelon = _dbpedia_id("Exelon")
    # What each pair's one-to-one step hands over, in the order the pairs are visited: Exelon's records link to each
    # other, Gannett's Forbes and FullContact records link, and a weak DBpedia-FullContact link would join the two
    links = iter(
        [[(exelon, "forbes_0", 0.9)], [(exelon, "fullcontact_1", 0.01)], [("forbes_1", "fullcontact_1", 0.9)]]
    )
    monkeypatch.setattr(
        cli, "one_to_one", lambda pairs, cutoff: pd.DataFrame(next(links), columns=["id1", "id2", "score"])
    )
    _match(normalized, schema, out, "cluster")
    metrics = json.loads((out / "metrics.json").read_text())
    assert {
        pair: metrics[pair]["links_dropped_same_source"]
        for pair in ("dbpedia__forbes", "dbpedia__fullcontact", "forbes__fullcontact")
    } == {"dbpedia__forbes": 0, "dbpedia__fullcontact": 1, "forbes__fullcontact": 0}
    # The 0.01 link is gone, so the two companies stay apart and every other record is alone
    linked = {exelon, "forbes_0", "forbes_1", "fullcontact_1"}
    alone = set(pd.read_csv(out / "membership.csv", dtype=str)["record_id"]) - linked
    assert _clusters(out) == {
        frozenset({exelon, "forbes_0"}),
        frozenset({"forbes_1", "fullcontact_1"}),
        *(frozenset({r}) for r in alone),
    }


def test_the_manifest_records_every_setting_that_decides_the_links(run: Path) -> None:
    params = json.loads((run / "manifest.json").read_text())["params"]
    assert params["cutoff"] == cli.DEFAULT_CUTOFF
    assert params["min_training_pairs"] == 0  # the tests' value
    assert params["borrowed_cutoff"] == cli.DEFAULT_BORROWED_CUTOFF
    assert params["match_share"] == cli.DEFAULT_MATCH_SHARE
