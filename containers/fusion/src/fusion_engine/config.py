"""Shared constants for the fusion container. Values must match docs/team_guide.md."""

SCHEMA_VERSION = 1  # of fusion_decisions.jsonl (docs/shared_formats/fusion_decision.schema.json)

DOMAIN = "companies"

# The 8 target attributes, in the order of docs/team_guide.md (and fused.csv columns).
ATTRIBUTES = ["name", "founded", "country", "city", "industry", "assets", "revenue", "keypeople"]

# Types decide which conflict-resolution rules apply to each attribute.
ATTRIBUTE_TYPES: dict[str, str] = {
    "name": "string",
    "founded": "date",
    "country": "categorical",
    "city": "string",
    "industry": "categorical",
    "assets": "number",
    "revenue": "number",
    "keypeople": "list",
}

SOURCES = ["forbes", "dbpedia", "fullcontact"]

# Record-id prefix -> source (benchmark ids).
SOURCE_PREFIXES = {"http://www.forbes.com/": "forbes", "http://dbpedia.org/": "dbpedia", "fullcontact_": "fullcontact"}

# Naive baseline: one global source order for every attribute.
DEFAULT_SOURCE_PRIORITY = ["forbes", "dbpedia", "fullcontact"]

# Rules tried per attribute type by the tuned baseline (names mirror PyDI's conflict-resolution functions).
RULES_BY_TYPE: dict[str, list[str]] = {
    "string": ["voting", "longest_string", "shortest_string", "favour_sources"],
    "categorical": ["voting", "favour_sources"],
    "date": ["voting", "earliest", "most_recent", "favour_sources"],
    "number": ["median", "average", "maximum", "minimum", "favour_sources", "voting"],
    "list": ["union", "voting", "favour_sources"],
}

# Source orders tried for favour_sources in the tuned baseline.
SOURCE_ORDERS_TO_TRY = [
    ["forbes", "dbpedia", "fullcontact"],
    ["dbpedia", "forbes", "fullcontact"],
    ["dbpedia", "fullcontact", "forbes"],
    ["fullcontact", "dbpedia", "forbes"],
]

# Evaluation settings (team guide, section 7).
TOLERANCES = [0.01, 0.02, 0.05]
APP_THRESHOLD = 0.75             # the API's default for runs whose run.json has no threshold (TM_DEFAULT_THRESHOLD);
                                 # metrics.json's at_app_threshold compares runs at it, as in MS2
DEFAULT_TOLERANCE = 0.01          # app default and headline
CONFIDENCE_LEVEL = 0.95           # one-sided upper bound on error among accepted values
N_BOOT = 2000
SEED = 0

# Versions (team guide, section 8).
MADI_COMMIT = "062058d09c8abd97026e6d4e9908b433753f58d3"
GOLD_VERSION = "v2"
TASK_SUBDIR = "use cases/companies/base"   # inside the MaDI-Bench clone

# Default container paths (data/ is mounted at /data).
DEFAULT_BENCH = "/data/raw/madi"
DEFAULT_NORMALIZED = "/data/normalized"
DEFAULT_MATCHING = "/data/matching"
DEFAULT_OUT_ROOT = "/data/runs"   # the API reads runs from here (containers/api/README.md)


def source_of(record_id: str) -> str | None:
    for prefix, source in SOURCE_PREFIXES.items():
        if str(record_id).startswith(prefix):
            return source
    return None
