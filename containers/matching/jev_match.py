"""Jev matching for one chunk of an upload: Jev says whether each upload record is the same company as its candidates.

    python jev_match.py --chunk-dir <job>/chunks/000 --added-source acme --max-usd 0.1 --cache <file>

Reads <chunk-dir>/normalized/*.csv and <chunk-dir>/matching/candidates.parquet and matching/pairs.csv (from `cli.py all`). Writes
<chunk-dir>/matching/jev_pairs.csv (record_id_l, record_id_r, match_probability) and jev.json. Matching's `merge`
stage turns the pairs into links and clusters. A pair Jev does not answer makes no link.
Exit codes: 0 ok, 2 bad input, 3 budget used up, 4 key missing, 5 provider error after retries.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from cli import candidate_path, read_candidates, read_json, words
from jev_client import WORKERS, JevClient, JevError, Transport

log = logging.getLogger("jev_match")

MAX_USD = 1.0
MAX_CANDIDATES = 5  # per source, per upload record
MAX_QUESTIONS = 25  # per request
TASK = (
    "Is each candidate the same real-world company as the record? Records come from different data sources."
)
PAIR_COLUMNS = ["record_id_l", "record_id_r", "match_probability"]
TARGET_ATTRIBUTES = ("name", "founded", "country", "city", "industry", "assets", "revenue", "keypeople")
NOT_SOURCES = {"schema_mapping.csv"}

Pair = tuple[str, str]  # (upload record id, candidate record id)


class InputError(Exception):
    """A file the command needs is missing or wrong (exit 2)."""


def load_records(normalized_dir: Path) -> dict[str, pd.DataFrame]:
    """Source name -> its normalized table, for every CSV in the folder."""
    raw = {}
    for path in sorted(normalized_dir.glob("*.csv")):
        if path.name not in NOT_SOURCES:
            raw[path.stem] = pd.read_csv(path, dtype=str, keep_default_na=False)
    return raw


def record_view(row: dict[str, str]) -> dict[str, str]:
    """What Jev sees of a record: its target attributes only, blanks left out. Any other column stays here."""
    return {k: v for k, v in row.items() if k in TARGET_ATTRIBUTES and str(v).strip()}


def pick_candidates(
    raw: dict[str, pd.DataFrame],
    candidates: pd.DataFrame,
    splink: pd.DataFrame,
    added: str,
    max_candidates: int = MAX_CANDIDATES,
) -> dict[str, list[str]]:
    """For each upload record, up to `max_candidates` records per benchmark source, in the order Jev is asked.

    Best first: Splink's probability, then shared name words, then record id."""
    source = {rid: s for s, df in raw.items() for rid in df["record_id"]}
    name = {
        rid: n
        for df in raw.values()
        if "name" in df
        for rid, n in zip(df["record_id"], df["name"], strict=True)
    }
    prob = {
        frozenset((left, right)): float(p) for left, right, p in splink[PAIR_COLUMNS].itertuples(index=False)
    }
    ranked: dict[str, dict[str, list[tuple]]] = {}
    for left, right in zip(candidates["record_id_l"], candidates["record_id_r"], strict=True):
        if (source.get(left) == added) == (source.get(right) == added):
            continue  # benchmark pairs are not Jev's to decide
        upload, other = (left, right) if source.get(left) == added else (right, left)
        shared = len(set(words(name.get(upload, ""))) & set(words(name.get(other, ""))))
        key = (-prob.get(frozenset((left, right)), -1.0), -shared, other)
        ranked.setdefault(upload, {}).setdefault(source[other], []).append(key)
    chosen = {}
    for upload, by_source in ranked.items():
        chosen[upload] = [k[2] for s in sorted(by_source) for k in sorted(set(by_source[s]))[:max_candidates]]
    return chosen


def build_requests(
    model: str,
    raw: dict[str, pd.DataFrame],
    added: str,
    candidates: dict[str, list[str]],
    max_questions: int = MAX_QUESTIONS,
) -> list[tuple[dict[str, Any], list[Pair]]]:
    """One request per upload record, split in requests of at most `max_questions` questions. Each comes with its pairs."""
    view = {
        rid: record_view(row)
        for df in raw.values()
        for rid, row in zip(df["record_id"], df.to_dict("records"), strict=True)
    }
    out = []
    for upload in sorted(candidates):
        others = candidates[upload]
        for start in range(0, len(others), max_questions):
            part = others[start : start + max_questions]
            keys = [f"k{i}" for i in range(1, len(part) + 1)]
            request = {
                "model": model,
                "state": {
                    "task": TASK,
                    "record": view[upload],
                    "candidates": {k: view[o] for k, o in zip(keys, part, strict=True)},
                },
                "questions": {
                    k: {
                        "type": "noul",
                        "instructions": f"Is candidate {k} the same company as the record?",
                        "criteria": {"true": "The same company", "false": "A different company"},
                    }
                    for k in keys
                },
            }
            out.append((request, [(upload, o) for o in part]))
    return out


def _probability(answer: object) -> float | None:
    value = answer.get("noul") if isinstance(answer, dict) else None
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0.0 <= value <= 1.0:
        return None
    return round(float(value), 6)


def oriented(pair: Pair, source: dict[str, str]) -> Pair:
    """The pair with the record of the alphabetically first source on the left, as matching writes pairs.csv."""
    a, b = pair
    return pair if source[a] <= source[b] else (b, a)


def read_pairs_file(path: Path) -> pd.DataFrame:
    if not path.is_file():
        raise InputError(f"{path} not found: run `python cli.py all` on the chunk first")
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def main(argv: list[str] | None = None, *, transport: Transport | None = None) -> Path:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--chunk-dir", required=True, type=Path, help="a chunk folder with normalized/ and matching/"
    )
    ap.add_argument("--added-source", required=True, help="the source the upload added")
    ap.add_argument(
        "--max-usd", type=float, default=MAX_USD, help="spend cap for this command (default %(default)s)"
    )
    ap.add_argument(
        "--cache",
        type=Path,
        default=None,
        help="answer cache (default $TM_JEV_CACHE_DIR/matching-cache.jsonl)",
    )
    ap.add_argument(
        "--max-candidates",
        type=int,
        default=MAX_CANDIDATES,
        help="per source, per upload record (default %(default)s)",
    )
    ap.add_argument("--workers", type=int, default=WORKERS, help="requests in flight (default %(default)s)")
    args = ap.parse_args(argv)
    cache = args.cache or Path(os.environ.get("TM_JEV_CACHE_DIR", "/data/jev")) / "matching-cache.jsonl"
    out_dir = args.chunk_dir / "matching"
    for stale in ("jev_pairs.csv", "jev.json"):  # a failed run leaves no output that looks finished
        (out_dir / stale).unlink(missing_ok=True)

    raw = load_records(args.chunk_dir / "normalized")
    if args.added_source not in raw:
        raise InputError(f"{args.chunk_dir / 'normalized' / (args.added_source + '.csv')} not found")
    source = {rid: s for s, df in raw.items() for rid in df["record_id"]}
    block = out_dir / "block.json"
    try:
        candidates = read_candidates(candidate_path(out_dir, read_json(block) if block.is_file() else None))
    except (OSError, ValueError, KeyError, duckdb.Error) as exc:
        raise InputError(str(exc)) from exc
    cands = pick_candidates(
        raw,
        candidates,
        read_pairs_file(out_dir / "pairs.csv"),
        args.added_source,
        args.max_candidates,
    )
    client = JevClient(cache, max_usd=args.max_usd, transport=transport)
    requests = build_requests(client.model, raw, args.added_source, cands)
    log.info("jev: %d upload records with candidates, %d requests", len(cands), len(requests))
    answers = client.decide_many([r for r, _ in requests], workers=args.workers, allow_partial=True)

    rows, questions, unanswered = {}, 0, 0
    for (request, pairs), answer in zip(requests, answers, strict=True):
        for key, pair in zip(request["questions"], pairs, strict=True):
            questions += 1
            p = _probability(answer.answers.get(key))
            if p is None:
                unanswered += 1  # no answer, no link
                continue
            left, right = oriented(pair, source)
            rows[(left, right)] = p
    pairs_out = pd.DataFrame(
        [(left, right, p) for (left, right), p in sorted(rows.items())], columns=PAIR_COLUMNS
    )
    pairs_out.to_csv(out_dir / "jev_pairs.csv", index=False)
    summary = {
        **client.summary(answers),
        "questions": questions,
        "unanswered": unanswered,
        "pairs": len(pairs_out),
        "upload_records": len(raw[args.added_source]),
        "records_with_candidates": len(cands),
        "max_candidates": args.max_candidates,
        "added_source": args.added_source,
    }
    (out_dir / "jev.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    log.info("jev: %s", summary)
    return out_dir


def cli(argv: list[str] | None = None, *, transport: Transport | None = None) -> None:
    """Exit 0 on success, 2 on bad input, 3, 4 or 5 on a Jev stop, with the reason on stderr."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        main(argv, transport=transport)
    except InputError as exc:
        print(f"jev_match: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
    except JevError as exc:
        print(f"jev_match: {exc}", file=sys.stderr)
        raise SystemExit(exc.exit_code) from None


if __name__ == "__main__":
    cli()
