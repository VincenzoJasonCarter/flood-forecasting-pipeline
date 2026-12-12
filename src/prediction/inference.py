"""Run inference for the loaded best model against the most recent data."""

import numpy as np
import torch

from .config import Q_MEDIAN, TIME_STEP
from .windowing import prophet_frame, torch_window

TORCH_MODEL_NAMES = {"lstm", "gru", "tft"}


def forecast_torch(model, df_scaled, lookback, horizon, device):
    """-> (as_of, forecast_time, median, lower, upper) dalam skala 0-1.

    Model kuantil: kuantil diurutkan dulu (bisa bersilangan), median = prediksi
    titik, lower/upper = kuantil terendah/tertinggi. Model titik (MSE lama):
    lower = upper = None.
    """
    x = torch_window(df_scaled, lookback).to(device)
    with torch.no_grad():
        values = np.sort(model(x).reshape(-1).cpu().numpy())
    as_of = df_scaled.index[-1]
    forecast_time = as_of + horizon * TIME_STEP
    if len(values) == 1:
        return as_of, forecast_time, float(values[0]), None, None
    return as_of, forecast_time, float(values[Q_MEDIAN]), float(values[0]), float(values[-1])


def forecast_prophet(model, df_scaled, target_station, regressors, horizon):
    """Direct forecasting: regressor terkini (t) -> prediksi target di t+h,
    sesuai strategi direct forecasting yang dipakai saat training Prophet.
    """
    df_p = prophet_frame(df_scaled, target_station, regressors)
    as_of = df_p["ds"].iloc[0]

    df_shifted = df_p.copy()
    df_shifted["ds"] = df_shifted["ds"] + horizon * TIME_STEP
    forecast = model.predict(df_shifted)

    pred_scaled = float(forecast["yhat"].iloc[0])
    forecast_time = as_of + horizon * TIME_STEP
    return as_of, forecast_time, pred_scaled
