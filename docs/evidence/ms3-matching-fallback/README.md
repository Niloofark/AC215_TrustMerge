# Evidence: matching a source too small to train on

When a new source (a pasted excerpt, a short CSV) shares too few identical names with the other sources, matching
cannot train a model for its pairs, so it borrows one trained in the same run, with a stricter cutoff of 0.5
instead of the trained pairs' 0.001 ([matching README](../../../containers/matching/README.md#when-a-pair-of-sources-cant-be-trained)).

This checks that on records no model in the run has seen. The "new source" is the first 20 Forbes records (by
`record_id`) that MaDI-Bench's gold matches to a DBpedia record, plus five made-up companies whose names share common
words with real ones. Forbes itself is left out of the run, so matching trains only DBpedia–FullContact, and the new
source's two pairs borrow that model. Links are read from the clusters, which is what fusion and the reviewer see,
and scored against the gold matches (`entitymatching/forbes_2_dbpedia_all.csv`, `forbes_2_fullcontact_all.csv`).

```bash
cd containers/matching && uv run --locked python evidence/fallback_evidence.py --n 20 --out-dir /tmp/fallback
```

Result ([`output.txt`](output.txt), commit of this folder):

| Pair | Mode | Links | Correct | Gold matches | Precision | Recall |
|---|---|---|---|---|---|---|
| new source – DBpedia | borrowed (15 identical names, fewer than 100) | 16 | 16 | 20 | 1.00 | 0.80 |
| new source – FullContact | borrowed (6 identical names) | 8 | 7 | 11 | 0.88 | 0.64 |

None of the five made-up companies (Blue Harbor Bank, Pinecrest Energy Holdings, Northwind Motor Group, Contoso
Pharmaceuticals, Sakura Steel Industries) was linked to a real one.

Caveats: this is one sample of 25 records, and a borrowed model describes how other sources agree, so false links
are still possible (the reviewer sees each value's source in the app). On the benchmark's three sources the
matching code with the fallback gives byte-identical `candidates.csv`, `pairs.csv` and `membership.csv` to the same
matching without it (Andrew's three-stage matcher, `andrew-ms3-matching`), with every pair trained (training passes
saw 312/7,750, 530/5,306 and 538/1,451 pairs).

Rerun on 10 Nov after the fallback moved into the three-stage matcher (block, score, cluster), whose trained pairs
link at 0.001 instead of 0.01 and whose category weights are measured: the borrowed pairs' links and the table above
are unchanged.
