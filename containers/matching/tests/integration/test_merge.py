"""`cli.py merge`: the chunks of one upload, matched apart, become one result."""

import hashlib
import itertools
import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
import pytest
from test_borrowed import UPLOAD, _write_upload
from test_run import _match, _write_sources, restore_logging  # noqa: F401 (the fixture)

import cli

pytestmark = pytest.mark.usefixtures("restore_logging")

FIXTURES = Path(__file__).parents[1] / "fixtures" / "merge" / "normalized"
SOURCES = ("dbpedia", "forbes", "fullcontact", "upload")
PAIRS = [f"{a}__{b}" for a, b in itertools.combinations(SOURCES, 2)]
OUTPUTS = ("membership.csv", "pairs.csv", "metrics.json", "merge.json", "manifest.json")


@dataclass
class Spec:
    """What one chunk's `all` run left: its upload records, the pairs it scored and how it scored each pair."""

    ids: list[str]
    pairs: list[tuple[str, str, float]] = field(default_factory=list)  # with an upload record
    bench: list[tuple[str, str, float]] = field(default_factory=list)  # between benchmark records
    modes: dict[str, str] = field(default_factory=dict)  # pair of sources -> trained, borrowed or skipped
    jev: list[tuple[str, str, float]] | None = None


@dataclass
class Job:
    root: Path
    schema: Path
    chunks: list[Path]

    @property
    def normalized(self) -> Path:
        return self.root / "normalized"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_rows(path: Path, rows: list[tuple[str, str, float]]) -> None:
    frame = pd.DataFrame(rows, columns=cli.PAIR_COLUMNS).sort_values(["record_id_l", "record_id_r"])
    frame.to_csv(path, index=False)


def _score_info(mode: str) -> dict:
    if mode == "skipped":
        return {
            "mode": mode,
            "reason": "upload has no record with a name",
            "training_pairs": None,
            "prior": None,
        }
    if mode == "borrowed":
        return {"mode": mode, "borrowed_from": "dbpedia__forbes", "training_pairs": [37, 20], "prior": 0.25}
    return {"mode": mode, "training_pairs": [100, 80], "prior": 0.01}


def _upload_rows(ids: list[str]) -> pd.DataFrame:
    upload = pd.read_csv(FIXTURES / "upload.csv", dtype=str)
    return upload[upload["record_id"].isin(ids)]


def _build_chunk(job: Path, schema: Path, name: str, spec: Spec) -> Path:
    """A chunk folder as `all` leaves it. membership.csv comes from the real `cluster` stage."""
    folder = job / "chunks" / name
    normalized, matching = folder / "normalized", folder / "matching"
    normalized.mkdir(parents=True)
    matching.mkdir()
    for source in SOURCES[:-1]:
        shutil.copy(FIXTURES / f"{source}.csv", normalized)
    _upload_rows(spec.ids).to_csv(normalized / "upload.csv", index=False)
    _write_rows(matching / "pairs.csv", spec.bench + spec.pairs)
    if spec.jev is not None:
        _write_rows(matching / "jev_pairs.csv", spec.jev)
    inputs = {"target_schema.json": _sha(schema)} | {
        f"{s}.csv": _sha(normalized / f"{s}.csv") for s in SOURCES
    }
    score = {
        "cutoff": cli.DEFAULT_CUTOFF,
        "min_training_pairs": 0,
        "match_share": 1.0,
        "inputs": inputs,
        "pairs": {p: _score_info(spec.modes.get(p, "trained")) for p in PAIRS},
        "check": None,
    }
    (matching / "score.json").write_text(json.dumps(score))
    (matching / "block.json").write_text(json.dumps({"inputs": inputs, "pairs": {}, "check": None}))
    (matching / "candidates.csv").write_text("record_id_l,record_id_r\n")
    cli.main(
        [
            *("cluster", "--normalized-dir", str(normalized), "--schema", str(schema)),
            *("--out-dir", str(matching), "--labels-dir", str(job / "no-labels")),
        ]
    )
    return folder


def make_job(
    tmp_path: Path, schema: Path, specs: dict[str, Spec], upload_ids: list[str] | None = None
) -> Job:
    """The chunks, and the whole upload's normalized folder (by default the chunks' records together)."""
    chunks = [_build_chunk(tmp_path, schema, name, spec) for name, spec in specs.items()]
    normalized = tmp_path / "normalized"
    normalized.mkdir()
    for source in SOURCES[:-1]:
        shutil.copy(FIXTURES / f"{source}.csv", normalized)
    _upload_rows(upload_ids or [i for spec in specs.values() for i in spec.ids]).to_csv(
        normalized / "upload.csv", index=False
    )
    return Job(tmp_path, schema, chunks)


def merge(job: Job, *options: str, reverse: bool = False, out: str = "merged") -> Path:
    chunks = reversed(job.chunks) if reverse else job.chunks
    cli.main(
        [
            *("merge", "--chunk-dirs", *map(str, chunks), "--added-source", "upload"),
            *("--normalized-dir", str(job.normalized), "--schema", str(job.schema)),
            *("--labels-dir", str(job.root / "no-labels"), "--out-dir", str(job.root / out)),
            *options,
        ]
    )
    return job.root / out


def assert_exit_2(job: Job, capsys: pytest.CaptureFixture[str], message: str, *options: str) -> None:
    capsys.readouterr()
    with pytest.raises(SystemExit) as exit_:
        merge(job, *options)
    assert exit_.value.code == 2
    assert message in capsys.readouterr().err
    assert not (job.root / "merged" / "membership.csv").exists()


def clusters(out: Path) -> set[frozenset[str]]:
    membership = pd.read_csv(out / "membership.csv", dtype=str)
    return set(membership.groupby("cluster_id")["record_id"].apply(frozenset))


def read(out: Path, name: str) -> dict:
    return json.loads((out / name).read_text())


def competing_job(tmp_path: Path, schema: Path, jev: bool = False) -> Job:
    """The chunks link upload:1 and upload:2 to d1, upload:3 and upload:4 to d3 (both at one score)."""
    return make_job(
        tmp_path,
        schema,
        {
            "000": Spec(
                ids=["upload:1", "upload:3"],
                pairs=[("d1", "upload:1", 0.9), ("d3", "upload:3", 0.7)],
                bench=[("d2", "f2", 0.8)],
                jev=[("d4", "upload:1", 0.9)] if jev else None,
            ),
            "001": Spec(
                ids=["upload:2", "upload:4"],
                pairs=[("d1", "upload:2", 0.8), ("d2", "upload:2", 0.6), ("d3", "upload:4", 0.7)],
                bench=[("d2", "f2", 0.8)],
                jev=[("d4", "upload:2", 0.6), ("x2", "upload:2", 0.7)] if jev else None,
            ),
        },
    )


@pytest.fixture(scope="module")
def all_run(schema: Path, tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """`all` on the three made-up sources plus an upload that borrows a model: (normalized folder, output)."""
    folder = tmp_path_factory.mktemp("all") / "normalized"
    _write_sources(folder)
    _write_upload(folder, UPLOAD)
    return folder, _match(folder, schema, folder.parent / "out")


def test_one_chunk_merged_gives_what_all_gives(
    all_run: tuple[Path, Path], schema: Path, tmp_path: Path
) -> None:
    normalized, out_all = all_run
    chunk = tmp_path / "chunks" / "000"
    chunk.mkdir(parents=True)
    shutil.copytree(normalized, chunk / "normalized")
    shutil.copytree(out_all, chunk / "matching")
    job = Job(tmp_path, schema, [chunk])
    shutil.copytree(normalized, job.normalized)
    out = merge(job)
    for name in ("membership.csv", "pairs.csv"):
        assert (out / name).read_bytes() == (out_all / name).read_bytes(), name
    # An upload record really joined a company, so the files are not just alike by being empty
    membership = pd.read_csv(out / "membership.csv", dtype=str)
    size = membership.groupby("cluster_id")["record_id"].transform("size")
    assert (size[membership["source"] == "upload"] > 1).any()
    # Where merge reports what `all` reports, the two agree
    metrics, expected = read(out, "metrics.json"), read(out_all, "metrics.json")
    assert set(metrics) - {"validation_checks"} == set(expected) - {"validation_checks"}
    for pair in set(expected) - {"validation_checks"}:
        for key in ("mode", "borrowed_from", "cutoff", "prior", "training_pairs", "links_after_one_to_one"):
            assert metrics[pair].get(key) == expected[pair].get(key), (pair, key)
        for key in ("links_dropped_same_source", "borrowed_links_dropped"):
            assert metrics[pair].get(key) == expected[pair].get(key), (pair, key)
    assert read(out, "merge.json") == {
        "chunks": 1,
        "links_dropped_one_to_one_cross_chunk": 0,
        "links_dropped_one_per_source_cross_chunk": 0,
        "benchmark_pairs_differing": 0,
        "benchmark_pair_keys_differing": 0,
    }


def test_two_chunks_that_link_one_record_leave_it_to_the_stronger_link(tmp_path: Path, schema: Path) -> None:
    job = competing_job(tmp_path, schema)
    out = merge(job)
    assert clusters(out) == {
        frozenset({"d1", "upload:1"}),  # 0.9 beats upload:2's 0.8
        frozenset({"d2", "f2", "upload:2"}),  # the loser takes its next best, which a chunk alone would not
        frozenset({"d3", "upload:3"}),  # one score for both: the smaller record IDs win
        frozenset({"d4"}),
        frozenset({"f1"}),
        frozenset({"f3"}),
        frozenset({"x1"}),
        frozenset({"x2"}),
        frozenset({"upload:4"}),
    }
    assert read(out, "merge.json")["links_dropped_one_to_one_cross_chunk"] == 2  # d1-upload:2 and d3-upload:4
    assert not (out / "jev_pairs.csv").exists()


def test_the_order_of_the_chunks_does_not_change_a_file(tmp_path: Path, schema: Path) -> None:
    job = competing_job(tmp_path, schema, jev=True)
    out = merge(job)
    files = (*OUTPUTS, "jev_pairs.csv")
    first = {name: (out / name).read_bytes() for name in files}
    merge(job, reverse=True)
    assert {name: (out / name).read_bytes() for name in files} == first


def test_no_cluster_holds_two_records_of_one_source(tmp_path: Path, schema: Path) -> None:
    # Alone, chunk 000 joins d1 and f1 (a weak benchmark link) with upload:1, and chunk 001 does the same with
    # upload:2. Together that cluster would hold two upload records
    job = make_job(
        tmp_path,
        schema,
        {
            "000": Spec(ids=["upload:1"], pairs=[("f1", "upload:1", 0.9)], bench=[("d1", "f1", 0.3)]),
            "001": Spec(ids=["upload:2"], pairs=[("d1", "upload:2", 0.8)], bench=[("d1", "f1", 0.3)]),
        },
    )
    for chunk in job.chunks:
        alone = pd.read_csv(chunk / "matching" / "membership.csv", dtype=str).set_index("record_id")[
            "cluster_id"
        ]
        assert alone["d1"] == alone["f1"]
    out = merge(job)
    membership = pd.read_csv(out / "membership.csv", dtype=str)
    assert membership["record_id"].is_unique
    assert membership.groupby(["cluster_id", "source"]).size().max() == 1
    assert frozenset({"f1", "upload:1"}) in clusters(out)
    assert frozenset({"d1", "upload:2"}) in clusters(out)
    assert read(out, "merge.json")["links_dropped_one_per_source_cross_chunk"] == 1  # d1-f1


def test_a_chunk_matched_on_other_benchmark_sources_exits_2(
    tmp_path: Path, schema: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    job = competing_job(tmp_path, schema)
    score_file = job.chunks[1] / "matching" / "score.json"
    score = json.loads(score_file.read_text())
    score["inputs"]["forbes.csv"] = hashlib.sha256(b"another forbes").hexdigest()
    score_file.write_text(json.dumps(score))
    assert_exit_2(job, capsys, f"{job.chunks[1]} was matched on other forbes.csv")


def test_other_benchmark_pair_keys_in_one_chunk_use_chunk_000s_and_are_counted(
    tmp_path: Path, schema: Path
) -> None:
    job = make_job(
        tmp_path,
        schema,
        {
            "000": Spec(ids=["upload:1"], bench=[("d1", "f1", 0.5), ("d3", "f3", 0.5)]),
            # Has d2-f2, which chunk 000 does not, and lacks d3-f3, which it does
            "001": Spec(ids=["upload:2"], bench=[("d1", "f1", 0.5), ("d2", "f2", 0.5)]),
        },
    )
    out = merge(job)
    assert read(out, "merge.json")["benchmark_pair_keys_differing"] == 2
    assert read(out, "merge.json")["benchmark_pairs_differing"] == 0
    assert (out / "pairs.csv").read_text().splitlines()[1:] == ["d1,f1,0.5", "d3,f3,0.5"]
    assert {frozenset({"d1", "f1"}), frozenset({"d3", "f3"})} <= clusters(out)
    assert frozenset({"d2"}) in clusters(out)


@pytest.mark.parametrize("missing", ["matching/score.json", "matching/pairs.csv", "normalized/upload.csv"])
def test_a_chunk_file_that_is_missing_exits_2(
    missing: str, tmp_path: Path, schema: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    job = competing_job(tmp_path, schema)
    (job.chunks[1] / missing).unlink()
    assert_exit_2(
        job, capsys, f"{job.chunks[1] / missing} not found: run `python cli.py all` on the chunk first"
    )


def test_a_chunk_membership_file_that_is_missing_exits_2(
    tmp_path: Path, schema: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    job = competing_job(tmp_path, schema)
    (job.chunks[0] / "matching" / "membership.csv").unlink()
    assert_exit_2(job, capsys, f"{job.chunks[0] / 'matching' / 'membership.csv'} not found")


def test_a_cutoff_below_the_one_the_chunks_were_scored_at_exits_2(
    tmp_path: Path, schema: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    job = competing_job(tmp_path, schema)
    assert_exit_2(
        job,
        capsys,
        f"--cutoff 0.0001 is below the 0.001 that {job.chunks[0]} was scored at",
        "--cutoff",
        "0.0001",
    )


def test_an_added_source_that_is_not_a_source_exits_2(
    tmp_path: Path, schema: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    job = competing_job(tmp_path, schema)
    assert_exit_2(
        job, capsys, f"--added-source nope is not a source in {job.normalized}", "--added-source", "nope"
    )


@pytest.mark.parametrize(
    ("second", "whole", "message"),
    [
        (
            ["upload:2", "upload:3"],
            None,
            "1 upload record IDs appear more than once across the chunks, such as upload:2",
        ),
        (["upload:3"], ["upload:1", "upload:2", "upload:3", "upload:4"], "miss 1 of its 4"),
    ],
)
def test_upload_records_that_do_not_split_cleanly_exit_2(
    second: list[str],
    whole: list[str] | None,
    message: str,
    tmp_path: Path,
    schema: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    job = make_job(
        tmp_path,
        schema,
        {"000": Spec(ids=["upload:1", "upload:2"]), "001": Spec(ids=second)},
        upload_ids=whole,
    )
    assert_exit_2(job, capsys, message)


def test_an_upload_changed_since_the_chunks_ran_exits_2(
    tmp_path: Path, schema: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    job = competing_job(tmp_path, schema)
    whole = job.normalized / "upload.csv"
    whole.write_text(whole.read_text().replace("Alpha Industries Group", "Alpha Industries Inc"))
    assert_exit_2(job, capsys, f"the upload records in {job.chunks[0]} are not those of the whole upload.csv")


def test_a_chunk_whose_upload_file_is_not_the_one_it_was_matched_on_exits_2(
    tmp_path: Path, schema: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    job = competing_job(tmp_path, schema)
    edited = job.chunks[1] / "normalized" / "upload.csv"
    edited.write_text(edited.read_text().replace("Beta Holdings Group", "Beta Holdings Inc"))
    assert_exit_2(job, capsys, f"{edited} is not the upload.csv that {job.chunks[1]} was matched on")


@pytest.mark.parametrize("file", ["pairs.csv", "jev_pairs.csv"])
def test_a_pair_that_names_another_chunks_upload_record_exits_2(
    file: str, tmp_path: Path, schema: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = [("d1", "upload:2", 0.9)]  # upload:2 is chunk 001's
    first = Spec(ids=["upload:1"], pairs=rows) if file == "pairs.csv" else Spec(ids=["upload:1"], jev=rows)
    job = make_job(
        tmp_path,
        schema,
        {"000": first, "001": Spec(ids=["upload:2"], jev=[] if file == "jev_pairs.csv" else None)},
    )
    assert_exit_2(
        job,
        capsys,
        f"{job.chunks[0] / 'matching' / file}: 1 pairs name upload records not in this chunk, such as upload:2",
    )


def test_in_a_jev_run_jev_decides_the_upload_links_and_pairs_keep_splinks_probabilities(
    tmp_path: Path, schema: Path
) -> None:
    job = make_job(
        tmp_path,
        schema,
        {
            # Splink links upload:1 to d1 at 0.6, but Jev scored that pair at 0.3: under 0.5, so no link
            "000": Spec(
                ids=["upload:1"],
                pairs=[("d1", "upload:1", 0.6)],
                bench=[("d2", "f2", 0.8)],
                modes={"dbpedia__upload": "borrowed"},
                jev=[("d1", "upload:1", 0.3)],
            ),
            "001": Spec(
                ids=["upload:2", "upload:3"],
                # Jev has no row for upload:2 and d3, so Splink's 0.9 makes no link. Splink's f2-upload:3 is
                # in this chunk's own clusters, but Jev's f2 link is the one the merge drops in step 6
                pairs=[("d3", "upload:2", 0.9), ("f2", "upload:3", 0.9)],
                bench=[("d2", "f2", 0.8)],
                jev=[
                    ("d1", "upload:2", 0.95),
                    ("x1", "upload:2", 0.7),
                    ("x2", "upload:2", 0.4),  # under 0.5
                    ("d4", "upload:3", 0.9),
                    ("f2", "upload:3", 0.7),  # would put d4 and d2 (linked to f2 by Splink) in one cluster
                ],
            ),
        },
    )
    out = merge(job)
    found = clusters(out)
    assert frozenset({"upload:1"}) in found  # Splink's link, which Jev scored under 0.5, is not in a cluster
    assert frozenset({"d1", "upload:1"}) not in found
    assert frozenset({"d1", "upload:2", "x1"}) in found
    assert frozenset({"d3"}) in found  # Splink's link, which Jev never scored, is not in a cluster
    assert frozenset({"d2", "f2"}) in found  # the Splink link between benchmark records stays
    assert frozenset({"d4", "upload:3"}) in found  # Jev's f2 link to upload:3 would join d4 and d2: dropped
    assert frozenset({"x2"}) in found
    # pairs.csv keeps every Splink pair, linked or not, with Splink's probability
    assert (out / "pairs.csv").read_text() == (
        "record_id_l,record_id_r,match_probability\nd1,upload:1,0.6\nd2,f2,0.8\nd3,upload:2,0.9\nf2,upload:3,0.9\n"
    )
    assert (out / "jev_pairs.csv").read_text() == (
        "record_id_l,record_id_r,match_probability\n"
        "d1,upload:1,0.3\nd1,upload:2,0.95\nd4,upload:3,0.9\nf2,upload:3,0.7\nx1,upload:2,0.7\nx2,upload:2,0.4\n"
    )
    metrics = read(out, "metrics.json")
    assert metrics["dbpedia__forbes"]["links_after_one_to_one"] == 1
    for name in ("dbpedia__upload", "forbes__upload", "fullcontact__upload"):
        assert "links_after_one_to_one" not in metrics[name]  # Splink makes no links with the upload here
    # Jev decided these pairs, so fusion must not read them as borrowed; Splink's own values are kept
    for name in ("dbpedia__upload", "forbes__upload", "fullcontact__upload"):
        assert (metrics[name]["mode"], metrics[name]["cutoff"]) == ("jev", 0.5), name
    assert (metrics["dbpedia__upload"]["splink_mode"], metrics["dbpedia__upload"]["splink_cutoff"]) == (
        "mixed",
        "mixed",
    )
    assert (metrics["forbes__upload"]["splink_mode"], metrics["forbes__upload"]["splink_cutoff"]) == (
        "trained",
        0.001,
    )
    assert "splink_mode" not in metrics["dbpedia__forbes"]
    # Only benchmark links count here: the chunk's own clusters were built on Splink's upload links
    assert read(out, "merge.json")["links_dropped_one_per_source_cross_chunk"] == 0
    assert metrics["dbpedia__upload"]["jev"] == {
        "cutoff": 0.5,
        "links_after_one_to_one": 2,
        "links_dropped_same_source": 0,
    }
    assert metrics["forbes__upload"]["jev"]["links_after_one_to_one"] == 1
    assert metrics["forbes__upload"]["jev"]["links_dropped_same_source"] == 1
    assert metrics["fullcontact__upload"]["jev"]["links_after_one_to_one"] == 1


def test_a_jev_run_that_found_no_pairs_still_writes_jev_pairs_csv(tmp_path: Path, schema: Path) -> None:
    job = make_job(
        tmp_path,
        schema,
        {"000": Spec(ids=["upload:1"], jev=[]), "001": Spec(ids=["upload:2"], jev=[])},
    )
    out = merge(job)
    assert (out / "jev_pairs.csv").read_text() == "record_id_l,record_id_r,match_probability\n"
    assert read(out, "metrics.json")["dbpedia__upload"]["jev"]["links_after_one_to_one"] == 0


def test_the_mode_is_mixed_when_chunks_score_a_pair_differently(tmp_path: Path, schema: Path) -> None:
    job = make_job(
        tmp_path,
        schema,
        {
            "000": Spec(
                ids=["upload:1"],
                pairs=[("d1", "upload:1", 0.2), ("f1", "upload:1", 0.7)],
                modes={"dbpedia__upload": "trained", "forbes__upload": "borrowed"},
            ),
            "001": Spec(
                ids=["upload:2"],
                pairs=[("d2", "upload:2", 0.2), ("f2", "upload:2", 0.7)],
                modes={"dbpedia__upload": "borrowed", "forbes__upload": "borrowed"},
            ),
        },
    )
    metrics = read(merge(job), "metrics.json")
    assert {p: metrics[p]["mode"] for p in ("dbpedia__forbes", "dbpedia__upload", "forbes__upload")} == {
        "dbpedia__forbes": "trained",
        "dbpedia__upload": "mixed",
        "forbes__upload": "borrowed",
    }
    mixed = metrics["dbpedia__upload"]
    assert (mixed["cutoff"], mixed["prior"], mixed["borrowed_from"]) == ("mixed", "mixed", "dbpedia__forbes")
    assert mixed["training_pairs"] == [100 + 37, 80 + 20]
    assert [(c["chunk"], c["mode"], c["cutoff"]) for c in mixed["chunks"]] == [
        ("000", "trained", 0.001),
        ("001", "borrowed", 0.5),
    ]
    assert metrics["forbes__upload"]["cutoff"] == 0.5
    # The benchmark pair has chunk 000's entry only
    assert [c["chunk"] for c in metrics["dbpedia__forbes"]["chunks"]] == ["000"]


def test_each_chunks_mode_cutoff_applies_to_its_own_links(tmp_path: Path, schema: Path) -> None:
    # 0.2 passes the cutoff for the trained mode (--cutoff, 0.001) and fails the one for the borrowed mode (0.5)
    job = make_job(
        tmp_path,
        schema,
        {
            "000": Spec(ids=["upload:1"], pairs=[("d1", "upload:1", 0.2)]),
            "001": Spec(
                ids=["upload:2", "upload:4"],
                pairs=[("d2", "upload:2", 0.2), ("d3", "upload:4", 0.7)],
                modes={"dbpedia__upload": "borrowed"},
            ),
        },
    )
    out = merge(job)
    assert frozenset({"d1", "upload:1"}) in clusters(out)  # kept: 0.2 passes 0.001 (chunk 000 is trained)
    assert frozenset({"d3", "upload:4"}) in clusters(out)  # kept: 0.7 passes 0.5
    assert frozenset({"d2"}) in clusters(out)  # dropped: 0.2 is under 0.5 (chunk 001 is borrowed)
    assert frozenset({"upload:2"}) in clusters(out)
    # Every scored pair is written, linked or not
    assert len(pd.read_csv(out / "pairs.csv")) == 3


def test_a_chunk_that_skipped_a_pair_adds_no_links_and_does_not_make_it_mixed(
    tmp_path: Path, schema: Path
) -> None:
    job = make_job(
        tmp_path,
        schema,
        {
            "000": Spec(
                ids=["upload:1"],
                pairs=[("d1", "upload:1", 0.9)],
                modes={"dbpedia__upload": "borrowed", "fullcontact__upload": "skipped"},
            ),
            # Matching writes no pairs for a skipped pair; a stray row here must not link either
            "001": Spec(
                ids=["upload:2"],
                pairs=[("d2", "upload:2", 0.9)],
                modes={"dbpedia__upload": "skipped", "fullcontact__upload": "skipped"},
            ),
        },
    )
    out = merge(job)
    assert frozenset({"d1", "upload:1"}) in clusters(out)
    assert frozenset({"d2"}) in clusters(out)
    assert frozenset({"upload:2"}) in clusters(out)
    metrics = read(out, "metrics.json")
    assert metrics["dbpedia__upload"]["mode"] == "borrowed"
    assert [c["mode"] for c in metrics["dbpedia__upload"]["chunks"]] == ["borrowed", "skipped"]
    assert metrics["dbpedia__upload"]["links_after_one_to_one"] == 1
    assert metrics["fullcontact__upload"]["mode"] == "skipped"
    assert "links_after_one_to_one" not in metrics["fullcontact__upload"]


def test_benchmark_scores_that_differ_between_chunks_pass_and_chunk_000s_are_used(
    tmp_path: Path, schema: Path
) -> None:
    job = make_job(
        tmp_path,
        schema,
        {
            "000": Spec(
                ids=["upload:1"], bench=[("d1", "f1", 0.5), ("d2", "f2", 0.5), ("d3", "f3", 0.123456)]
            ),
            "001": Spec(
                ids=["upload:2"],
                bench=[("d1", "f1", 0.500000001), ("d2", "f2", 0.51), ("d3", "f3", 0.123457)],
            ),
        },
    )
    out = merge(job)
    # d2-f2 is off by 0.01 and is counted; d1-f1 (1e-9) and d3-f3 (the last digit, 1e-6) are within the tolerance
    assert read(out, "merge.json")["benchmark_pairs_differing"] == 1
    assert (out / "pairs.csv").read_text().splitlines()[1:] == ["d1,f1,0.5", "d2,f2,0.5", "d3,f3,0.123456"]


def test_jev_pairs_in_only_some_chunks_exit_2(
    tmp_path: Path, schema: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    job = make_job(
        tmp_path, schema, {"000": Spec(ids=["upload:1"], jev=[]), "001": Spec(ids=["upload:2"], jev=None)}
    )
    assert_exit_2(job, capsys, "jev_pairs.csv is in some chunks and not in others")


def test_a_pair_with_an_unknown_record_exits_2(
    tmp_path: Path, schema: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    job = make_job(tmp_path, schema, {"000": Spec(ids=["upload:1"], pairs=[("d99", "upload:1", 0.9)])})
    assert_exit_2(job, capsys, "1 pairs have an unknown record")


def test_merge_needs_its_chunks_and_the_added_source(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as exit_:
        cli.main(["merge", "--out-dir", str(tmp_path)])
    assert exit_.value.code == 2
