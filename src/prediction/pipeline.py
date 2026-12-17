"""End-to-end forecast pipeline: raw BigQuery data -> forecast in cm.

Alur:
1. Tentukan model terbaik (`model_selection`) dan load bobotnya
   (`load_best_model`, dari script di root proyek).
2. Ambil `LOOKBACK` langkah (jam/hari) data terakhir dari `station_features`
   dan bangun fiturnya persis seperti `preprocessing`: isi NaN (median periode
   training), scale, kalender sin/cos, dan fitur hujan per stasiun dari
   `rainfall_hourly`.
3. Jalankan model per stasiun x horizon, dengan kolom fitur stasiun target
   -> prediksi dalam ruang scaled. Model kuantil: median = prediksi titik,
   kuantil terendah/tertinggi = batas interval (kosong untuk Prophet dan
   bobot MSE lama).
4. Inverse-transform ke satuan asli (cm).
5. (opsional) simpan hasil ke BigQuery `forecast_output`.
"""

import pandas as pd

from .architectures import DEVICE
from .best_model import load_best_model
from .client import authenticate, get_client
from .config import HORIZONS, LOOKBACK
from .data import load_recent_scaled
from .features import parse_model_name, variant_feature_cols
from .inference import TORCH_MODEL_NAMES, forecast_prophet, forecast_torch
from .scalers import inverse_transform
from .storage import save_forecast


def forecast_latest(station=None, horizons=None, client=None, write_bq=False):
    """Jalankan pipeline prediksi end-to-end dan kembalikan (forecast_df, model_name)."""
    if client is None:
        authenticate()
        client = get_client()

    horizons = horizons or HORIZONS

    models, model_name = load_best_model(client=client, station=station)
    variant = parse_model_name(model_name)
    architecture = variant.architecture
    df_scaled, metadata, scalers = load_recent_scaled(client, lookback=LOOKBACK, use_rain=variant.use_rain)

    generated_at = pd.Timestamp.now(tz="UTC").tz_localize(None)
    rows = []

    if architecture == "prophet":
        for target, by_horizon in models.items():
            for h, model in by_horizon.items():
                if h not in horizons:
                    continue
                # Regressor yang dipakai saat training (stasiun lain + hujan DAS target).
                regressors = list(model.extra_regressors)
                as_of, forecast_time, pred_scaled = forecast_prophet(model, df_scaled, regressors, h)
                rows.append({
                    "model": model_name, "station": target, "horizon": h,
                    "as_of": as_of, "forecast_time": forecast_time,
                    "predicted_value_cm": inverse_transform(scalers[target], pred_scaled),
                    "predicted_lower_cm": None, "predicted_upper_cm": None,
                    "generated_at": generated_at,
                })
    elif architecture in TORCH_MODEL_NAMES:
        for target, by_horizon in models.items():
            cols = variant_feature_cols(metadata, target, variant)
            for h, model in by_horizon.items():
                if h not in horizons:
                    continue
                as_of, forecast_time, median, lower, upper = forecast_torch(
                    model, df_scaled[cols], LOOKBACK, h, DEVICE)
                to_cm = lambda v: None if v is None else inverse_transform(scalers[target], v)
                rows.append({
                    "model": model_name, "station": target, "horizon": h,
                    "as_of": as_of, "forecast_time": forecast_time,
                    "predicted_value_cm": to_cm(median),
                    "predicted_lower_cm": to_cm(lower), "predicted_upper_cm": to_cm(upper),
                    "generated_at": generated_at,
                })
    else:
        raise ValueError(f"Model '{model_name}' tidak didukung oleh forecast_latest.")

    forecast_df = pd.DataFrame(rows)

    if write_bq:
        save_forecast(client, forecast_df)

    return forecast_df, model_name
