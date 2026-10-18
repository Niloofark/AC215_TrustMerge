"""Tests for the name cleaning. Run inside the container: python test_cli.py (or pytest)."""

import numpy as np

from cli import strip_legal_suffix


def test_strip_legal_suffix():
    cases = {
        "Deutsche Börse AG": "Deutsche Börse",
        "CIT Group Inc (DEL)": "CIT Group",
        "Volkswagen Group": "Volkswagen Group",
        "Gannett Co., Inc.": "Gannett",
        "China Coal Energy Co., Ltd.": "China Coal Energy",
        "Ford Motor Company": "Ford Motor Company",
        "Atlantia (company)": "Atlantia",
        "Fannie Mae (Fannie Mae)": "Fannie Mae (Fannie Mae)",
        "AG Barr": "AG Barr",
        "AG": "AG",
    }
    for raw, expected in cases.items():
        assert strip_legal_suffix(raw) == expected, (raw, strip_legal_suffix(raw), expected)
    assert np.isnan(strip_legal_suffix(np.nan))


if __name__ == "__main__":
    test_strip_legal_suffix()
    print("all tests passed")
