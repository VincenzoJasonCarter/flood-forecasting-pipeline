"""Data-quality checks on hourly water levels, for the data chapter (subbab 3.3-3.4).

Investigation only: nothing is cleaned or changed. Every check uses measured values only
(`<station>__obs` = 1); gap-filled hours are blanked out, so interpolation cannot create
or hide a jump or a flat run.

1. Median water level per year per station: a step between years points at a level shift
   (gauge moved, zero datum changed) rather than a trend. KPSS rejects stationarity strongly
   at Krukut Hulu and Cipinang Hulu.
2. Rises of at least `--rise-cm` (default 150) cm within one hour, with +/- `--context` hours
   of levels around each, to tell real flood fronts from sensor spikes.
3. Longest runs of one constant value per station (e.g. Angke Hulu around 35 cm), which can
   mean a stuck sensor.

Usage (from src/, needs artifacts/station_features_hourly.parquet from raw_preprocessing):
    python -m preprocessing.checks
    python -m preprocessing.checks --rise-cm 100 --context 12 --top 10
Writes CSVs to artifacts/data_checks/.
"""

import argparse
import logging
from pathlib import Path

import numpy as np
import pandas as pd

from logging_setup import configure_logging
from raw_preprocessing.config import default_output_path, observed_col, station_columns

logger = logging.getLogger(__name__)

OUTPUT_DIR = Path(__file__).resolve().parents[2] / "artifacts" / "data_checks"


def observed_levels(features, stations):
    """Water levels (cm) of `stations` with gap-filled hours set to NaN."""
    out = {}
    for station in stations:
        flag = observed_col(station)
        level = features[station].astype(float)
        out[station] = level.where(features[flag].astype(bool)) if flag in features else level
    return pd.DataFrame(out, index=features.index)


def yearly_medians(levels):
    """Median measured level per calendar year (rows) and station, plus n_hours_<station>."""
    by_year = levels.groupby(levels.index.year)
    out = by_year.median()
    counts = by_year.count().add_prefix("n_hours_")
    out.index.name = counts.index.name = "year"
    return pd.concat([out, counts], axis=1)


def big_rises(levels, threshold_cm=150, context_hours=6):
    """Hourly rises >= threshold_cm between two consecutive measured hours, one row per rise,
    with the levels from t-context to t+context in columns t-6 .. t+6 (NaN = not measured)."""
    one_hour = pd.Timedelta(hours=1)
    consecutive = pd.Series(levels.index, index=levels.index).diff() == one_hour
    offsets = range(-context_hours, context_hours + 1)
    rows = []
    for station in levels.columns:
        level = levels[station]
        rise = level.diff().where(consecutive)
        for t in rise.index[rise >= threshold_cm]:
            context = level.reindex([t + k * one_hour for k in offsets]).to_numpy()
            rows.append({"station": station, "datetime": t, "rise_cm": float(rise[t]),
                         **{f"t{k:+d}": v for k, v in zip(offsets, context)}})
    columns = ["station", "datetime", "rise_cm"] + [f"t{k:+d}" for k in offsets]
    return pd.DataFrame(rows, columns=columns)


def constant_runs(levels, top=5):
    """The `top` longest runs of one unchanged measured value per station, longest first.
    A run is broken by a different value, a non-measured hour, or a gap in the index."""
    one_hour = pd.Timedelta(hours=1)
    gap = pd.Series(levels.index, index=levels.index).diff() != one_hour
    rows = []
    for station in levels.columns:
        level = levels[station]
        new_run = gap | level.isna() | (level != level.shift())
        run_id = new_run.cumsum()
        runs = (pd.DataFrame({"value": level, "run": run_id, "t": levels.index})[level.notna()]
                .groupby("run").agg(value_cm=("value", "first"), start=("t", "first"), end=("t", "last"),
                                    n_hours=("t", "size")))
        runs = runs.sort_values("n_hours", ascending=False, kind="stable").head(top)
        rows.append(runs.assign(station=station))
    out = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()
    return out[["station", "value_cm", "n_hours", "start", "end"]]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--features", type=Path, default=default_output_path("hourly"),
                        help="Parquet station_features_hourly (output raw_preprocessing).")
    parser.add_argument("--rise-cm", type=float, default=150, help="Minimum hourly rise to list (cm).")
    parser.add_argument("--context", type=int, default=6, help="Hours of context before/after a rise.")
    parser.add_argument("--top", type=int, default=5, help="Longest constant runs listed per station.")
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    args = parser.parse_args()
    configure_logging()

    features = pd.read_parquet(args.features)
    stations = station_columns(features.columns)
    levels = observed_levels(features, stations)
    logger.info("%s | %s -> %s | %d stations, measured hours: %s", args.features.name, levels.index[0],
                levels.index[-1], len(stations), levels.count().to_dict())

    args.output_dir.mkdir(parents=True, exist_ok=True)
    medians = yearly_medians(levels)
    rises = big_rises(levels, args.rise_cm, args.context)
    runs = constant_runs(levels, args.top)
    for name, frame in (("yearly_median_cm", medians), ("big_rises", rises), ("constant_runs", runs)):
        path = args.output_dir / f"{name}.csv"
        frame.to_csv(path, index=name == "yearly_median_cm")
        logger.info("Saved: %s (%d rows)", path, len(frame))

    with pd.option_context("display.width", 160, "display.max_columns", 20):
        print("\nMedian TMA per tahun (cm):")
        print(medians[stations].round(1).to_string())
        print(f"\nKenaikan >= {args.rise_cm:g} cm/jam per stasiun:")
        print(rises.groupby("station").size().reindex(stations, fill_value=0).to_string())
        print("\nRun nilai konstan terpanjang per stasiun:")
        print(runs.groupby("station").head(1).to_string(index=False))


if __name__ == "__main__":
    np.seterr(all="ignore")
    main()
