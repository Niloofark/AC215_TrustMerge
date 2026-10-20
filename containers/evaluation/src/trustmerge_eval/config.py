"""Settings shared by the evaluation commands. Paths are the container paths (data/ is mounted at /data)."""

MADI_COMMIT = "062058d09c8abd97026e6d4e9908b433753f58d3"  # pinned MaDI-Bench commit (data/raw/madi/SOURCE.md)
TASK_SUBDIR = "use cases/companies/base"                  # the Companies task inside the benchmark folder
DEFAULT_BENCH = "/data/raw/madi"                          # committed benchmark inputs, including the gold
DEFAULT_OUT = "/data/eval"                                # one JSON file per evaluation

# The benchmark's labelled entity-matching pairs: <name>_<split>.csv with record_id_l, record_id_r, label
PAIR_FILES = ("forbes_2_dbpedia", "forbes_2_fullcontact")
PAIR_SPLITS = {"train": "train", "validation": "val", "test": "test"}
