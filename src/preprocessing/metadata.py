"""The preprocessing_metadata payload shared by training notebooks and serving."""

from .config import CALENDAR_ABLATION, CALENDAR_COLS
from .features import CALENDAR_FEATURE_COLS, calendar_ablation_cols
from .imputation import medians_to_json


def build_metadata(station_cols, column_map, hourly_medians, granularity,
                   rain_cells_by_station=None, rain_cols_by_station=None, rain_accum_hours=(),
                   calendar_feature_cols=None, delta_hours=(), delta_sources_by_station=None,
                   delta_cols_by_station=None, observed_cols=None, rain_missing_hours_by_station=None):
    """Payload metadata.

    - base_feature_cols: semua stasiun + kalender (sin/cos), input semua model.
    - feature_cols_by_station: base + ΔTMA (target + hulunya) + hujan DAS stasiun target.
    - feature_cols: = base_feature_cols (kompatibel dengan pembaca lama).
    - calendar_ablation_cols: kolom kalender yang dibuang varian `_nocal`.
    - observed_cols: {stasiun: kolom flag observasi di preprocessed_data}
      (1 = hasil pengukuran, 0 = diisi; metrik hanya dihitung pada 1).
    - fill_medians: median pengisi NaN dari periode train.
    - rain_missing_hours_by_station: {stasiun: {split: {hours, pct}}}, jam tanpa data hujan yang
      diisi 0 di fitur hujan (hanya dicatat; pengisiannya tidak berubah).
    """
    rain_cells_by_station = rain_cells_by_station or {}
    rain_cols_by_station = rain_cols_by_station or {}
    delta_cols_by_station = delta_cols_by_station or {}
    calendar = CALENDAR_FEATURE_COLS if calendar_feature_cols is None else list(calendar_feature_cols)
    base = list(station_cols) + calendar
    return {
        "granularity": granularity,
        "CALENDAR_COLS": CALENDAR_COLS,
        "calendar_feature_cols": calendar,
        "calendar_ablation_cols": calendar_ablation_cols(calendar, CALENDAR_ABLATION),
        "station_cols": list(station_cols),
        "base_feature_cols": base,
        "feature_cols": base,
        "rain_accum_hours": list(rain_accum_hours),
        "rain_cells_by_station": rain_cells_by_station,
        "rain_cols_by_station": rain_cols_by_station,
        "delta_hours": list(delta_hours),
        "delta_sources_by_station": delta_sources_by_station or {},
        "delta_cols_by_station": delta_cols_by_station,
        "feature_cols_by_station": {s: base + delta_cols_by_station.get(s, []) + rain_cols_by_station.get(s, [])
                                    for s in station_cols},
        "observed_cols": observed_cols or {},
        "rain_missing_hours_by_station": rain_missing_hours_by_station or {},
        "column_map": column_map,  # station -> kolom BigQuery
        "fill_medians": medians_to_json(hourly_medians),
    }
