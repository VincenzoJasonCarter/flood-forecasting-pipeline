# Flood Forecasting Pipeline

End-to-end forecast serving for river water-level stations. Given a model
already trained and selected as "best" (Prophet, LSTM, GRU, or TFT — weights
and selection results already live in BigQuery), this pipeline pulls the
freshest raw sensor data, preprocesses it the same way the training data was
prepared, runs inference, and returns the forecast in real units (cm).

The training code itself lives in the Colab notebooks under
[`notebooks_training/`](notebooks_training/) — the four candidate models don't
need retraining, so only the serving path (preprocessing + inference) is
packaged as the `src/` pipeline. How the candidates compared is summarised in
[Training results](#training-results).

## Project layout

```
.
├── main.py                  # production entrypoint (runs the forecast pipeline)
├── Makefile                 # every command below (make help)
├── pyproject.toml / uv.lock # dependencies
├── .env.example             # template for .env (API token, optional project/dataset overrides)
├── Dockerfile               # image of the hourly Cloud Run job
├── config/
│   ├── raw_preprocessing.yaml # API endpoint + BigQuery table names used by src/raw_preprocessing
│   ├── rainfall.yaml        # Open-Meteo model, grid box, survey period, per-station catchment boxes
│   ├── preprocessing.yaml   # BigQuery project/dataset/table names used by src/preprocessing
│   ├── prediction.yaml      # BigQuery project/dataset/table names + lookback/horizons used by src/prediction
│   └── dashboard.yaml       # dashboard: stations, Siaga thresholds, report settings
├── queries/                 # every BigQuery SQL statement, as .sql files (common/, prediction/, dashboard/)
├── notebooks_training/      # Colab notebooks, each standalone
│   ├── 00_Preprocessing     # how preprocessing runs (make preprocess) and checks on its tables
│   ├── 01_Prophet … 04_TFT  # train one candidate (+ ablation variants via flags), write weights/metrics/XAI
│   ├── 05_Model_Selection   # pick the best model -> model_selection_hourly
│   ├── 06_Training_Report   # test-set report, ablations, Siaga scores, run log, XAI ranking
│   └── 07_Tuning            # random-search tuning of LSTM/GRU/TFT -> tuning_best_hourly
├── deploy/                  # Cloud Run job + dashboard setup scripts and Dockerfiles
├── docs/
│   ├── architecture.md      # module-level call flow, pure vs. I/O boundaries
│   └── images/              # figures embedded in this README (exported from notebook 06)
├── artifacts/               # local outputs, gitignored (parquets, rain ranking, data checks, CSVs)
├── tests/                   # unit tests for pure logic (no BigQuery access)
└── src/
    ├── settings.py          # loads a module's YAML from config/ (+ GCP_PROJECT/BQ_DATASET/BQ_LOCATION overrides)
    ├── query_loader.py      # reads queries/*.sql, validates + fills table/column identifiers
    ├── bq.py                # shared BigQuery helpers: client factory, run_query, naive datetime index
    ├── logging_setup.py     # logging config for the CLIs (JSON with severity on Cloud Run)
    ├── raw_preprocessing/   # API crawl -> station_features_{hourly,daily} (water level + calendar features)
    ├── rainfall/            # Open-Meteo -> rainfall_hourly (rain per grid cell) + per-station cell ranking
    ├── preprocessing/       # station_features -> train/val/test, scalers, metadata; data-quality checks
    ├── prediction/          # forecast pipeline: best model + latest data -> forecast (cm)
    ├── dashboard/           # Dash app: latest forecast_output + recent water levels (make dashboard)
    ├── load_best_model.py   # CLI: inspect/load the current best model's weights
    └── predict.py           # CLI: run the full forecast pipeline
```

## Setup

Requires [uv](https://docs.astral.sh/uv/) and Python 3.10–3.12 (uv will fetch
a matching interpreter automatically if you don't have one).

```
uv sync
```

This creates `.venv/` with every dependency pinned exactly as resolved in
`uv.lock` — no manual environment setup needed on a new machine.

### Google Cloud credentials

The pipeline talks to BigQuery directly (`google.cloud.bigquery`), so it
needs credentials in the environment it runs in — Application Default
Credentials:

```
gcloud auth application-default login
```

or, in a deployed/production environment, a service account key via
`GOOGLE_APPLICATION_CREDENTIALS`. (`authenticate()` in `preprocessing` is a
no-op outside Google Colab — it only handles the Colab-specific auth flow.)

## Configuration

`config/raw_preprocessing.yaml`, `config/rainfall.yaml`,
`config/preprocessing.yaml` and
`config/prediction.yaml` each declare their own `project`, `dataset`,
`location`, and the BigQuery table names they read or write. They're separate files because preprocessing and prediction are
independently runnable — pointing either one at a different project/dataset
(e.g. a staging environment) doesn't require touching the other.

### Environment variables

| Variable | Effect |
| --- | --- |
| `GCP_PROJECT`, `BQ_DATASET`, `BQ_LOCATION` | Override `project` / `dataset` / `location` in every `config/*.yaml`, e.g. to point a run at a staging dataset without editing files. |
| `SIBANJIR_TOKEN` | API token for `raw_preprocessing` (see `.env.example`). |
| `LOG_LEVEL` | `DEBUG` / `INFO` (default) / `WARNING` / `ERROR`. |
| `LOG_FORMAT` | `json` or `text`. Defaults to `json` on Cloud Run (so Cloud Logging picks up `severity`), `text` elsewhere. |

### SQL queries

All BigQuery SQL lives in [`queries/`](queries/) as `.sql` files, not as
strings in Python. Values (`@station`, `@horizon`, `@since`) are query
parameters; optional filters are written as `@x IS NULL OR col = @x` so each
file is one fixed statement. Only table and column names, which BigQuery can't
parameterize, are substituted into `{table}` / `{columns}` — by
`src/query_loader.py`, which rejects anything that isn't a plain
`project.dataset.table` / column name. To change a query, edit the `.sql`
file; to add one, drop a file in and call `bq.run_query(client, "folder/name", table=...)`.

## Usage

Run the full forecast pipeline (latest data → forecast, in cm):

```
uv run python main.py
uv run python main.py --station "Bendung Katulampa" --horizon 1 3
uv run python main.py --write-bq        # also persist to tables.forecast_output
uv run python main.py --csv forecast.csv
```

Dashboard: `make predict-bq` appends the forecast to `forecast_output_<g>`
(the hourly Cloud Run job does the same when `RUN_PREDICT=true`), and
`make dashboard` serves a Dash app on http://127.0.0.1:8050 that reads the
latest forecast per station/horizon from that table plus the recent
`station_features_<g>` water levels, `rainfall_<g>` per grid cell, and the model
in use (`model_selection_<g>`, and the rain cells per station from
`preprocessing_metadata_<g>`). Rain and model info are optional: if they fail to
load, the page shows a dash there and keeps going. It never runs the model
itself, and re-reads BigQuery every `refresh_seconds` (`config/dashboard.yaml`)
or when "Muat ulang" is pressed. Dash lives in the separate `dashboard`
dependency group, so the job image doesn't carry it.

The page opens with a summary strip (worst Siaga status within the forecast
horizon, current status, 24 h catchment rain, age of the data, model), then a
drawn map of the five Jakarta cities, with Depok, Tangerang and Tangerang
Selatan paler around them (OpenStreetMap boundaries bundled as
`src/dashboard/kota.geojson`, so no map tiles are needed) and one dot per
station; Katulampa, south of the drawn area, sits on its bottom edge with an
arrow and its distance. Inside the cities the map draws the kecamatan boundaries
and each station's river, and a dotted line follows the river from each
upstream station to the city; the selected station's river is drawn bold and
the kecamatan downstream of it are shaded (hover a shaded kecamatan for its
kelurahan). The API gives no station coordinates, so the dots are approximate:
Katulampa is the OSM weir, Depok the Panus bridge (the Ciliwung monitoring post,
[Republika, 9 Jan 2020](https://news.republika.co.id/berita/q3uelu384/debit-air-sungai-ciliwung-naik-hingga-190-cm)),
and the other upstream stations sit on their river inside the area the BPBD
guide names for them (p. 10), so they are right to the kelurahan, not the
building. Beside the map,
the selected station's panel shows its level now and 24 h rain in its model
cells, draws its level as a smoothed area with the forecast dotted on from the
latest reading and the nearby Siaga limits marked on the right edge, and lists
its limits, forecast changes and downstream kecamatan/kelurahan underneath.
Clicking a dot on the map switches
the panel. Below, a full-width status board lists the stations grouped by aliran
(Tengah, Barat, Timur; upstream to downstream) with the level now and at
+1/+3/+12 jam, each cell tinted by its Siaga status (3 yellow, 2 orange, 1 red);
clicking a row also picks the station. The Sekarang / +1 / +3 / +12 jam filter
picks which status the map dots and the board's highlighted column show.
"Unduh laporan PDF" in the top bar (or "Laporan lengkap (PDF)" on the Laporan
singkat card above the map) downloads an A4 PDF report of the same snapshot,
built with ReportLab in the dashboard's typeface (Geist, bundled in
`src/dashboard/fonts/` under the SIL OFL): the headline
finding, a "Perlu perhatian" list of the stations that need attention, each with
the signals that put it there (Siaga status forecast to rise, forecast peak or
recent trend up by at least `rise_threshold_cm`, close to the next Siaga limit,
heavy rain in its model cells, an upstream station in the same aliran rising),
a suggested action for its worst status and its downstream kelurahan, then a table of all stations and the
data caveats (stale data, missing forecasts or limits). The thresholds and the
action texts are under `laporan:` in `config/dashboard.yaml`; the actions are
summarised from BPBD DKI Jakarta's *Pedoman Pengendalian Banjir bagi OPD, Lembaga
Usaha & Relawan* (2020). That guide triggers the same preparations for Siaga 2 and
Siaga 1 at a water gate, so splitting them into preparation (Siaga 2) and evacuation
(Siaga 1) is this project's reading of it.
Station positions are **approximate** coordinates in `config/dashboard.yaml`
(`stations:`); edit them there. The Geist font loads from the internet in the
viewer's browser.

Siaga limits (`siaga:` per station in the same file) come from the "Status Siaga
Pintu Air" table in the same BPBD guide (p. 9). The table writes ranges (Katulampa:
Siaga III 80-149), but the sisteminformasibanjir API gives the lower status at
exactly the limit (80 cm at Katulampa is always Normal), so a level must be
strictly above the limit. Checked against the `status_siaga` field the API returns
with every reading, 2021-01-16 to 2026-11-02 (385,646 readings), this reproduces
the API's status for every reading at all eight stations.

Downstream areas ("wilayah hilir") are an **estimate**, not an official BPBD list
(none is published as data). `make wilayah` (`src/dashboard/build_wilayah.py`)
rebuilds them from OpenStreetMap through the Overpass API and writes
`src/dashboard/kota.geojson` (the five cities, dissolved from the kecamatan below,
plus Depok, Tangerang and Tangerang Selatan cut to the map frame),
`kecamatan.geojson` (42 mainland kecamatan), `sungai.geojson` (each station's
river inside DKI, plus the upstream reach from each station's dot, found by
walking the OSM waterway network downstream) and `hilir.json` (kelurahan per
station, upstream first). These four files are derived from OpenStreetMap,
© OpenStreetMap contributors, and are therefore under the ODbL 1.0. A river is
the OSM ways named after it, joined through unnamed segments in flow direction,
plus the upstream reach, clipped to DKI from the station's latitude northwards
(the rivers flow north, so Krukut Hulu in Ciganjur leaves out Cipedak upstream of
it) and buffered by 300 m. Kelurahan touching that buffer count as downstream. Ciliwung stops at PA Manggarai and
Krukut at PA Karet, the gates the BPBD guide gives as their destination (p. 10);
past those gates the gate's own status applies. Pesanggrahan and Angke run to the
sea through Cengkareng Drain. Waduk Pluit uses the reservoir plus 300 m. The build
checks the result against the kelurahan BPBD named in its early warnings, as quoted
in the press:

| River | BPBD warning used | Kelurahan covered |
|---|---|---|
| Ciliwung (Katulampa, Depok) | [detik, 11 Oct 2022](https://news.detik.com/berita/d-6342287/katulampa-siaga-3-warga-di-11-daerah-dki-ini-harap-waspada-banjir); [Kontan, 24 Feb 2014](https://nasional.kontan.co.id/news/katulampa-siaga-iii-8-kelurahan-diimbau-waspada) | 12 of 12 |
| Pesanggrahan | [Medcom, 31 Dec 2023](https://www.medcom.id/nasional/metro/xkEoYxDN-tinggi-muka-air-di-pos-pantau-pesanggrahan-siaga-3) | 19 of 19 |
| Angke | [iNews, 6 Feb 2021](https://www.inews.id/news/megapolitan/peringatan-dini-banjir-di-jakarta-warga-bantaran-sungai-diminta-waspada/all); [Republika, 5 Feb 2021](https://daerah.republika.co.id/berita/qo1gfh330/bpbd-dki-ingatkan-warga-sepanjang-bantaran-sungai) | 7 of 8 (misses Cengkareng Barat) |
| Sunter | [Medcom, 3 Dec 2022](https://www.medcom.id/nasional/metro/4KZP3Yqb-bpbd-dki-minta-21-wilayah-antisipasi-kenaikan-muka-air-sunter-hulu) | 18 of 21 (misses Bambu Apus, Duren Sawit, Pondok Kelapa) |

No checkable list was found for Krukut and Cipinang. Those two are unvalidated, and so
is precision: BPBD's lists name the areas it expects to flood, not every kelurahan
on the bank, so extra kelurahan in `hilir.json` are not necessarily wrong. OSM
river data has gaps (unnamed or disconnected segments), so check the rivers on the
map after a rebuild. Kecamatan outside DKI (Depok, Bogor, Tangerang) are not covered.
The station dots come from `config/dashboard.yaml`, so rebuild after moving one.

The PDF report also says *when* each downstream kecamatan should get ready. The
build stores, per station, the distance along the river to every downstream
kecamatan (`kecamatan_km` in `hilir.json`): the shortest path over the OSM
waterways in the station's river corridor (the river before it is clipped to
DKI, so meanders that leave DKI don't break it) to the first node within 300 m of
the kecamatan. Disconnected OSM segments are bridged with a straight line at the
nearest gap (Krukut 34 m; Angke's lower reach ~2 km, logged as a warning), which
shortens the distance. Katulampa lies outside the map, so its distances are
Katulampa → Depok along the Ciliwung (42.4 km, `ruas_km`) plus Depok's.

Distance becomes time through one wave speed. Katulampa → Depok is the only pair
of stations on the same river, so `make travel-time` measures its lag from the
hourly levels. Each event is Katulampa above Siaga 3, and spells less than 24 h
apart are merged. The script pairs the upstream peak with the downstream peak in
the next 10 h, and also times when each station passes half of its rise. Across
82 events from Jan 2021 to Oct 2026, the median lag is 4 h for both measures
(IQR 3–4), and the cross-correlation of hourly rises also peaks at 4 h. 42.4 km
in 4 h gives ~10.6 km/h, set under `laporan.tempuh` in `config/dashboard.yaml`
together with the SOP lead times (prepare ~2 h before the flood at Siaga 2,
evacuate ~1 h before at Siaga 1). The report adds that time to the hour the
station reaches its worst status, rounds it down, and lists each kecamatan with
its kelurahan, distance, travel time, arrival and deadline. The speed comes
from the steep upper reach, so arrivals in the flatter city reaches are
probably early. The numbers have not been checked against the downstream gates
(PA Manggarai, Karet, Pulo Gadung), which are not in the data yet.

```
make travel-time                         # Katulampa -> Depok, artifacts/travel_time_events.csv
make travel-time ARGS="--threshold 150"  # only events above Siaga 2
```

Data-quality checks for the data chapter (investigation only, nothing is
changed): median level per year per station (to spot level shifts), hourly
rises of 150 cm or more with ±6 h of context (real fronts vs sensor spikes),
and the longest runs of one constant value (stuck sensors). Measured hours only.

```
make data-checks                                  # CSVs in artifacts/data_checks/
make data-checks ARGS="--rise-cm 100 --context 12"
```

Inspect which model is currently "best" and load its weights without running
a forecast (useful for debugging):

```
uv run python src/load_best_model.py
uv run python src/load_best_model.py --station "Bendung Katulampa" --horizon 3
```

Build `station_features_hourly` or `station_features_daily` from the
sisteminformasibanjir API (crawls one request per day, so a full history
takes a while). `granularity` in `config/raw_preprocessing.yaml` picks the
default (`hourly` = the hourly grid, `daily` = daily max per station);
`--granularity` overrides it per run. The API token is read
from the `SIBANJIR_TOKEN` env var — put it in `.env` (copy `.env.example`)
and the Makefile passes it through:

```
make raw-preprocess                               # -> artifacts/station_features_hourly.parquet
make raw-preprocess ARGS="--granularity daily"    # -> artifacts/station_features_daily.parquet
make raw-preprocess ARGS="--end 2026-08-25"
make raw-preprocess-bq                            # also writes tables.station_features_<granularity> (WRITE_TRUNCATE)
```

Hourly rainfall comes from Open-Meteo's Historical Forecast API (ECMWF IFS,
~9 km grid, no API key). Instead of exact station coordinates, every model
grid cell inside the upstream bounding box in `config/rainfall.yaml` is
fetched (one `rain_<lat>_<lon>` column per cell); hours that haven't happened
yet are dropped, since the API also returns forecasts. These values are
short-range **model output (NWP), not gauge or radar observations**, and IFS
at ~9 km is weak for hourly convective rain over Jabodetabek, so treat the rain
features as a noisy proxy.

The free API quota is weighted (locations × 2-week blocks; 600/min,
5,000/h, 10,000/day), so requests are throttled automatically, and the full
history of all ~81 cells (~12k) wouldn't fit in a day. Hence three steps:
survey every cell over two wet seasons inside the train period (Nov 2022 –
Apr 2024), rank cells per station by lagged correlation between rain and
water-level rise (train period only, candidates limited to the station's
catchment box in `config/rainfall.yaml`, writes
`artifacts/rainfall_cell_ranking.csv`), then fetch the
full history only for the top `TOP` cells per station (~15 min in total). If
the quota still runs out, or on Ctrl+C, completed chunks are saved —
continue with `rainfall-incremental`.

```
make rainfall-survey         # 1. all cells, survey season -> artifacts/rainfall_survey.parquet
make rainfall-rank           # 2. needs artifacts/station_features_hourly.parquet too
make rainfall-bq TOP=3       # 3. full history, top 3 cells per station -> tables.rainfall_hourly
make rainfall-incremental    # routine: re-fetch last days, merge, rewrite table
```

Then preprocess that table for modelling. `granularity` in
`config/preprocessing.yaml` picks which table set is read and written
(`station_features_<g>` -> `preprocessed_data_<g>`,
`preprocessing_metadata_<g>`, `preprocessing_scalers_<g>`). Hours without rain
data are filled with 0; their count per station and split is logged and stored
as `rain_missing_hours_by_station` in the metadata:

```
make preprocess                                   # uses granularity from config
make preprocess ARGS="--granularity daily"
```

With `rainfall.enabled` (hourly only), `make preprocess` also needs
`tables.rainfall_hourly` and `artifacts/rainfall_cell_ranking.csv`, so run the
rainfall steps above first. This is the only preprocessing path — notebook
`00_Preprocessing` now just inspects the result.

None of these touch the unsuffixed tables (`station_features`,
`preprocessing_metadata`, `preprocessing_scalers`) that hold the older hourly
models. `config/prediction.yaml` sets the `granularity` that `prediction`
serves (currently `hourly`) and the matching table set; `lookback`/`horizons`
for each granularity live under `model:` in the same file. Run `make help` for
every target.

### Scheduled updates (Cloud Run Job)

The Cloud Run Job `flood-hourly` in `asia-southeast2` (Jakarta) runs
[`deploy/hourly_job.sh`](deploy/hourly_job.sh) every hour at minute 15 WIB,
triggered by Cloud Scheduler: raw preprocessing incremental, rainfall
incremental, and — when the job's env var `RUN_PREDICT` is `true` —
`predict --write-bq`. It has to run from an Indonesian region: the
sisteminformasibanjir API drops requests from IPs outside Indonesia (GitHub
Actions runners and `us-central1` time out).

One-time setup (and redeploy after code changes), from the repo root after
`gcloud auth login`, with `SIBANJIR_TOKEN` in `.env` and the initial backfills
already in BigQuery:

```
bash deploy/setup_cloud_run.sh
gcloud run jobs execute flood-hourly --region asia-southeast2 --project thesis-506605 --wait
```

### Hosted dashboard (Cloud Run service)

[`deploy/setup_dashboard.sh`](deploy/setup_dashboard.sh) deploys the dashboard as
the Cloud Run service `flood-dashboard`, in the same project and region as the job. It
builds a separate, slimmer image ([`deploy/dashboard.Dockerfile`](deploy/dashboard.Dockerfile):
no torch or prophet) and runs gunicorn on `dashboard.wsgi:server`. It runs as its own
service account, which can only read BigQuery. Run it once to set up, and again after
any dashboard change to redeploy:

```
bash deploy/setup_dashboard.sh
gcloud run services proxy flood-dashboard --region asia-southeast2 --project thesis-506605 --port 8050
```

The service is private by default, so the second command opens it on
http://localhost:8050 using your gcloud login. To let someone else use the proxy,
grant their Google account `roles/run.invoker` on the service. `PUBLIC=true bash
deploy/setup_dashboard.sh` makes the URL public instead; the page then shows forecast
Siaga statuses and evacuation advice to anyone who has the link. `MIN_INSTANCES=1`
keeps one instance warm so the first visit after a quiet period doesn't wait for the
container to start and BigQuery to load, at the cost of an instance that is always up.

Run the test suite (unit tests only, no BigQuery access needed; the same
command runs in CI on every push and pull request):

```
uv run pytest
```

Diagnostics go through `logging` (configured by each CLI, see `LOG_LEVEL` /
`LOG_FORMAT` above). Only command results — the forecast table from
`predict.py`, the ranking from `rainfall.analysis` — are printed to stdout.
When calling `run()` from a notebook, call
`logging_setup.configure_logging()` first to see progress output.

## Training results

Test-set comparison across 8 stations × 3 horizons (1, 3, 12 h ahead), from
[`notebooks_training/06_Training_Report.ipynb`](notebooks_training/06_Training_Report.ipynb),
which has every plot and the full per-station table. The report recomputes
the metrics from `{model}_predictions_hourly`, inverse-scaled to cm with each
station's scaler, on the targets every model predicts (measured targets only,
170,559 across all stations and horizons). Models from the 2026-12-11 retrain
(event-weighted pinball loss, median as the point forecast).

NSE: higher is better, 1 is perfect, 0 is no better than predicting the mean,
below 0 is worse than that. RMSE / MAE: in cm, lower is better. sMAPE is not
reported: its denominator depends on where the scale puts zero, and Waduk
Pluit's water level crosses zero (−200 to +30 cm).

Prophet is left out: its predictions come from the preprocessing run before
2026-11-24 (different test period and scaler), so the report skips it until
`01_Prophet` is re-run.

| Model | Mean NSE | Median NSE | RMSE (cm) | MAE (cm) | Best in (of 24) |
| --- | ---: | ---: | ---: | ---: | ---: |
| LSTM | 0.736 | 0.824 | 10.87 | 5.07 | 7 |
| **GRU** | **0.738** | **0.830** | **10.84** | **4.97** | **13** |
| TFT | 0.723 | 0.812 | 11.23 | 5.20 | 4 |

The means above mix the three horizons; quote the per-horizon numbers:

| Model | NSE 1 h | 3 h | 12 h | MAE 1 h | 3 h | 12 h | RMSE 1 h | 3 h | 12 h |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| LSTM | 0.929 | 0.809 | 0.469 | 2.7 | 4.3 | 8.2 | 5.7 | 9.6 | 17.3 |
| GRU | 0.931 | 0.810 | 0.472 | 2.7 | 4.2 | 8.0 | 5.7 | 9.5 | 17.3 |
| TFT | 0.921 | 0.798 | 0.451 | 2.7 | 4.3 | 8.6 | 6.2 | 10.0 | 17.5 |

Against persistence (ŷ(t+h) = y(t)), mean over stations; skill score
SS = 1 − MSE_model / MSE_persistence:

| Horizon | NSE persistence | SS LSTM | SS GRU | SS TFT |
| --- | ---: | ---: | ---: | ---: |
| 1 h | 0.929 | −0.02 | 0.02 | −0.22 |
| 3 h | 0.764 | 0.21 | 0.21 | 0.13 |
| 12 h | 0.215 | 0.30 | 0.29 | 0.27 |

What the numbers say:

- **LSTM, GRU and TFT are practically tied.** GRU is ahead by 0.002 mean NSE
  and wins the most station × horizon combinations (13 of 24); TFT trails,
  mostly at 1 h.
- **At 1 h the models match persistence.** NSE 0.93 is what copying the last
  reading already gets, so the 1 h NSE is not evidence of skill on its own.
- **The gain is at 3 and 12 h**: LSTM and GRU have 21–30% lower MSE than
  persistence (TFT 13–27%). At 12 h the absolute error is still large
  (RMSE 17 cm), and Siaga 3 exceedances are under-forecast (POD 0.34–0.40,
  bias 0.46–0.66, all stations).
- **Pos Cipinang Hulu and Pos Krukut Hulu drop to NSE 0.06–0.18 at 12 h.**
  Their water level sits near base level and spikes for a few hours
  (lag-12 h autocorrelation 0.31 and 0.43; up to 130 cm rise in 1 h), so
  persistence is below 0 there and no model forecasts a Siaga 3 exceedance
  12 h ahead. The error in cm stays moderate (MAE about 4.5 and 8–9 cm);
  the low NSE comes from the small variance. Treat 3 h as the useful
  horizon for these two stations.

![Mean metrics per model](docs/images/training_report/01_mean_metrics.png)

![Metrics versus forecast horizon](docs/images/training_report/02_metrics_vs_horizon.png)

![NSE per station and model, by horizon](docs/images/training_report/04_nse_heatmap.png)

![Spread of NSE per model and number of wins](docs/images/training_report/05_consistency.png)

Notebook 06 also reports the cross-correlation lag, the calendar ablation
(`<model>_nocal`) and the Siaga POD/FAR/CSI evaluation
(`siaga_eval_hourly`).

To refresh after retraining, re-run notebook 06 and re-export its figures to
`docs/images/training_report/`; the tables above are copied from its output.

## How it fits together

0. `raw_preprocessing` crawls hourly water-level reports from the
   sisteminformasibanjir API, resamples them to a continuous hourly grid per
   station, flags which values were measured (`<station>__obs`, taken before
   any filling), fills short gaps (≤ 6 h per fill step), optionally aggregates
   to the daily maximum per station (`granularity`), adds calendar features
   (hour, month, day of week, weekend, holiday), and writes
   `station_features_hourly` / `station_features_daily`. A schema change
   (e.g. the new `__obs` columns) needs one full crawl
   (`make raw-preprocess-bq`) before incremental runs work again. Outlier flags are computed for reporting;
   spike removal is off by default to match the data models were trained on.
1. `rainfall` fetches hourly rain per model grid cell from Open-Meteo into
   `rainfall_hourly` and ranks cells per station (see above).
2. `preprocessing` reads `station_features_<granularity>`, fills NaNs with
   per-station hourly medians from the train split (an overall median for
   daily data), scales each station with its own `MinMaxScaler`, encodes
   the calendar columns from `calendar` in `config/preprocessing.yaml` as sin/cos
   or 0/1, and — hourly only — adds ΔTMA features (1 h and 3 h change of the
   scaled level of the target station, plus Katulampa for Depok) and per-station
   catchment rain features: the mean of the station's top cells, summed over
   the last 1/3/6 h (log1p + `MinMaxScaler`). The observation flags are
   carried into `preprocessed_data` so metrics skip filled targets. It writes
   `preprocessed_data_<granularity>`, `preprocessing_metadata_<granularity>`
   (feature columns per station, rain cells, ΔTMA sources, observation-flag
   columns, fill medians) and `preprocessing_scalers_<granularity>` to BigQuery.
3. Training (notebooks 01–04, Colab) fits Prophet/LSTM/GRU/TFT per station on
   that data — every station + calendar, plus the target station's ΔTMA and
   rain features. Validation/test metrics use measured targets only.
   Prophet trains one model per station × horizon (24 in all): regressors
   (the other stations + the target's rain) at hour t, the target at t+h,
   `ds` = t+h, yearly + daily seasonality; weights are stored with the
   horizon filled. LSTM, GRU and TFT each train one multi-horizon (MIMO) model per station
   that predicts every horizon at once, stored with `horizon = NULL`. They
   are trained with pinball (quantile) loss on the quantiles in
   `config/prediction.yaml` (0.1/0.5/0.9): the median is the point forecast
   (`y_pred`, NSE/RMSE) and [q0.1, q0.9] is an 80% prediction interval
   (`y_lower`/`y_upper`, scored with PICP/MPIW/pinball). The loss is
   weighted: targets above the station's Siaga 3 threshold count
   `EVENT_WEIGHT` times (default 5), and gap-filled targets are left out. The
   direct strategy (one model per station × horizon) is only trained in each
   notebook's experiment section as a comparison. Weights go to
   `{model}_weights_<g>` plus
   validation/test metrics; `USE_RAINFALL = False` trains the no-rain
   ablation as `{model}_norain`, `USE_CALENDAR_EXTRA = False` (02–04) the
   ablation without day of week/weekend/holiday as `{model}_nocal`. `USE_OTHER_STATIONS = False` (02–04) trains
   on the target station alone (its level, its ΔTMA, calendar, its rain) as
   `{model}_single`, and `USE_DELTA = False` without the ΔTMA columns as
   `{model}_nodelta`. `USE_EVENT_WEIGHT = False` trains with the plain
   pinball loss (event weight 1) as `{model}_w1`; one architecture is enough.
   The XAI section of each notebook writes per-feature and per-group importance
   (PFI, IG, VSN and attention for TFT, Prophet's additive decomposition) to
   `{model}_xai_hourly`; groups follow research question 4 (target level,
   other levels, rain, calendar).
   Notebook 07 (`07_Tuning`, run before retraining 02–04) is a random search
   with the same budget per architecture (12 sampled configs + the untuned
   one, seed 42, all stations by default) on the weighted validation pinball
   loss; it resumes after a Colab disconnect from `tuning_runs_hourly` and
   writes the winner per architecture to `tuning_best_hourly`. Notebooks
   02–04 read it (`USE_TUNED_HPARAMS = True`, falling back to the old values)
   and store the config in the weights table's `hparams` column, which
   serving uses to build the model. Deploy the job image with this serving
   code before uploading weights trained with a non-default config: an older
   image builds the default sizes and the hourly forecast fails.
   Notebook 05 writes the winner to
   `model_selection_<g>`; notebook 06 reports the comparison (see
   [Training results](#training-results)).
4. `prediction` reads `model_selection` to pick the winning model, loads its
   weights, pulls the latest data from the tables in `config/prediction.yaml`
   (currently the `_hourly` ones, including `rainfall_hourly`), rebuilds the
   features with the same `preprocessing` functions and the stored
   medians/scalers, runs inference, and inverse-transforms the result back
   to cm (`predicted_value_cm` = median, plus `predicted_lower_cm` /
   `predicted_upper_cm`; older MSE weights still load and leave the bounds
   empty).

See [docs/architecture.md](docs/architecture.md) for the module-level call
flow behind each step.
