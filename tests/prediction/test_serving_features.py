import pytest

from prediction.features import (ModelVariant, feature_cols_for, parse_model_name, required_history,
                                 split_model_name, variant_feature_cols)

META = {
    "feature_cols": ["A", "B", "cal"],
    "base_feature_cols": ["A", "B", "cal"],
    "feature_cols_by_station": {"A": ["A", "B", "cal", "rain_A_1h"], "B": ["A", "B", "cal"]},
    "rain_cols_by_station": {"A": ["rain_A_1h"]},
    "rain_accum_hours": [1, 3, 24],
}

NEW_META = {
    "base_feature_cols": ["A", "B", "hour_sin", "dow_sin", "is_holiday"],
    "feature_cols": ["A", "B", "hour_sin", "dow_sin", "is_holiday"],
    "calendar_ablation_cols": ["dow_sin", "is_holiday"],
    "feature_cols_by_station": {
        "A": ["A", "B", "hour_sin", "dow_sin", "is_holiday", "dtma_A_1h", "rain_A_1h"],
        "B": ["A", "B", "hour_sin", "dow_sin", "is_holiday", "dtma_B_1h", "dtma_A_1h"],
    },
    "rain_cols_by_station": {"A": ["rain_A_1h"]},
    "rain_accum_hours": [1, 3, 6],
    "delta_hours": [1, 12],
}


def test_split_model_name():
    assert split_model_name("lstm") == ("lstm", True, True)
    assert split_model_name("tft_norain") == ("tft", False, True)
    assert split_model_name("prophet_norain") == ("prophet", False, True)
    assert split_model_name("gru_nocal") == ("gru", True, False)
    assert split_model_name("gru_nocal_norain") == ("gru", False, False)


def test_feature_cols_for_station_with_and_without_rain():
    assert feature_cols_for(META, "A") == ["A", "B", "cal", "rain_A_1h"]
    assert feature_cols_for(META, "A", use_rain=False) == ["A", "B", "cal"]
    assert feature_cols_for(META, "B") == ["A", "B", "cal"]


def test_feature_cols_for_keeps_delta_without_rain_and_drops_ablated_calendar():
    assert feature_cols_for(NEW_META, "A", use_rain=False) == ["A", "B", "hour_sin", "dow_sin", "is_holiday", "dtma_A_1h"]
    assert feature_cols_for(NEW_META, "B", use_calendar_extra=False) == ["A", "B", "hour_sin", "dtma_B_1h", "dtma_A_1h"]


def test_feature_cols_for_nocal_needs_ablation_list_in_metadata():
    with pytest.raises(RuntimeError, match="calendar_ablation_cols"):
        feature_cols_for(META, "A", use_calendar_extra=False)


def test_feature_cols_for_old_metadata_uses_shared_feature_cols():
    old = {"feature_cols": ["A", "B", "hour"]}
    assert feature_cols_for(old, "A") == ["A", "B", "hour"]


def test_required_history_covers_longest_rain_and_delta_window():
    assert required_history(META, 72) == 72 + 24 - 1
    assert required_history({"feature_cols": []}, 72) == 72
    assert required_history(NEW_META, 72) == 72 + 12   # Δ12 jam butuh 12 baris sebelum jendela


VARIANT_META = {
    **NEW_META,
    "station_cols": ["A", "B"],
    "column_map": {"A": "A", "B": "B"},
    "delta_cols_by_station": {"A": ["dtma_A_1h"], "B": ["dtma_B_1h", "dtma_A_1h"]},
}


def test_parse_model_name_reads_every_variant_suffix_in_any_order():
    assert parse_model_name("lstm") == ModelVariant("lstm")
    assert parse_model_name("gru_single_norain") == ModelVariant("gru", use_rain=False, use_other_stations=False)
    assert parse_model_name("tft_norain_single") == ModelVariant("tft", use_rain=False, use_other_stations=False)
    assert parse_model_name("lstm_single_nocal") == ModelVariant("lstm", use_calendar_extra=False,
                                                                  use_other_stations=False)
    assert split_model_name("gru_single_norain") == ("gru", False, True)


def test_single_variant_keeps_only_target_level_its_delta_calendar_and_rain():
    # B: Δ of its own level stays, Δ of upstream A goes, the other station's level goes
    assert feature_cols_for(VARIANT_META, "B", use_other_stations=False) == \
        ["B", "hour_sin", "dow_sin", "is_holiday", "dtma_B_1h"]
    assert feature_cols_for(VARIANT_META, "A", use_other_stations=False) == \
        ["A", "hour_sin", "dow_sin", "is_holiday", "dtma_A_1h", "rain_A_1h"]
    assert variant_feature_cols(VARIANT_META, "A", parse_model_name("lstm_single_norain")) == \
        ["A", "hour_sin", "dow_sin", "is_holiday", "dtma_A_1h"]



def test_nodelta_variant_drops_every_delta_column():
    assert parse_model_name("gru_nodelta_single") == ModelVariant("gru", use_other_stations=False, use_delta=False)
    assert feature_cols_for(VARIANT_META, "B", use_delta=False) == ["A", "B", "hour_sin", "dow_sin", "is_holiday"]
    assert variant_feature_cols(VARIANT_META, "A", parse_model_name("lstm_nodelta")) == \
        ["A", "B", "hour_sin", "dow_sin", "is_holiday", "rain_A_1h"]


def test_w1_variant_changes_only_the_loss_not_the_columns():
    v = parse_model_name("gru_w1")
    assert v == ModelVariant("gru", event_weighted=False)
    assert variant_feature_cols(VARIANT_META, "B", v) == feature_cols_for(VARIANT_META, "B")
