# Architecture

Module-level detail behind the [README](../README.md) overview — what calls
what, and which parts are pure functions vs. BigQuery I/O.

## `src/raw_preprocessing` (builds `station_features_{hourly,daily}`)

Entry point: `make raw-preprocess` / `python -m raw_preprocessing` -> `pipeline.run()`. Module form of
the non-EDA cells of `EDA_Preprocess_Flood.ipynb`.

```
crawler.crawl_range                 (I/O: sisteminformasibanjir API, 1 request/day)
        |
parsing.flatten_records             (pure: nested JSON -> typed long frame, dedup)
        |
resampling.resample_hourly          (pure: hourly mean per station)
        |
outliers.flag_outliers              (pure: IQR / z-score / physical flags)
        |
resampling.to_wide                  (pure: pivot -> one column per station, hourly grid)
        |
outliers.clean_glitches             (pure, CLEAN_GLITCHES: out-of-range values + 1-3 h spikes -> NaN)
        |
gaps.observed_flags                 (pure: <station>__obs = 1 where measured, before any filling)
gaps.fill_gaps                      (pure: time interpolate -> ffill -> bfill, limit 6 h)
        |
resampling.to_daily_max             (pure, granularity daily only: hourly grid -> daily max;
                                     a day is observed if any of its hours is)
        |
features.add_calendar_features      (pure: CALENDAR_COLS, Indonesian holidays)
        |
storage.save_parquet / save_station_features   (I/O: local parquet; BigQuery only with --write-bq)
```

Everything except `crawler` and `storage` is pure and unit-tested
(`tests/raw_preprocessing/`). `CALENDAR_COLS` is defined here as the
producer and duplicated in `preprocessing.config` as the consumer; a test
asserts the two lists stay identical (same for `OBSERVED_SUFFIX`). With
`granularity: daily`, `hour` is always 0 — it's kept only so the column schema
matches `station_features`. `is_rainy_season` is no longer produced (it was
inverted and fully determined by `month`); `_merge_incremental` refuses to merge
into a table with the old schema and asks for one full crawl.

## `src/rainfall` (builds `rainfall_hourly`)

Entry point: `make rainfall` / `python -m rainfall` -> `pipeline.run()`.

```
frames.candidate_points             (pure: probe points over config grid bbox)
        |
client.discover_cells               (I/O: Open-Meteo snaps each point to its model cell;
                                     frames.dedupe_cells merges duplicates)
        |
client.fetch_range                  (I/O: time chunks x cell batches; RateLimited on HTTP 429)
frames.responses_to_frame           (pure: responses -> wide frame, one rain_<lat>_<lon> column per cell)
        |
frames.drop_future                  (pure: drop hours after now; the API also returns forecasts)
frames.merge_incremental            (pure, --incremental: replace rows from the overlap start)
        |
storage.save_parquet / save_rainfall   (I/O: local parquet; BigQuery WRITE_TRUNCATE with --write-bq)
```

In incremental mode the cells are recovered from the existing column names
(`frames.parse_cell_column`), so the grid isn't re-discovered. `analysis`
(`make rainfall-rank`) is offline: it reads the hourly water-level and
rainfall parquets, restricts to the train split (`preprocessing.split_data`)
and ranks cells per station by the peak lagged correlation between rain and
water-level rise (`level_rise`, `lagged_correlation`, `rank_cells` — pure and
unit-tested in `tests/rainfall/`).

## `src/preprocessing` (one-time bootstrap)

Entry point: `make preprocess` / `python -m preprocessing` -> `pipeline.run()`.
`granularity` (config or `--granularity`) selects the table set via
`config.table_id(name, granularity)`.

```
bigquery_io.load_station_features   (I/O: reads station_features_<granularity>)
        |
splitting.get_station_cols / split_data      (pure: train/val/test by ratio; skips calendar + __obs columns)
        |
imputation.compute_hourly_medians / fill_nan_hourly_median   (pure)
        |
scaling.fit_scalers / apply_scalers / to_bq_column           (pure)
features.encode_calendar                                     (pure: config `calendar` -> sin/cos + 0/1;
                                                              legacy is_rainy_season derived for old models)
features.delta_sources / delta_features                      (pure: ΔTMA 1/3 h of scaled level, target + upstream)
        |
features.top_cells_by_station       (pure: rain cells per station from rainfall_cell_ranking.csv)
bigquery_io.load_rainfall_cells     (I/O: reads those cells from rainfall_hourly)
features.rain_features / fit_rain_scalers / apply_rain_scalers   (pure: catchment mean,
                                     1/3/6 h sums over the full history, log1p + MinMax fit on train)
        |
metadata.build_metadata             (pure: feature cols per station, rain cells, ΔTMA sources,
                                     calendar ablation cols, observed cols, fill medians)
storage.save_preprocessed_data / save_metadata / save_scalers  (I/O: writes *_<granularity>)
```

Rain features are hourly-only and switched by `rainfall.enabled` in
`config/preprocessing.yaml`. Every model gets `base_feature_cols` (all
stations + calendar); `feature_cols_by_station` adds the target station's
ΔTMA and rain columns. `calendar_ablation_cols` lists the columns the `_nocal`
variants drop, and `observed_cols` names the per-station observation flags in
`preprocessed_data` that the notebooks use to score measured targets only. Rain scalers are stored in the scalers table next to the
station scalers, keyed by column name. `splitting`, `imputation`, `scaling`,
`features` and `metadata` have no BigQuery dependency and are unit-tested
directly (see `tests/preprocessing/`). `bigquery_io` and `storage` are I/O
boundaries and are not unit-tested — they're exercised by actually running
the pipeline against a real project/dataset.

## `src/prediction` (per-request forecast)

Entry point: `predict.main()` -> `pipeline.forecast_latest()`.

```
best_model.load_best_model     (I/O: queries/prediction/*.sql — model_selection + {model}_weights;
                                 n_features per station from metadata; a weights row with
                                 horizon NULL is a MIMO model, split per horizon by
                                 architectures.HorizonOutput)
data.load_recent_scaled        (I/O: reads prediction.yaml's station_features + rainfall,
                                 rebuilds features with preprocessing's functions,
                                 stored fill medians, calendar/ΔTMA columns and scalers)
        |
features.split_model_name / feature_cols_for   (pure: "_norain"/"_nocal" variants, columns per station)
windowing.torch_window / prophet_frame   (pure: shape data for inference)
        |
inference.forecast_torch / forecast_prophet   (runs the loaded model)
        |
scalers.inverse_transform      (pure: scaled prediction -> cm)
        |
storage.save_forecast          (I/O: optional, --write-bq)
```

`features`, `windowing` and `scalers.inverse_transform` are pure and
unit-tested (`tests/prediction/`). `data.load_recent_scaled` imports the
feature functions from `preprocessing` instead of re-implementing them, and
takes the fill medians, rain cells and scalers from the stored metadata and
scalers tables, so serving features match training exactly. Metadata from
before the rain/calendar change (no `fill_medians`/`calendar_feature_cols`)
is still served the old way. It passes its own tables from
`config/prediction.yaml`, so switching `preprocessing`'s granularity never
changes what the deployed model receives.

## Queries and BigQuery access

```
queries/common/        select_all_ordered.sql, rainfall_cells.sql   (used by preprocessing, rainfall, raw_preprocessing, prediction)
queries/prediction/    model_selection_latest.sql, metadata_latest.sql, scalers.sql,
                       prophet_weights.sql, torch_weights.sql

query_loader.load_query(name, table=, columns=)   (pure: read .sql, validate + fill {table}/{columns})
        |
bq.run_query(client, name, table=, columns=, params=)   (I/O: QueryJobConfig with @parameters, 10 min timeout -> DataFrame)
```

`query_loader` is pure and unit-tested (`tests/test_query_loader.py` renders
every file in `queries/`, so a stray `{` or a missing file fails CI). Callers
never build SQL strings: filters are `@param IS NULL OR col = @param`, passed
as `bq.scalar_param(...)` (`None` = no filter). Each package owns a thin
`get_client()` that calls `bq.make_client(PROJECT_ID, LOCATION)` with its own
config, so `prediction` uses `prediction.yaml`'s project, not
`preprocessing`'s. `queries/` is copied into the Docker image and listed in
`.gcloudignore`.

## Config loading

`src/settings.py` reads `config/{name}.yaml` relative to the repo root at
import time; `GCP_PROJECT`, `BQ_DATASET` and `BQ_LOCATION` env vars override
the YAML's `project`, `dataset` and `location`. `raw_preprocessing/config.py`, `rainfall/config.py`,
`preprocessing/config.py` and `prediction/config.py` each call `load_config` once at module import and
derive their table-path constants from it — so importing any of these
packages requires the corresponding YAML file
to exist, but does not require GCP credentials or network access.

## Testing

```
uv run pytest
```

`pyproject.toml` sets `pythonpath = ["src"]` so tests import packages the
same way `main.py` does (`sys.path` pointed at `src/`), without needing a
package install. Tests are limited to pure-logic modules; nothing talks to
BigQuery.
