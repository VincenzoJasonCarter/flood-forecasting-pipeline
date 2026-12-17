"""Which feature columns each model expects, read from preprocessing_metadata."""

from dataclasses import dataclass, replace

# Varian ablation disimpan dengan suffix pada nama model, mis. "lstm_norain"
# (USE_RAINFALL=False di notebook 01-04) atau "gru_nocal_norain"
# (USE_CALENDAR_EXTRA=False juga); arsitekturnya tetap "lstm"/"gru". Tiap suffix
# mematikan satu flag ModelVariant; urutan suffix bebas.
NORAIN_SUFFIX = "_norain"
NOCAL_SUFFIX = "_nocal"
SINGLE_SUFFIX = "_single"
NODELTA_SUFFIX = "_nodelta"
W1_SUFFIX = "_w1"
VARIANT_SUFFIXES = {
    NORAIN_SUFFIX: "use_rain",                 # USE_RAINFALL = False
    NOCAL_SUFFIX: "use_calendar_extra",        # USE_CALENDAR_EXTRA = False
    SINGLE_SUFFIX: "use_other_stations",       # USE_OTHER_STATIONS = False (rumusan masalah 2a)
    NODELTA_SUFFIX: "use_delta",               # USE_DELTA = False (tanpa kolom dtma_*)
    W1_SUFFIX: "event_weighted",               # USE_EVENT_WEIGHT = False (pinball tanpa bobot kejadian;
                                               # kolom input sama dengan model utama)
}


@dataclass(frozen=True)
class ModelVariant:
    architecture: str
    use_rain: bool = True
    use_calendar_extra: bool = True
    use_other_stations: bool = True
    use_delta: bool = True
    event_weighted: bool = True


def parse_model_name(model_name):
    """'gru_single_norain' -> ModelVariant('gru', use_rain=False, use_other_stations=False)."""
    flags = {}
    while True:
        suffix = next((s for s in VARIANT_SUFFIXES if model_name.endswith(s)), None)
        if suffix is None:
            return replace(ModelVariant(model_name), **flags)
        model_name, flags[VARIANT_SUFFIXES[suffix]] = model_name[:-len(suffix)], False


def split_model_name(model_name):
    """'lstm_nocal_norain' -> ('lstm', use_rain=False, use_calendar_extra=False);
    'lstm' -> ('lstm', True, True). Suffix varian lain ikut dibuang dari nama arsitektur."""
    v = parse_model_name(model_name)
    return v.architecture, v.use_rain, v.use_calendar_extra


def variant_feature_cols(metadata, station, variant):
    """feature_cols_for dengan flag dari ModelVariant (parse_model_name)."""
    return feature_cols_for(metadata, station, use_rain=variant.use_rain,
                            use_calendar_extra=variant.use_calendar_extra,
                            use_other_stations=variant.use_other_stations, use_delta=variant.use_delta)


def _own_delta_cols(metadata, station):
    """Kolom ΔTMA milik TMA stasiun itu sendiri (bukan ΔTMA hulunya)."""
    bq = (metadata.get("column_map") or {}).get(station, station)
    return {f"dtma_{bq}_{h}h" for h in metadata.get("delta_hours") or []}


def feature_cols_for(metadata, station, use_rain=True, use_calendar_extra=True, use_other_stations=True,
                     use_delta=True):
    """Urutan kolom input model untuk stasiun target, sama dengan saat training:
    feature_cols_by_station tanpa fitur hujan (use_rain=False), tanpa kalender
    ablation (use_calendar_extra=False), dan/atau tanpa TMA pos lain
    (use_other_stations=False, varian _single: TMA tujuh pos lain dan ΔTMA hulu
    dibuang; TMA pos target, ΔTMA-nya, kalender, dan hujan pos target tetap), dan/atau
    tanpa ΔTMA (use_delta=False, varian _nodelta: semua kolom delta_cols_by_station).

    Metadata lama (sebelum ada fitur hujan/kalender sin-cos) hanya punya
    `feature_cols`, yang dipakai semua stasiun."""
    by_station = metadata.get("feature_cols_by_station")
    if not by_station:
        cols = list(metadata.get("base_feature_cols", metadata["feature_cols"]))
    else:
        cols = list(by_station[station])
        if not use_rain:
            rain = set((metadata.get("rain_cols_by_station") or {}).get(station, []))
            cols = [c for c in cols if c not in rain]
    if not use_calendar_extra:
        if "calendar_ablation_cols" not in metadata:
            raise RuntimeError("Model _nocal butuh `calendar_ablation_cols` di metadata; jalankan `make preprocess`.")
        drop = set(metadata["calendar_ablation_cols"])
        cols = [c for c in cols if c not in drop]
    if not use_other_stations:
        if "station_cols" not in metadata:
            raise RuntimeError("Model _single butuh `station_cols` di metadata; jalankan `make preprocess`.")
        others = set(metadata["station_cols"]) - {station}
        upstream_delta = set((metadata.get("delta_cols_by_station") or {}).get(station, [])) \
            - _own_delta_cols(metadata, station)
        cols = [c for c in cols if c not in others and c not in upstream_delta]
    if not use_delta:
        delta = set((metadata.get("delta_cols_by_station") or {}).get(station, []))
        cols = [c for c in cols if c not in delta]
    return cols


def required_history(metadata, lookback):
    """Jumlah baris terakhir yang perlu dibaca: jendela model + riwayat yang
    dibutuhkan baris pertama jendela (akumulasi hujan k jam butuh k-1 baris
    sebelumnya, ΔTMA k jam butuh k baris sebelumnya)."""
    accum = metadata.get("rain_accum_hours") or [1]
    delta = metadata.get("delta_hours") or [0]
    return lookback + max(max(accum) - 1, max(delta))
