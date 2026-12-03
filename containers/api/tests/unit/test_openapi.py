import json
from pathlib import Path

from trustmerge_api.main import create_app


def test_openapi_file_matches_the_api(settings):
    spec_path = Path(__file__).resolve().parents[3] / "frontend" / "openapi.json"
    assert json.loads(spec_path.read_text()) == create_app(settings).openapi(), (
        "openapi.json is stale: regenerate it (see containers/frontend/README.md)"
    )
