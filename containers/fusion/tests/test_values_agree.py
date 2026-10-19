from fusion_engine.scoring import values_agree


def test_same_fact_rules():
    assert values_agree("name", "Volkswagen group", "Volkswagen Group")          # same words
    assert not values_agree("name", "Volkswagen", "Volkswagen Group")
    assert values_agree("assets", "446900000000", "450000000000")                # within 2%
    assert not values_agree("assets", "323400000000", "446900000000")
    assert values_agree("founded", "1937-05-28", "1937-01-01")                   # same year
    assert not values_agree("industry", "Major Banks", "Banks")                  # identical only
    assert not values_agree("city", "", "Wolfsburg")


def test_keypeople_source_supports_a_combined_list():
    fused = '["Samuel Smith (watchmaker)", "Candace Bradshaw"]'
    assert values_agree("keypeople", '["Samuel Smith (watchmaker)"]', fused)
    assert values_agree("keypeople", '["Candace Bradshaw"]', fused)
    assert not values_agree("keypeople", '["Someone Else"]', fused)
