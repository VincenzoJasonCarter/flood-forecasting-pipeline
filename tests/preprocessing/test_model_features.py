import json

import numpy as np
import pandas as pd
import pytest

from preprocessing.config import CALENDAR_BINARY, CALENDAR_COLS, CALENDAR_CYCLICAL
from preprocessing.features import (CALENDAR_FEATURE_COLS, apply_rain_scalers, calendar_ablation_cols,
                                    calendar_feature_cols, delta_feature_col, delta_features, delta_sources,
                                    encode_calendar, fit_rain_scalers, rain_feature_col, rain_features,
                                    rain_missing_hours, top_cells_by_station)
from preprocessing.imputation import compute_hourly_medians, medians_from_json, medians_to_json
from preprocessing.metadata import build_metadata


def _calendar_frame():
    idx = pd.date_range("2024-01-01", periods=48, freq="h", name="datetime")
    df = pd.DataFrame({"Station A": 0.5}, index=idx)
    df["hour"] = idx.hour
    df["month"] = idx.month
    df["day_of_week"] = idx.dayofweek
    df["is_weekend"] = (idx.dayofweek >= 5).astype(int)
    df["is_holiday"] = 0
    return df


def test_encode_calendar_replaces_raw_columns_with_sin_cos():
    out = encode_calendar(_calendar_frame())
    assert out.columns.tolist() == ["Station A"] + CALENDAR_FEATURE_COLS
    assert out[CALENDAR_FEATURE_COLS].abs().max().max() <= 1.0


def test_encode_calendar_makes_midnight_and_23h_neighbours():
    out = encode_calendar(_calendar_frame())
    h0, h23, h12 = (out.loc[f"2024-01-01 {h:02d}:00", ["hour_sin", "hour_cos"]].to_numpy() for h in (0, 23, 12))
    assert np.linalg.norm(h0 - h23) < np.linalg.norm(h0 - h12)


def test_calendar_cols_cover_every_raw_calendar_column():
    encoded = {c.rsplit("_", 1)[0] for c in CALENDAR_FEATURE_COLS if c.endswith(("_sin", "_cos"))}
    assert encoded | {c for c in CALENDAR_FEATURE_COLS if c in CALENDAR_COLS} == set(CALENDAR_COLS)


def test_configured_calendar_features_are_the_default():
    assert calendar_feature_cols(CALENDAR_CYCLICAL, CALENDAR_BINARY) == CALENDAR_FEATURE_COLS
    assert "is_rainy_season" not in CALENDAR_FEATURE_COLS


def test_encode_calendar_keeps_only_requested_features_and_passes_other_columns():
    df = _calendar_frame().assign(**{"Station A__obs": 1})
    out = encode_calendar(df, ["month_sin", "month_cos", "is_holiday"])
    assert out.columns.tolist() == ["Station A", "Station A__obs", "month_sin", "month_cos", "is_holiday"]


def test_encode_calendar_derives_legacy_is_rainy_season_with_old_encoding():
    # Model lama dilatih dengan is_rainy_season terbalik: 0 = Nov-Apr, 1 = Mei-Okt.
    idx = pd.DatetimeIndex(["2024-01-01", "2024-07-01"], name="datetime")
    df = pd.DataFrame({"Station A": 0.5, "hour": 0, "month": idx.month, "day_of_week": 0,
                       "is_weekend": 0, "is_holiday": 0}, index=idx)
    out = encode_calendar(df, CALENDAR_FEATURE_COLS + ["is_rainy_season"])
    assert out["is_rainy_season"].tolist() == [0, 1]
    # kolom lama yang masih ada di station_features versi lama dipakai apa adanya, tidak dobel
    out_old = encode_calendar(df.assign(is_rainy_season=[0, 1]), CALENDAR_FEATURE_COLS + ["is_rainy_season"])
    assert out_old.columns.tolist() == out.columns.tolist()


def test_calendar_ablation_cols_pick_both_halves_of_cyclical_pairs():
    cols = ["hour_sin", "hour_cos", "day_of_week_sin", "day_of_week_cos", "is_weekend", "is_holiday"]
    assert calendar_ablation_cols(cols, ["day_of_week", "is_weekend"]) ==         ["day_of_week_sin", "day_of_week_cos", "is_weekend"]


def test_delta_sources_add_upstream_and_reject_unknown_station():
    assert delta_sources(["A", "B"], {"B": ["A"]}) == {"A": ["A"], "B": ["B", "A"]}
    with pytest.raises(KeyError):
        delta_sources(["A", "B"], {"B": ["Z"]})


def test_delta_features_difference_scaled_level_and_share_columns():
    idx = pd.date_range("2024-01-01", periods=5, freq="h", name="datetime")
    df = pd.DataFrame({"Pos A": [0.0, 0.1, 0.3, 0.6, 0.6], "Pos B": 0.2}, index=idx)
    feats, cols = delta_features(df, {"Pos A": ["Pos A"], "Pos B": ["Pos B", "Pos A"]}, [1, 3],
                                 {"Pos A": "Pos_A", "Pos B": "Pos_B"})

    a1, a3 = delta_feature_col("Pos_A", 1), delta_feature_col("Pos_A", 3)
    assert cols == {"Pos A": [a1, a3], "Pos B": [delta_feature_col("Pos_B", 1), delta_feature_col("Pos_B", 3), a1, a3]}
    assert feats.columns.tolist() == [a1, a3, delta_feature_col("Pos_B", 1), delta_feature_col("Pos_B", 3)]
    np.testing.assert_allclose(feats[a1], [0.0, 0.1, 0.2, 0.3, 0.0])
    np.testing.assert_allclose(feats[a3], [0.0, 0.0, 0.0, 0.6, 0.5])   # jam tanpa riwayat cukup -> 0


def test_top_cells_by_station_keeps_order_and_skips_nan():
    ranking = pd.DataFrame([
        {"station": "A", "cell": "c1", "corr": 0.2},
        {"station": "A", "cell": "c2", "corr": 0.5},
        {"station": "A", "cell": "c3", "corr": float("nan")},
        {"station": "B", "cell": "c3", "corr": 0.4},
    ])
    assert top_cells_by_station(ranking, 2) == {"A": ["c2", "c1"], "B": ["c3"]}


def _rain():
    idx = pd.date_range("2024-01-01", periods=6, freq="h", name="datetime")
    return pd.DataFrame({"c1": [0, 2, 0, 4, 0, 0], "c2": [0, 0, 2, 0, 0, 0]}, index=idx, dtype=float)


def test_rain_features_average_cells_then_accumulate():
    rain = _rain()
    feats, cols = rain_features(rain, {"Pos A": ["c1", "c2"]}, [1, 3], {"Pos A": "Pos_A"}, rain.index)

    assert cols == {"Pos A": [rain_feature_col("Pos_A", 1), rain_feature_col("Pos_A", 3)]}
    assert feats["rain_Pos_A_1h"].tolist() == [0, 1, 1, 2, 0, 0]
    assert feats["rain_Pos_A_3h"].tolist() == [0, 1, 2, 4, 3, 2]


def test_rain_features_fill_hours_without_rain_data_with_zero():
    rain = _rain()
    index = pd.date_range("2024-01-01 04:00", periods=4, freq="h", name="datetime")  # 2 jam di luar data
    feats, _ = rain_features(rain, {"Pos A": ["c1"]}, [1], {"Pos A": "Pos_A"}, index)
    assert feats["rain_Pos_A_1h"].tolist() == [0, 0, 0, 0]


def test_rain_missing_hours_counts_hours_without_any_cell_per_split():
    rain = _rain()
    rain.loc[rain.index[1], "c1"] = np.nan                       # c2 still has data: not missing
    rain.loc[rain.index[2], ["c1", "c2"]] = np.nan               # no cell: missing
    index = pd.date_range("2024-01-01", periods=8, freq="h", name="datetime")   # last 2 h outside data
    splits = {"train": index[:4], "val": index[4:6], "test": index[6:]}

    out = rain_missing_hours(rain, {"Pos A": ["c1", "c2"]}, splits)

    assert out == {"Pos A": {"train": {"hours": 1, "pct": 25.0},
                             "val": {"hours": 0, "pct": 0.0},
                             "test": {"hours": 2, "pct": 100.0}}}


def test_rain_features_reject_missing_cells():
    with pytest.raises(KeyError):
        rain_features(_rain(), {"Pos A": ["c9"]}, [1], {"Pos A": "Pos_A"}, _rain().index)


def test_rain_scalers_fit_log1p_range_of_train():
    feats = pd.DataFrame({"r": [0.0, 1.0, 9.0, 99.0]})
    scalers = fit_rain_scalers(feats.iloc[:3], ["r"])
    out = apply_rain_scalers(feats, scalers, ["r"])

    assert out["r"].iloc[0] == 0.0
    assert out["r"].iloc[2] == pytest.approx(1.0)
    assert out["r"].iloc[3] == pytest.approx(np.log1p(99) / np.log1p(9))  # di luar range train > 1


def test_medians_json_roundtrip():
    idx = pd.DatetimeIndex(["2024-01-01 00:00", "2024-01-01 01:00", "2024-01-02 00:00"])
    medians = compute_hourly_medians(pd.DataFrame({"A": [10.0, 30.0, 20.0]}, index=idx), ["A"])
    back = medians_from_json(json.loads(json.dumps(medians_to_json(medians))))
    pd.testing.assert_series_equal(back["A"], medians["A"], check_names=False, check_index_type=False)


def test_build_metadata_feature_sets():
    medians = {"A": pd.Series({0: 1.0}), "B": pd.Series({0: 2.0})}
    meta = build_metadata(["A", "B"], {"A": "A", "B": "B"}, medians, "hourly",
                          {"A": ["c1"]}, {"A": ["rain_A_1h", "rain_A_3h"]}, [1, 3],
                          delta_hours=[1], delta_sources_by_station={"A": ["A"], "B": ["B", "A"]},
                          delta_cols_by_station={"A": ["dtma_A_1h"], "B": ["dtma_B_1h", "dtma_A_1h"]},
                          observed_cols={"A": "A__obs", "B": "B__obs"})

    base = ["A", "B"] + CALENDAR_FEATURE_COLS
    assert meta["base_feature_cols"] == base
    assert meta["feature_cols"] == base
    assert meta["feature_cols_by_station"] == {"A": base + ["dtma_A_1h", "rain_A_1h", "rain_A_3h"],
                                               "B": base + ["dtma_B_1h", "dtma_A_1h"]}
    assert meta["rain_accum_hours"] == [1, 3]
    assert meta["calendar_feature_cols"] == CALENDAR_FEATURE_COLS
    assert meta["calendar_ablation_cols"] == calendar_ablation_cols(CALENDAR_FEATURE_COLS, ["day_of_week", "is_weekend", "is_holiday"])
    assert meta["delta_hours"] == [1]
    assert meta["observed_cols"] == {"A": "A__obs", "B": "B__obs"}
    json.dumps(meta)  # harus bisa disimpan sebagai payload JSON


def test_build_metadata_keeps_rain_missing_hours():
    medians = {"A": pd.Series({0: 1.0})}
    missing = {"A": {"train": {"hours": 3, "pct": 0.1}}}
    meta = build_metadata(["A"], {"A": "A"}, medians, "hourly", rain_missing_hours_by_station=missing)
    assert meta["rain_missing_hours_by_station"] == missing
    assert build_metadata(["A"], {"A": "A"}, medians, "hourly")["rain_missing_hours_by_station"] == {}
