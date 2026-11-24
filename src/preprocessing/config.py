"""Constants shared across the preprocessing package.

Project/dataset/table paths datang dari config/preprocessing.yaml. Setiap
granularity (hourly/daily) punya set tabel input/output sendiri.
"""

from settings import CONFIG_DIR, load_config

_config = load_config("preprocessing")

PROJECT_ID = _config["project"]
DATASET = _config["dataset"]
LOCATION = _config["location"]

GRANULARITIES = ("hourly", "daily")
GRANULARITY = _config["granularity"]
if GRANULARITY not in GRANULARITIES:
    raise ValueError(f"granularity di config/preprocessing.yaml harus salah satu dari {GRANULARITIES}, "
                     f"bukan {GRANULARITY!r}")

# Kolom kalender mentah di station_features (harus identik dengan
# raw_preprocessing.config.CALENDAR_COLS). LEGACY_CALENDAR_COLS: kolom yang
# sudah dihapus dari station_features tapi mungkin masih ada di tabel lama.
CALENDAR_COLS = ["hour", "month", "day_of_week", "is_weekend", "is_holiday"]
LEGACY_CALENDAR_COLS = ["is_rainy_season"]

# Flag observasi per stasiun di station_features ("<stasiun>__obs"), harus
# identik dengan raw_preprocessing.config.OBSERVED_SUFFIX.
OBSERVED_SUFFIX = "__obs"

TRAIN_RATIO = 0.70
VAL_RATIO = 0.15

WRITE_DISPOSITION = "WRITE_TRUNCATE"  # atau "WRITE_APPEND"

_tables = _config["tables"]


def table_id(name, granularity=GRANULARITY):
    """Path BigQuery lengkap untuk tabel `name` (station_features,
    preprocessed_data, metadata, scalers) pada granularity tertentu."""
    return f"{PROJECT_ID}.{DATASET}.{_tables[granularity][name]}"


_rain = _config["rainfall"]
RAIN_ENABLED = bool(_rain["enabled"])
RAIN_TABLE = f"{PROJECT_ID}.{DATASET}.{_rain['table']}"
RAIN_RANKING_PATH = CONFIG_DIR.parent / _rain["ranking"]
RAIN_TOP_CELLS = int(_rain["top_cells"])
RAIN_ACCUM_HOURS = [int(h) for h in _rain["accum_hours"]]

_calendar = _config["calendar"]
CALENDAR_CYCLICAL = list(_calendar["cyclical"])
CALENDAR_BINARY = list(_calendar["binary"])
CALENDAR_ABLATION = list(_calendar["ablation"])

_delta = _config["delta"]
DELTA_ENABLED = bool(_delta["enabled"])
DELTA_HOURS = [int(h) for h in _delta["hours"]]
DELTA_UPSTREAM = {station: list(up) for station, up in (_delta.get("upstream") or {}).items()}
