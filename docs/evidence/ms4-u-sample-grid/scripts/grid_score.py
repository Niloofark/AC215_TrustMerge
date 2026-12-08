"""Summarize the U_SAMPLE_PAIRS grid: one TSV row per run, then one row per cap over its seeds."""
import csv, re, statistics as st, sys
from collections import defaultdict
from pathlib import Path

exp, labels_dir, dest = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
out = exp / "out"
labels = {}
for p in labels_dir.glob("*_val.csv"):
    for a, b, lab in csv.reader(open(p, newline="", encoding="utf-8")):
        labels[frozenset((a, b))] = lab.strip().lower() in ("true", "1")

def load(run):
    rec, members, src = {}, defaultdict(set), {}
    with open(out / run / "matching/membership.csv", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rec[r["record_id"]] = r["cluster_id"]; members[r["cluster_id"]].add(r["record_id"]); src[r["record_id"]] = r["source"]
    return rec, members, src

def probs(run):
    with open(out / run / "matching/pairs.csv", newline="", encoding="utf-8") as f:
        return {frozenset((r["record_id_l"], r["record_id_r"])): float(r["match_probability"]) for r in csv.DictReader(f)}

def resources(run):
    t = (out / run / "time.txt").read_text()
    gib = int(re.search(r"Maximum resident set size \(kbytes\): (\d+)", t).group(1)) / 1024**2
    m, s = re.search(r"Elapsed \(wall clock\) time \(h:mm:ss or m:ss\): (?:(\d+):)?(\d+):([\d.]+)", t).groups()[1:]
    return gib, int(m) * 60 + float(s)

def bench(run):
    c, _, _ = load(run)
    tp = sum(1 for k, v in labels.items() if v and all(x in c for x in k) and len({c[x] for x in k}) == 1)
    fp = sum(1 for k, v in labels.items() if not v and all(x in c for x in k) and len({c[x] for x in k}) == 1)
    t = sum(labels.values()); p = tp / (tp + fp); r = tp / t
    return {"true_pairs": tp, "wrong_links": fp, "f1": 2 * p * r / (p + r)}

def upload(run):
    c, m, src = load(run)
    dbp = {x for x in c if src[x] == "dbpedia"}
    ok = wrong = 0
    for r in c:
        if src[r] != "dbpedia_hard" or r.split(":", 1)[1] not in dbp:
            continue
        linked = {x for x in m[c[r]] if x in dbp}
        ok += r.split(":", 1)[1] in linked; wrong += bool(linked) and r.split(":", 1)[1] not in linked
    return {"own_record": ok, "wrong_record": wrong}

def drift(run, base):
    pa, pb = probs(run), probs(base); common = pa.keys() & pb.keys()
    return {"max_dp": max(abs(pa[k] - pb[k]) for k in common), "flips_05": sum((pa[k] >= 0.5) != (pb[k] >= 0.5) for k in common)}

rows = []
for ds in ("bench", "upload"):
    base = f"{ds}_main"
    rb = {"dataset": ds, "cap": 100_000_000, "seed": 0, **dict(zip(("peak_gib", "seconds"), resources(base))), **(bench(base) if ds == "bench" else upload(base)), "max_dp": 0.0, "flips_05": 0}
    rows.append(rb)
    for p in sorted(out.glob(f"g_{ds}_*_s*")):
        if not (p / "matching/membership.csv").exists():
            continue
        cap, seed = re.match(rf"g_{ds}_(\d+)_s(\d+)", p.name).groups()
        rows.append({"dataset": ds, "cap": int(cap), "seed": int(seed), **dict(zip(("peak_gib", "seconds"), resources(p.name))),
                     **(bench(p.name) if ds == "bench" else upload(p.name)), **drift(p.name, base)})

dest.mkdir(parents=True, exist_ok=True)
fields = ["dataset", "cap", "seed", "true_pairs", "wrong_links", "f1", "own_record", "wrong_record", "max_dp", "flips_05"]
with open(dest / "results.tsv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=fields, delimiter="\t", restval="", extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: (f"{v:.4f}" if isinstance(v, float) else v) for k, v in r.items()})

by = defaultdict(list)
for r in rows:
    by[(r["cap"], r["dataset"])].append(r)
print("| Cap | Seeds | Bench true pairs (of 335) min–max | Bench wrong links max | Bench F1 min | Upload own record (of 1,881) min–max | Upload wrong max | Links flipped at 0.5, max (bench / upload) | Peak GiB max (bench / upload) | Seconds mean (bench / upload) |")
print("|---|---|---|---|---|---|---|---|---|---|")
for cap in sorted({k[0] for k in by}):
    b, u = by[(cap, "bench")], by.get((cap, "upload"), [])
    if not u:
        continue
    print(f"| {cap:,} | {len(b)} | {min(r['true_pairs'] for r in b)}–{max(r['true_pairs'] for r in b)} | {max(r['wrong_links'] for r in b)} | {min(r['f1'] for r in b):.3f} | "
          f"{min(r['own_record'] for r in u)}–{max(r['own_record'] for r in u)} | {max(r['wrong_record'] for r in u)} | "
          f"{max(r['flips_05'] for r in b)} / {max(r['flips_05'] for r in u)} | {max(r['peak_gib'] for r in b):.2f} / {max(r['peak_gib'] for r in u):.2f} | "
          f"{st.mean(r['seconds'] for r in b):.0f} / {st.mean(r['seconds'] for r in u):.0f} |")
