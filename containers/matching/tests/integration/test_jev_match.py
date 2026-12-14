"""Jev matching for one chunk, against a fake Jev only: no live calls, no real key."""

import hashlib
import json
import os
import socket
import threading
import time
from pathlib import Path

import pandas as pd
import pytest
from test_merge import Spec, clusters, make_job, merge
from test_run import restore_logging  # noqa: F401 (the fixture)

import cli
import jev_client
import jev_match
from jev_client import DEFAULT_MODEL, DEFAULT_RESPONSE_MODEL

REPO = Path(__file__).resolve().parents[4]
KEY = "fake-key-not-secret-0123456789"
F_BYD, F_ACCOR = "http://www.forbes.com/companies/byd/", "http://www.forbes.com/companies/accor/"
D_BYD, D_ACCOR = "http://dbpedia.org/resource/BYD_Company", "http://dbpedia.org/resource/Accor"
FC_BYD = "fullcontact_77"


class FakeJev:
    """Says 0.9 when the candidate shares a name word with the record, else 0.1 (or 0.1 for `low` names)."""

    def __init__(self, cost=0.0001, drop=(), bad=None, low=(), model=DEFAULT_RESPONSE_MODEL):
        self.cost, self.drop, self.bad, self.low, self.model = cost, set(drop), bad, set(low), model
        self.requests = []
        self._lock = threading.Lock()

    def __call__(self, url, body, headers, timeout):
        request = json.loads(body)
        with self._lock:
            self.requests.append(request)
        record = set(request["state"]["record"].get("name", "").lower().split())
        answers = {}
        for key, candidate in request["state"]["candidates"].items():
            shares = bool(record & set(candidate.get("name", "").lower().split()))
            if key not in self.drop:
                high = shares and candidate.get("name") not in self.low
                answers[key] = {"noul": 0.9 if high else 0.1}
        if self.bad:
            answers.update(self.bad)
        usage = {"input_tokens": 80, "output_tokens": 3, "cost": self.cost}
        return 200, {}, json.dumps({"model": self.model, "answers": answers, "usage": usage}).encode()

    @property
    def calls(self) -> int:
        return len(self.requests)


@pytest.fixture(autouse=True)
def fake_world(monkeypatch):
    """No outside network, and a fake key in the environment, as the worker would set one."""
    real_connect, real_getaddrinfo = socket.socket.connect, socket.getaddrinfo

    def connect(self, address, *args, **kwargs):
        host = address[0] if isinstance(address, tuple) else address
        if self.family != socket.AF_UNIX and host not in ("127.0.0.1", "::1"):
            raise AssertionError(f"a test tried to reach {address!r}")
        return real_connect(self, address, *args, **kwargs)

    def getaddrinfo(host, *args, **kwargs):
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise AssertionError(f"a test tried to look up {host!r}")
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    for name in ("TM_JEV_BASE_URL", "TM_JEV_MODEL", "TM_JEV_RESPONSE_MODEL", "TM_JEV_CACHE_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)


# ---- a chunk folder like the worker makes: normalized/ and matching/ from `cli.py all`


def write_chunk(folder: Path, sources: dict[str, list[tuple[str, str]]], candidates, splink=()) -> Path:
    """`candidates` and `splink` hold (record id, record id[, probability]) in any order; they are written the
    way matching writes them, the alphabetically first source on the left, unless a test asks otherwise."""
    (folder / "normalized").mkdir(parents=True)
    (folder / "matching").mkdir()
    source_of = {rid: s for s, rows in sources.items() for rid, _ in rows}
    for source, rows in sources.items():
        pd.DataFrame(
            [{"record_id": rid, "source": source, "name": name, "country": "China"} for rid, name in rows]
        ).to_csv(folder / "normalized" / f"{source}.csv", index=False)

    def written(pairs, columns):
        rows = []
        for left, right, *rest in pairs:
            left, right = (left, right) if source_of[left] <= source_of[right] else (right, left)
            rows.append([left, right, *rest])
        return pd.DataFrame(rows, columns=columns)

    written(candidates, ["record_id_l", "record_id_r"]).to_csv(
        folder / "matching/candidates.csv", index=False
    )
    written(splink, ["record_id_l", "record_id_r", "match_probability"]).to_csv(
        folder / "matching/pairs.csv", index=False
    )
    return folder


def standard(folder: Path, upload="acme") -> Path:
    u1, u2, u3 = (f"{upload}:{i}" for i in (1, 2, 3))
    sources = {
        "forbes": [(F_BYD, "BYD"), (F_ACCOR, "AccorHotels Group")],
        "dbpedia": [(D_BYD, "BYD Company"), (D_ACCOR, "Accor")],
        "fullcontact": [(FC_BYD, "BYD")],
        upload: [(u1, "BYD Auto Company"), (u2, "Accor"), (u3, "Nothing Shared Inc")],
    }
    candidates = [(u1, D_BYD), (u1, F_BYD), (u1, FC_BYD), (u2, D_ACCOR), (D_BYD, F_BYD), (F_BYD, FC_BYD)]
    splink = [
        (u1, D_BYD, 0.4),
        (D_BYD, F_BYD, 0.9),
        (F_BYD, FC_BYD, 0.8),
    ]  # Splink missed u1 with Forbes and FullContact
    return write_chunk(folder, sources, candidates, splink)


def run(chunk: Path, tmp_path: Path, fake, *extra, added="acme") -> Path:
    argv = [
        "--chunk-dir",
        str(chunk),
        "--added-source",
        added,
        "--cache",
        str(tmp_path / "cache.jsonl"),
        *extra,
    ]
    return jev_match.main(argv, transport=fake)


def pairs_of(out: Path) -> pd.DataFrame:
    return pd.read_csv(out / "jev_pairs.csv", dtype={"record_id_l": str, "record_id_r": str})


# ---- candidates


def test_candidate_cap_and_order(tmp_path):
    forbes = [
        (f"f{i}", name)
        for i, name in enumerate(["Zed", "Zed Co", "Zed Co", "Zed Co", "Zed", "Zed Co", "Zed"], 1)
    ]
    sources = {"forbes": forbes, "dbpedia": [("d1", "Zed Co")], "acme": [("u1", "Zed Co")]}
    candidates = [("u1", rid) for rid, _ in forbes] + [("u1", "d1")]
    splink = [("u1", "f2", 0.9), ("u1", "f6", 0.2), ("u1", "f1", 0.2), ("u1", "f7", 0.01)]
    chunk = write_chunk(tmp_path / "c", sources, candidates, splink)
    raw = jev_match.load_records(chunk / "normalized")
    cands = jev_match.pick_candidates(
        raw,
        pd.read_csv(chunk / "matching/candidates.csv", dtype=str),
        pd.read_csv(chunk / "matching/pairs.csv", dtype=str),
        "acme",
        5,
    )
    # sources by name; in each, Splink's probability first, then shared name words (f6 has two, f1 one), then id
    assert cands["u1"] == ["d1", "f2", "f6", "f1", "f7", "f3"]


def test_shared_name_words_come_before_record_id(tmp_path):
    sources = {
        "forbes": [("f1", "Zed"), ("f2", "Zed Holdings Co"), ("f3", "Zed Holdings")],
        "acme": [("u1", "Zed Holdings Co")],
    }
    chunk = write_chunk(tmp_path / "c", sources, [("u1", "f1"), ("u1", "f2"), ("u1", "f3")])
    raw = jev_match.load_records(chunk / "normalized")
    candidates = pd.read_csv(chunk / "matching/candidates.csv", dtype=str)
    cands = jev_match.pick_candidates(
        raw, candidates, pd.read_csv(chunk / "matching/pairs.csv", dtype=str), "acme", 2
    )
    assert cands["u1"] == ["f2", "f3"]  # 3 shared words, 2, and the one-word "Zed" is cut by the cap of 2


def test_only_pairs_with_the_upload_are_asked_and_splink_does_not_gate(tmp_path):
    fake = FakeJev()
    run(standard(tmp_path / "c"), tmp_path, fake)
    asked = [
        (r["state"]["record"]["name"], sorted(c["name"] for c in r["state"]["candidates"].values()))
        for r in fake.requests
    ]
    assert sorted(asked) == [("Accor", ["Accor"]), ("BYD Auto Company", ["BYD", "BYD", "BYD Company"])]


def test_requests_never_contain_record_ids_or_source_names(tmp_path):
    fake = FakeJev()
    run(standard(tmp_path / "c"), tmp_path, fake)
    text = json.dumps(fake.requests)
    for private in (F_BYD, D_BYD, FC_BYD, "acme:1", "forbes", "dbpedia", "fullcontact", "forbes.com"):
        assert private not in text
    assert fake.requests[0]["model"] == DEFAULT_MODEL


def test_requests_hold_at_most_25_questions(tmp_path):
    forbes = [(f"f{i:02d}", f"Zed {i}") for i in range(30)]
    chunk = write_chunk(
        tmp_path / "c", {"forbes": forbes, "acme": [("u1", "Zed Co")]}, [("u1", rid) for rid, _ in forbes]
    )
    fake = FakeJev()
    out = run(chunk, tmp_path, fake, "--max-candidates", "40")
    assert sorted(len(r["questions"]) for r in fake.requests) == [5, 25]
    assert len(pairs_of(out)) == 30
    assert all(
        list(r["questions"]) == [f"k{i}" for i in range(1, len(r["questions"]) + 1)] for r in fake.requests
    )


def test_requests_are_identical_whatever_the_candidate_order(tmp_path):
    one, two = FakeJev(), FakeJev()
    chunk = standard(tmp_path / "a")
    run(chunk, tmp_path / "a", one)
    other = standard(tmp_path / "b")
    candidates = pd.read_csv(other / "matching/candidates.csv").sample(frac=1, random_state=3)
    candidates.to_csv(other / "matching/candidates.csv", index=False)
    run(other, tmp_path / "b", two)
    assert sorted(json.dumps(r, sort_keys=True) for r in one.requests) == sorted(
        json.dumps(r, sort_keys=True) for r in two.requests
    )


def test_the_example_request_is_what_the_code_builds(tmp_path):
    raw = jev_match.load_records(standard(tmp_path / "c") / "normalized")
    (request, pairs) = jev_match.build_requests(DEFAULT_MODEL, raw, "acme", {"acme:1": [D_BYD, F_BYD]})[0]
    example = json.loads(
        (REPO / "docs/shared_formats/jev/decision_request_matching.example.json").read_text()
    )
    assert request == example and pairs == [("acme:1", D_BYD), ("acme:1", F_BYD)]


# ---- answers and the pairs file


def test_jev_reads_parquet_candidates_and_refuses_a_stale_csv(tmp_path):
    chunk = standard(tmp_path / "chunk")
    out = chunk / "matching"
    csv_path = out / "candidates.csv"
    run(chunk, tmp_path, FakeJev())
    expected = (out / "jev_pairs.csv").read_bytes()
    cli.write_candidates(out, cli.read_candidates(csv_path))
    (out / "block.json").write_text(json.dumps({"candidate_format": "parquet"}))
    csv_path.write_text("record_id_l,record_id_r\n")
    run(chunk, tmp_path, FakeJev())
    assert (out / "jev_pairs.csv").read_bytes() == expected
    (out / "candidates.parquet").unlink()
    with pytest.raises(jev_match.InputError, match=r"candidates\.parquet"):
        run(chunk, tmp_path, FakeJev())


def test_jev_pairs_csv_format_and_content(tmp_path):
    out = run(standard(tmp_path / "c"), tmp_path, FakeJev(low=("BYD Company",)))
    assert (out / "jev_pairs.csv").read_text().splitlines()[0] == "record_id_l,record_id_r,match_probability"
    got = pairs_of(out)
    assert list(got.columns) == ["record_id_l", "record_id_r", "match_probability"]
    assert got.to_dict("records") == sorted(
        [
            {"record_id_l": "acme:1", "record_id_r": D_BYD, "match_probability": 0.1},
            {"record_id_l": "acme:1", "record_id_r": F_BYD, "match_probability": 0.9},
            {"record_id_l": "acme:1", "record_id_r": FC_BYD, "match_probability": 0.9},
            {"record_id_l": "acme:2", "record_id_r": D_ACCOR, "match_probability": 0.9},
        ],
        key=lambda r: (r["record_id_l"], r["record_id_r"]),
    )
    summary = json.loads((out / "jev.json").read_text())
    assert (summary["requests"], summary["questions"], summary["unanswered"], summary["pairs"]) == (
        2,
        4,
        0,
        4,
    )
    assert {"model", "cached", "cost_usd", "latency_p50_s", "latency_p95_s"} <= set(summary)


def test_the_upload_record_goes_on_the_left_when_its_source_sorts_first(tmp_path):
    """acme sorts before dbpedia, so acme is `left`; every other test source sorts after fullcontact."""
    got = pairs_of(run(standard(tmp_path / "c", "acme"), tmp_path, FakeJev()))
    assert (
        got["record_id_l"].str.startswith("acme:").all()
        and not got["record_id_r"].str.startswith("acme:").any()
    )


def test_the_upload_record_goes_on_the_right_when_its_source_sorts_last(tmp_path):
    got = pairs_of(run(standard(tmp_path / "c", "zeta"), tmp_path, FakeJev(), added="zeta"))
    assert (
        got["record_id_r"].str.startswith("zeta:").all()
        and not got["record_id_l"].str.startswith("zeta:").any()
    )


@pytest.mark.parametrize("upload", ["acme", "zeta"])
def test_a_pair_given_in_reverse_order_is_written_oriented(tmp_path, upload):
    chunk = standard(tmp_path / "c", upload)
    written = pd.read_csv(chunk / "matching/candidates.csv")
    written.columns = ["record_id_r", "record_id_l"]  # every pair is now in the reverse order
    written[["record_id_l", "record_id_r"]].to_csv(chunk / "matching/candidates.csv", index=False)
    got = pairs_of(run(chunk, tmp_path, FakeJev(), added=upload))
    side = "record_id_l" if upload == "acme" else "record_id_r"
    assert len(got) == 4 and got[side].str.startswith(f"{upload}:").all()
    source = {f"{upload}:1": upload, D_BYD: "dbpedia"}
    assert jev_match.oriented((D_BYD, f"{upload}:1"), source) == jev_match.oriented(
        (f"{upload}:1", D_BYD), source
    )


@pytest.mark.parametrize("bad", [{"k1": {"noul": "yes"}}, {"k1": {"noul": 1.5}}, {"k1": {}}, {"k1": "maybe"}])
def test_an_invalid_answer_makes_no_link(tmp_path, bad):
    out = run(standard(tmp_path / "c"), tmp_path, FakeJev(bad=bad))
    got = pairs_of(out)
    assert len(got) == 2 and not ((got["record_id_l"] == "acme:1") & (got["record_id_r"] == D_BYD)).any()
    assert json.loads((out / "jev.json").read_text())["unanswered"] == 2


def test_a_missing_answer_makes_no_link_and_is_asked_again_next_time(tmp_path):
    fake = FakeJev(drop=("k2",))
    out = run(standard(tmp_path / "c"), tmp_path, fake)
    assert len(pairs_of(out)) == 3 and json.loads((out / "jev.json").read_text())["unanswered"] == 1
    calls = fake.calls
    run(standard(tmp_path / "again"), tmp_path, fake)  # the incomplete reply was not cached
    assert fake.calls == calls + 1


def test_the_file_is_always_written_with_a_header_when_there_are_no_pairs(tmp_path):
    chunk = write_chunk(tmp_path / "c", {"forbes": [("f1", "Zed")], "acme": [("u1", "Nothing")]}, [])
    fake = FakeJev()
    out = run(chunk, tmp_path, fake)
    assert (out / "jev_pairs.csv").read_text() == "record_id_l,record_id_r,match_probability\n"
    assert fake.calls == 0 and json.loads((out / "jev.json").read_text())["requests"] == 0


def test_no_key_is_needed_when_nothing_is_asked(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY")
    chunk = write_chunk(tmp_path / "c", {"forbes": [("f1", "Zed")], "acme": [("u1", "Nothing")]}, [])
    assert (run(chunk, tmp_path, FakeJev()) / "jev_pairs.csv").is_file()


def test_a_rerun_from_the_cache_makes_no_calls_and_writes_the_same_files(tmp_path):
    fake = FakeJev()
    first = run(standard(tmp_path / "a"), tmp_path, fake)
    calls, text = fake.calls, (first / "jev_pairs.csv").read_text()
    again = run(standard(tmp_path / "b"), tmp_path, fake)
    assert fake.calls == calls and (again / "jev_pairs.csv").read_text() == text
    summary = json.loads((again / "jev.json").read_text())
    assert summary["cached"] == summary["requests"] == 2 and summary["spent_usd"] == 0.0


# ---- budget, key and provider


def stop(tmp_path, fake, *extra, chunk=None) -> tuple[int, Path]:
    chunk = chunk or standard(tmp_path / "c")
    stale = chunk / "matching/jev_pairs.csv"
    stale.write_text("record_id_l,record_id_r,match_probability\nold,old,1.0\n")
    argv = [
        "--chunk-dir",
        str(chunk),
        "--added-source",
        "acme",
        "--cache",
        str(tmp_path / "cache.jsonl"),
        *extra,
    ]
    with pytest.raises(SystemExit) as exc:
        jev_match.cli(argv, transport=fake)
    return exc.value.code, chunk


def test_the_budget_runs_out_with_exit_3_and_no_pairs_file(tmp_path, capsys):
    fake = FakeJev(cost=2.0)
    code, chunk = stop(tmp_path, fake, "--max-usd", "0.5", "--workers", "1")
    err = capsys.readouterr().err
    assert code == 3 and "cap" in err and KEY not in err and fake.calls == 1
    assert not (chunk / "matching/jev_pairs.csv").exists() and not (chunk / "matching/jev.json").exists()


def test_a_spend_that_ends_over_the_cap_exits_3_even_with_no_calls_left(tmp_path, capsys):
    chunk = write_chunk(tmp_path / "c", {"forbes": [("f1", "Zed")], "acme": [("u1", "Zed")]}, [("u1", "f1")])
    code, _ = stop(tmp_path, FakeJev(cost=2.0), "--max-usd", "0.5", chunk=chunk)
    assert code == 3 and "at or over" in capsys.readouterr().err


def test_a_missing_key_exits_4_before_any_call(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("OPENROUTER_API_KEY")
    fake = FakeJev()
    code, chunk = stop(tmp_path, fake)
    assert code == 4 and "OPENROUTER_API_KEY is not set" in capsys.readouterr().err and fake.calls == 0
    assert not (chunk / "matching/jev_pairs.csv").exists()


def test_a_provider_that_keeps_failing_exits_5(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    code, chunk = stop(tmp_path, lambda *a: (503, {}, b""))
    err = capsys.readouterr().err
    assert code == 5 and "did not answer" in err and KEY not in err
    assert not (chunk / "matching/jev_pairs.csv").exists()


def test_bad_input_exits_2(tmp_path, capsys):
    chunk = standard(tmp_path / "c")
    (chunk / "matching/pairs.csv").unlink()
    with pytest.raises(SystemExit) as exc:
        jev_match.cli(["--chunk-dir", str(chunk), "--added-source", "acme", "--cache", str(tmp_path / "x")])
    assert exc.value.code == 2 and "pairs.csv not found" in capsys.readouterr().err


def test_the_key_appears_in_no_output_file(tmp_path):
    out = run(standard(tmp_path / "c"), tmp_path, FakeJev())
    files = [*out.iterdir(), tmp_path / "cache.jsonl"]
    assert files and all(KEY not in p.read_text() for p in files)


def test_the_client_is_a_byte_for_byte_copy_of_fusions():
    fusion = REPO / "containers/fusion/src/fusion_engine/jev_client.py"
    mine = REPO / "containers/matching/jev_client.py"
    assert hashlib.sha256(mine.read_bytes()).hexdigest() == hashlib.sha256(fusion.read_bytes()).hexdigest()


# ---- only the target attributes are sent


def test_a_column_that_is_not_a_target_attribute_is_never_sent(tmp_path):
    chunk = standard(tmp_path / "c")
    for name in ("acme", "dbpedia", "forbes", "fullcontact"):
        path = chunk / "normalized" / f"{name}.csv"
        frame = pd.read_csv(path, dtype=str, keep_default_na=False)
        frame["email"] = "secret-person@example.test"
        frame["internal_note"] = "do not share"
        frame.to_csv(path, index=False)
    fake = FakeJev()
    run(chunk, tmp_path, fake)
    text = json.dumps(fake.requests)
    assert "secret-person" not in text and "do not share" not in text and "email" not in text
    assert (
        json.dumps(fake.requests[0]["state"]["record"]).count("country") == 1
    )  # the target attributes still go


# ---- a cache that cannot be written: stop, because every call costs money


def many_requests(folder: Path) -> Path:
    uploads = [(f"u{i}", "Zed Co") for i in range(20)]
    return write_chunk(
        folder, {"forbes": [("f1", "Zed")], "acme": uploads}, [(rid, "f1") for rid, _ in uploads]
    )


def test_a_cache_that_cannot_be_written_exits_5_with_few_calls_and_no_pairs_file(tmp_path, capsys):
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o500)
    if os.access(locked, os.W_OK):
        locked.chmod(0o700)
        pytest.skip("this user can write to a read-only folder")
    chunk, fake = many_requests(tmp_path / "c"), FakeJev()
    (chunk / "matching/jev_pairs.csv").write_text("record_id_l,record_id_r,match_probability\nold,old,1.0\n")
    argv = ["--chunk-dir", str(chunk), "--added-source", "acme", "--workers", "3"]
    try:
        with pytest.raises(SystemExit) as exc:
            jev_match.cli([*argv, "--cache", str(locked / "sub" / "cache.jsonl")], transport=fake)
    finally:
        locked.chmod(0o700)
    err = capsys.readouterr().err
    assert exc.value.code == 5 and "cannot write the Jev cache" in err and KEY not in err
    assert fake.calls == 0 and not (chunk / "matching/jev_pairs.csv").exists()
    assert not (chunk / "matching/jev.json").exists()


def test_a_cache_that_fails_to_save_exits_5_after_at_most_one_call_per_worker(tmp_path, monkeypatch, capsys):
    def full_disk(fd):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(jev_client.os, "fsync", full_disk)
    chunk, fake = many_requests(tmp_path / "c"), FakeJev()
    argv = [
        "--chunk-dir",
        str(chunk),
        "--added-source",
        "acme",
        "--workers",
        "3",
        "--cache",
        str(tmp_path / "cache.jsonl"),
    ]
    with pytest.raises(SystemExit) as exc:
        jev_match.cli(argv, transport=fake)
    assert exc.value.code == 5 and "No space left on device" in capsys.readouterr().err
    assert 1 <= fake.calls <= 3 and not (chunk / "matching/jev_pairs.csv").exists()


# ---- Jev's pairs through matching's own merge stage


@pytest.mark.usefixtures("restore_logging")
def test_jev_links_end_up_in_the_merged_membership(tmp_path, schema):
    """Two chunks of one upload: Splink's wrong upload link is ignored, and Jev's links make the clusters."""
    job = make_job(
        tmp_path,
        schema,
        {
            "000": Spec(ids=["upload:1", "upload:3"], pairs=[("d4", "upload:1", 0.9)]),
            "001": Spec(ids=["upload:2", "upload:4"], pairs=[("d1", "upload:2", 0.9)]),
        },
    )
    candidates = {
        "000": [
            ("upload:1", "d1"),
            ("upload:1", "f1"),
            ("upload:1", "x1"),
            ("upload:3", "d3"),
            ("upload:3", "f3"),
        ],
        "001": [("upload:2", "d2"), ("upload:2", "f2"), ("upload:4", "d4"), ("upload:4", "x2")],
    }
    fake = FakeJev()
    for chunk in job.chunks:
        pd.DataFrame(candidates[chunk.name], columns=["record_id_r", "record_id_l"]).iloc[:, ::-1].to_csv(
            chunk / "matching/candidates.csv", index=False
        )
        argv = [
            "--chunk-dir",
            str(chunk),
            "--added-source",
            "upload",
            "--cache",
            str(tmp_path / "cache.jsonl"),
        ]
        jev_match.main(argv, transport=fake)
        assert (chunk / "matching/jev_pairs.csv").is_file()
    got = clusters(merge(job))
    expected = [
        {"upload:1", "d1", "f1", "x1"},
        {"upload:3", "d3", "f3"},
        {"upload:2", "d2", "f2"},
        {"upload:4", "d4", "x2"},
    ]
    assert all(frozenset(c) in got for c in expected), got
    assert not any({"upload:1", "d4"} <= c for c in got) and not any({"upload:2", "d1"} <= c for c in got)
    metrics = json.loads((tmp_path / "merged" / "metrics.json").read_text())
    assert (
        metrics["dbpedia__upload"]["mode"] == "jev"
        and metrics["dbpedia__upload"]["jev"]["links_after_one_to_one"] == 4
    )


# ---- a key that would break the header, and a cache path that is a folder


def test_a_key_with_a_line_break_in_it_exits_4_with_no_call_and_never_prints_it(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake-key-not-secret\nX-Injected: 1")
    fake = FakeJev()
    code, chunk = stop(tmp_path, fake)
    err = capsys.readouterr().err
    assert code == 4 and "has spaces or control characters" in err and fake.calls == 0
    assert "fake-key-not-secret" not in err and "X-Injected" not in err
    assert not (chunk / "matching/jev_pairs.csv").exists()


def test_a_folder_as_the_cache_exits_5(tmp_path, capsys):
    chunk = standard(tmp_path / "c")
    folder = tmp_path / "jev"
    folder.mkdir()
    with pytest.raises(SystemExit) as exc:
        jev_match.cli(
            ["--chunk-dir", str(chunk), "--added-source", "acme", "--cache", str(folder)], transport=FakeJev()
        )
    assert exc.value.code == 5 and "is a folder" in capsys.readouterr().err
    assert not (chunk / "matching/jev_pairs.csv").exists()
