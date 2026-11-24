"""Which feature columns each model expects, read from preprocessing_metadata."""

# Varian ablation disimpan dengan suffix pada nama model, mis. "lstm_norain"
# (USE_RAINFALL=False di notebook 01-04) atau "gru_nocal_norain"
# (USE_CALENDAR_EXTRA=False juga); arsitekturnya tetap "lstm"/"gru".
NORAIN_SUFFIX = "_norain"
NOCAL_SUFFIX = "_nocal"


def split_model_name(model_name):
    """'lstm_nocal_norain' -> ('lstm', use_rain=False, use_calendar_extra=False);
    'lstm' -> ('lstm', True, True)."""
    use_rain = use_calendar_extra = True
    while True:
        if model_name.endswith(NORAIN_SUFFIX):
            model_name, use_rain = model_name[:-len(NORAIN_SUFFIX)], False
        elif model_name.endswith(NOCAL_SUFFIX):
            model_name, use_calendar_extra = model_name[:-len(NOCAL_SUFFIX)], False
        else:
            return model_name, use_rain, use_calendar_extra


def feature_cols_for(metadata, station, use_rain=True, use_calendar_extra=True):
    """Urutan kolom input model untuk stasiun target, sama dengan saat training:
    feature_cols_by_station tanpa fitur hujan (use_rain=False) dan/atau tanpa
    kalender ablation (use_calendar_extra=False).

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
    return cols


def required_history(metadata, lookback):
    """Jumlah baris terakhir yang perlu dibaca: jendela model + riwayat yang
    dibutuhkan baris pertama jendela (akumulasi hujan k jam butuh k-1 baris
    sebelumnya, ΔTMA k jam butuh k baris sebelumnya)."""
    accum = metadata.get("rain_accum_hours") or [1]
    delta = metadata.get("delta_hours") or [0]
    return lookback + max(max(accum) - 1, max(delta))
