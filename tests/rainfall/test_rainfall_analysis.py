import numpy as np
import pandas as pd

from rainfall.analysis import lagged_correlation, level_rise, rank_cells
from rainfall.frames import cell_column


def _synthetic(lag=5, hours=2000, seed=0):
    """Hujan acak di dua sel; muka air naik `lag` jam setelah hujan di sel A saja."""
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2024-01-01", periods=hours, freq="h", name="datetime")
    rain_a = rng.gamma(0.3, 5, hours) * (rng.random(hours) < 0.1)
    rain_b = rng.gamma(0.3, 5, hours) * (rng.random(hours) < 0.1)
    rise = pd.Series(rain_a, index=idx).shift(lag).fillna(0) + rng.normal(0, 0.1, hours).clip(0)
    level = 100 + rise.cumsum() - np.arange(hours) * rise.mean()  # resesi pelan supaya tidak naik terus
    a, b = cell_column(-6.7, 106.9), cell_column(-6.2, 106.6)
    rain = pd.DataFrame({a: rain_a, b: rain_b}, index=idx)
    return rain, level, a, b


def test_level_rise_ignores_falling_level():
    rise = level_rise(pd.Series([10.0, 12.0, 11.0, 15.0]))
    assert rise.tolist()[1:] == [2.0, 0.0, 4.0]


def test_lagged_correlation_peaks_at_true_lag():
    rain, level, a, _ = _synthetic(lag=5)
    corr = lagged_correlation(rain[a], level_rise(level), max_lag=12, smooth_hours=1)
    assert corr.idxmax() == 5


def test_rank_cells_puts_responsible_cell_first():
    rain, level, a, b = _synthetic(lag=5)
    ranking = rank_cells(rain, level, max_lag=12, smooth_hours=1)

    assert ranking["cell"].tolist() == [a, b]
    assert ranking.loc[0, "best_lag_h"] == 5
    assert (ranking.loc[0, "lat"], ranking.loc[0, "lon"]) == (-6.7, 106.9)


def test_rank_cells_uses_only_overlapping_hours():
    rain, level, a, _ = _synthetic(lag=3)
    ranking = rank_cells(rain, level.iloc[:500], max_lag=6, smooth_hours=1)
    assert ranking.loc[0, "cell"] == a


def test_in_catchment_box_is_inclusive():
    from rainfall.analysis import in_catchment
    box = {"lat_min": -6.8, "lat_max": -6.6, "lon_min": 106.8, "lon_max": 107.0}
    assert in_catchment(-6.6, 106.8, box)
    assert in_catchment(-6.7, 106.9, box)
    assert not in_catchment(-6.5, 106.9, box)    # north of the station: downstream
    assert not in_catchment(-6.7, 107.1, box)


def test_rank_cells_drops_cells_outside_catchment():
    rain, level, a, b = _synthetic(lag=5)
    box = {"lat_min": -6.9, "lat_max": -6.5, "lon_min": 106.5, "lon_max": 107.0}   # a inside, b outside
    ranking = rank_cells(rain, level, max_lag=12, smooth_hours=1, catchment=box)
    assert ranking["cell"].tolist() == [a]


def test_rank_cells_raises_when_no_cell_in_catchment():
    import pytest
    rain, level, _, _ = _synthetic(lag=5)
    box = {"lat_min": -5.0, "lat_max": -4.0, "lon_min": 100.0, "lon_max": 101.0}
    with pytest.raises(ValueError, match="catchment"):
        rank_cells(rain, level, max_lag=12, smooth_hours=1, catchment=box)


def test_every_station_has_a_valid_catchment_box():
    from rainfall.config import BBOX, CATCHMENTS
    from settings import load_config
    stations = load_config("dashboard")["stations"]
    assert set(CATCHMENTS) == set(stations)
    lat_min, lat_max, lon_min, lon_max = BBOX
    for station, box in CATCHMENTS.items():
        assert box["lat_min"] < box["lat_max"] and box["lon_min"] < box["lon_max"], station
        # cell centres can sit up to one grid row (~0.07 deg) outside the probe box
        assert lat_min - 0.1 <= box["lat_min"] and box["lat_max"] <= lat_max + 0.1, station
        assert lon_min - 0.1 <= box["lon_min"] and box["lon_max"] <= lon_max + 0.1, station
        # rivers flow north: the catchment lies south of the gauge (at most one grid row north)
        assert box["lat_max"] <= stations[station]["lat"] + 0.08, station


def test_survey_spans_two_wet_seasons_inside_train_period():
    from rainfall.config import SURVEY_END, SURVEY_START
    start, end = pd.Timestamp(SURVEY_START), pd.Timestamp(SURVEY_END)
    assert end < pd.Timestamp("2025-02-21")
    wet_seasons = {y for y in range(start.year, end.year + 1)
                   if start <= pd.Timestamp(f"{y}-12-01") and pd.Timestamp(f"{y + 1}-02-28") <= end}
    assert len(wet_seasons) >= 2
