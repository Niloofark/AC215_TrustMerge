# industry_to_gics.csv

Maps industry labels used by the sources to a **GICS Industry Name** (the level the target schema and the
MaDI-Bench gold use, 2023 GICS structure). Ingestion only maps labels that are already exact GICS names;
this table covers the rest.

| Column | Meaning |
|---|---|
| `label` | source label after ingestion (matched case-insensitively) |
| `gics_industry` | one of the 74 GICS Industry Names in `GICS_Industry_Taxonomy.csv` |
| `seen_in` | source the label comes from |
| `ambiguous` | `yes` for broad labels that can mean several industries (e.g. "Internet", "Household/Personal Care") |

Coverage: all 80 Forbes labels and the most frequent DBpedia labels (about 78% of DBpedia records); 30 rows are
flagged ambiguous. Vague labels ("Retail", "Manufacturing", "Technology", "Energy", "Transport", ...) are left out.

How fusion uses it (`--industry-map`, default `flagged`): an ambiguously mapped value can still be chosen, but it
never counts as agreement, so it cannot be auto-accepted; `candidates.csv` shows its original label.

How it was made: drafted with Claude on 19 Oct 2026 from the label meanings and the GICS taxonomy only,
**without looking at the fusion gold**; reviewed by Niloofar, with a second review by another AI assistant
against the MSCI GICS definitions, which led to the `ambiguous` flag. A test checks every target is a valid
GICS Industry Name. Planned (MS3): regenerate it with a script (Gemini, as in ingestion) so it is reproducible.

Validation check (tuned rules, gold clusters, 19 Oct 2026):

| Mode | Accuracy | Industry | Auto-accepted (app, 0.75) | Accuracy of auto-accepted |
|---|---|---|---|---|
| none | 76.7% | 8% | 104 | 98.1% |
| all | 87.3% | 73% | 128 | 96.1% |
| clear | 86.3% | 67% | 121 | 97.5% |
| **flagged** | **87.3%** | **73%** | 120 | **98.3%** |
