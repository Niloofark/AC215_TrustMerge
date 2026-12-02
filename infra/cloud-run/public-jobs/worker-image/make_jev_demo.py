"""Generate the Jev benchmark without reading any source datasets."""

import csv
import sys
from pathlib import Path

COLUMNS = ("id", "name", "country", "founded", "assets", "revenue")
COUNTRIES = ("Canada", "Germany", "Japan", "Australia", "France")
STEMS = ("Astral Orchard", "Cobalt Canopy", "Velvet Beacon", "Fable Harbor", "Nimbus Foundry")


def write_demo(destination: Path) -> None:
    data = destination / "data"
    data.mkdir(parents=True, exist_ok=True)
    sources = ("demo_registry", "demo_directory")
    for source in sources:
        with (data / f"{source}.csv").open("w", newline="", encoding="utf-8") as file:
            out = csv.writer(file)
            out.writerow(COLUMNS)
            for index in range(1, 241):
                stem = STEMS[(index - 1) % len(STEMS)]
                country = COUNTRIES[((index - 1) // 7) % len(COUNTRIES)]
                name = f"{stem} Demo {index:03}"
                year = 1960 + index % 48
                assets = 1_000_000 + index * 127_321
                revenue = 500_000 + index * 53_391
                if source == "demo_directory":
                    # Represent disagreements between the two fictional sources.
                    if index % 17 == 0:
                        name = f"{stem[:3]} Unrelated Quartz {index + 1000}"
                    elif index % 8 == 0:
                        name += " Group"
                    elif index % 13 == 0:
                        name = f"{stem.split()[0]} Fictional {index:03}"
                    year += (0, 0, 1, 3)[index % 4]
                    assets = assets * (100, 102, 107, 125)[index % 4] // 100
                    revenue = revenue * (100, 104, 106, 130)[index % 4] // 100
                out.writerow((f"{source}-{index}", name, country, year, assets, revenue))
    with (destination / "schema_mapping.csv").open("w", newline="", encoding="utf-8") as file:
        out = csv.writer(file)
        out.writerow(("source_dataset", "source_column", "target_dataset", "target_column", "score", "notes"))
        for source in sources:
            out.writerows((source, column, "target_schema", column, 1, "synthetic") for column in COLUMNS)


if __name__ == "__main__":
    write_demo(Path(sys.argv[1]))
