"""Vendored copy of the MaDI-Bench fusion evaluation code (unchanged).

Source: https://github.com/wbsg-uni-mannheim/MaDI-Bench, madi_bench/evaluation/
Commit: 062058d09c8abd97026e6d4e9908b433753f58d3 (2026-10-09)
Files:  fusion_rules.py, fusion_gold.py, fusion_score.py (byte-identical; see tests/integration/test_madi_vendored.py)

Why vendored: the full madi_bench package pulls in PyDI and its heavy dependencies, while these three
files need only pandas. Do not edit them; to update, copy the files from a newer pinned commit and
update MADI_COMMIT in config.py (and the copy in containers/fusion).
"""
