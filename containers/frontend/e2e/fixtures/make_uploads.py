"""Writes upload_30.csv and upload_450.csv: the first rows of the benchmark's easy Forbes file, columns renamed.

    python containers/frontend/e2e/fixtures/make_uploads.py   (standard library only)

Same columns as containers/worker/tests/fixtures/upload_small.csv. 450 rows make 3 chunks at TM_CHUNK_ROWS=200.
"""

import csv
from pathlib import Path

HERE = Path(__file__).resolve().parent
EASY_FORBES = HERE.parents[3] / "data/raw/madi/use cases/companies/easy/input/data/forbes.csv"
# easy forbes column -> upload column
COLUMNS = {
    "id": "Company ID",
    "name": "Company Name",
    "country": "Country",
    "industry": "Industry",
    "assets": "Assets (bn USD)",
    "revenue": "Revenue (bn USD)",
}


def main() -> None:
    with EASY_FORBES.open(newline="", encoding="utf-8") as f:
        header, *rows = list(csv.reader(f))
    index = [header.index(name) for name in COLUMNS]
    for count in (30, 450):
        with (HERE / f"upload_{count}.csv").open("w", newline="", encoding="utf-8") as out:
            writer = csv.writer(out, lineterminator="\n")
            writer.writerow(COLUMNS.values())
            writer.writerows([row[i] for i in index] for row in rows[:count])


if __name__ == "__main__":
    main()
