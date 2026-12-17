import numpy as np
import pandas as pd
import pytest

from preprocessing.checks import big_rises, constant_runs, observed_levels, yearly_medians


def _frame():
    idx = pd.date_range("2023-12-31 20:00", periods=12, freq="h", name="datetime")
    df = pd.DataFrame({
        "A": [10, 10, 10, 10, 200, 210, 10, 10, 10, 10, 10, 20],
        "B": [5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16],
        "A__obs": [1, 1, 1, 1, 1, 1, 1, 1, 0, 1, 1, 1],
        "B__obs": 1,
    }, index=idx, dtype=float)
    return df


def test_observed_levels_blank_out_filled_values():
    levels = observed_levels(_frame(), ["A", "B"])
    assert np.isnan(levels["A"].iloc[8])
    assert levels["B"].notna().all()


def test_yearly_medians_use_measured_values_per_year():
    levels = observed_levels(_frame(), ["A", "B"])
    med = yearly_medians(levels)
    assert list(med.index) == [2023, 2024]
    assert med.loc[2023, "A"] == 10           # 4 hours in 2023, all 10
    assert med.loc[2024, "B"] == pytest.approx(np.median([9, 10, 11, 12, 13, 14, 15, 16]))
    assert med.loc[2024, "n_hours_A"] == 7     # one filled hour left out


def test_big_rises_lists_hourly_jumps_with_context():
    levels = observed_levels(_frame(), ["A", "B"])
    rises = big_rises(levels, threshold_cm=150, context_hours=2)
    assert len(rises) == 1
    r = rises.iloc[0]
    assert (r["station"], r["datetime"], r["rise_cm"]) == ("A", pd.Timestamp("2024-01-01 00:00"), 190)
    assert [r[f"t{k:+d}"] for k in (-2, -1, 0, 1, 2)] == [10, 10, 200, 210, 10]


def test_big_rises_skip_pairs_across_a_gap_in_the_index():
    levels = observed_levels(_frame(), ["A", "B"]).drop(pd.Timestamp("2023-12-31 23:00"))
    assert big_rises(levels, threshold_cm=150).empty


def test_constant_runs_are_broken_by_filled_hours_and_sorted_longest_first():
    levels = observed_levels(_frame(), ["A", "B"])
    runs = constant_runs(levels, top=2)
    a = runs[runs["station"] == "A"].reset_index(drop=True)
    assert a.loc[0, ["value_cm", "n_hours"]].tolist() == [10, 4]
    assert a.loc[0, "start"] == pd.Timestamp("2023-12-31 20:00")
    assert a.loc[0, "end"] == pd.Timestamp("2023-12-31 23:00")
    assert a.loc[1, "n_hours"] == 2   # 10, 10 before the filled hour (the run after it is also 2)
    assert (runs[runs["station"] == "B"]["n_hours"] == 1).all()
