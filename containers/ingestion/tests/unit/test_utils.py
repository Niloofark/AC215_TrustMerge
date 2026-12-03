import numpy as np
import pandas as pd
import pytest

import cli


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Deutsche Börse AG", "Deutsche Börse"),
        ("CIT Group Inc (DEL)", "CIT Group"),
        ("Volkswagen Group", "Volkswagen Group"),
        ("Gannett Co., Inc.", "Gannett"),
        ("China Coal Energy Co., Ltd.", "China Coal Energy"),
        ("Ford Motor Company", "Ford Motor Company"),
        ("Atlantia (company)", "Atlantia"),
        ("Fannie Mae (Fannie Mae)", "Fannie Mae (Fannie Mae)"),
        ("AG Barr", "AG Barr"),
        ("AG", "AG"),
        ("Thomas Swan & Co. Ltd.", "Thomas Swan & Co."),
        ("Forbes & Co Ltd", "Forbes & Co"),
        ("Haji Husein Alireza & Co. Ltd.", "Haji Husein Alireza & Co."),
        ("Example &  co. LIMITED", "Example &  co."),
        ("Example & Co.", "Example & Co."),
    ],
)
def test_strip_legal_suffix(raw, expected):
    assert cli.strip_legal_suffix(raw) == expected


def test_missing_name_stays_missing():
    assert pd.isna(cli.strip_legal_suffix(np.nan))
