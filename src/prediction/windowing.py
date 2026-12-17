"""Turn the most recent scaled data into model-ready inputs."""

import numpy as np
import torch


def torch_window(df_scaled, lookback):
    """(1, lookback, n_features) tensor dari `lookback` baris terakhir."""
    window = df_scaled.tail(lookback).values.astype(np.float32)
    if len(window) < lookback:
        raise RuntimeError(f"Butuh {lookback} baris data, hanya ada {len(window)}.")
    return torch.tensor(window).unsqueeze(0)


def prophet_frame(df_scaled, regressors, forecast_time):
    """Satu baris input Prophet model horizon h: regressor dari jam terkini (t) dan
    ds = forecast_time (t + h), sama dengan make_prophet_df di notebook 01_Prophet."""
    latest = df_scaled.iloc[[-1]][list(regressors)].reset_index(drop=True)
    latest.insert(0, "ds", forecast_time)
    return latest
