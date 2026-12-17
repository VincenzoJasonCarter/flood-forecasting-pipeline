"""Pick the best model (`model_selection`) and load its trained weights from BigQuery.

- Prophet        -> satu model per (stasiun, horizon), strategi direct: regressor di t,
                    target di t+h. Bobot lama (satu model per stasiun, horizon NULL) ditolak.
- LSTM/GRU/TFT   -> satu model PyTorch MIMO per stasiun yang memprediksi semua
                    HORIZONS sekaligus; baris bobotnya punya horizon = NULL.
                    Model pinball mengeluarkan QUANTILES per horizon; bobot MIMO
                    lama (MSE, satu nilai per horizon) dan bobot direct lama
                    (horizon terisi) tetap bisa dimuat.
  Jumlah fitur input per stasiun diambil dari metadata (fitur hujan per DAS).
- Akhiran "_norain" (mis. "lstm_norain") = varian ablation tanpa fitur hujan.
"""

import io
import json
import logging
import pickle

import pandas as pd
import torch

from bq import run_query, scalar_param

from .architectures import DEVICE, TORCH_ARCHITECTURES, HorizonOutput
from .config import HORIZONS, MODEL_SELECTION_TABLE, QUANTILES, weights_table
from .data import load_metadata
from .features import parse_model_name, variant_feature_cols

logger = logging.getLogger(__name__)


def get_best_model_name(client):
    row = run_query(client, "prediction/model_selection_latest", table=MODEL_SELECTION_TABLE)
    if row.empty:
        raise RuntimeError(
            f"{MODEL_SELECTION_TABLE} kosong — belum ada hasil model selection tersimpan."
        )
    best = row.iloc[0]
    # tabel baru menyimpan median_value, tabel lama mean_value; nilainya hanya untuk log
    stat = next((c for c in ("median_value", "mean_value") if c in best.index), None)
    logger.info("Best model: '%s' (%s %s=%s)", best["best_model"], best["selection_metric"],
                stat or "value", best[stat] if stat else "?")
    return best["best_model"]


def load_prophet_models(client, model_name="prophet", station=None, horizon=None):
    """{station: {horizon: Prophet}}: satu model per (stasiun, horizon)."""
    table_id = weights_table(model_name)
    rows = run_query(client, "prediction/prophet_weights", table=table_id,
                     params=[scalar_param("station", "STRING", station),
                             scalar_param("horizon", "INT64", horizon)])
    if rows.empty:
        raise RuntimeError(f"Tidak ada bobot di {table_id} (station={station!r}, horizon={horizon!r}).")
    if rows["horizon"].isna().any():
        raise RuntimeError(
            f"{table_id} berisi bobot Prophet lama (satu model per stasiun, horizon NULL). Model Prophet "
            "sekarang dilatih per horizon; jalankan ulang notebooks_training/01_Prophet."
        )

    models = {}
    for _, row in rows.iterrows():
        models.setdefault(row["station"], {})[int(row["horizon"])] = pickle.loads(row["weights"])
    return models


def _mimo_quantiles(state, model_name, station):
    """Jumlah kuantil per horizon pada bobot MIMO, dari ukuran layer output:
    len(HORIZONS) * len(QUANTILES) = model pinball, len(HORIZONS) = model MSE lama."""
    n_out = next(state[k].shape[0] for k in ("fc.weight", "head.weight") if k in state)
    if n_out == len(HORIZONS) * len(QUANTILES):
        return len(QUANTILES)
    if n_out == len(HORIZONS):
        return 1
    raise RuntimeError(
        f"Bobot MIMO {model_name} ({station}) punya {n_out} output, tidak cocok dengan "
        f"HORIZONS={HORIZONS} x QUANTILES={QUANTILES} di config/prediction.yaml; horizon dan "
        f"kuantil saat training harus sama (dan urutannya)."
    )


def _row_hparams(row):
    """Hyperparameter dari kolom `hparams` (JSON) baris bobot, atau None (tabel lama / nilai awal)."""
    raw = row.get("hparams")
    return None if raw is None or pd.isna(raw) else json.loads(raw)


def load_torch_models(client, model_name, station=None, horizon=None):
    variant = parse_model_name(model_name)
    metadata = load_metadata(client)
    build_model = TORCH_ARCHITECTURES[variant.architecture]

    table_id = weights_table(model_name)
    rows = run_query(client, "prediction/torch_weights", table=table_id,
                     params=[scalar_param("station", "STRING", station),
                             scalar_param("horizon", "INT64", horizon)])
    if rows.empty:
        raise RuntimeError(f"Tidak ada bobot di {table_id} (station={station!r}, horizon={horizon!r}).")

    models = {}
    for _, row in rows.iterrows():
        station = row["station"]
        n_features = len(variant_feature_cols(metadata, station, variant))
        mimo = pd.isna(row["horizon"])   # NULL = satu model MIMO untuk semua HORIZONS
        state = torch.load(io.BytesIO(row["weights"]), map_location=DEVICE)
        n_quantiles = _mimo_quantiles(state, model_name, station) if mimo else 1
        model = build_model(n_features, n_outputs=len(HORIZONS) * n_quantiles if mimo else 1,
                            hparams=_row_hparams(row)).to(DEVICE)
        model.load_state_dict(state)
        model.eval()

        by_horizon = models.setdefault(station, {})
        if mimo:
            for j, h in enumerate(HORIZONS):
                if horizon is None or h == horizon:
                    by_horizon[h] = HorizonOutput(model, j, n_quantiles=n_quantiles).eval()
        else:
            by_horizon[int(row["horizon"])] = model

    if not any(models.values()):
        raise RuntimeError(f"Tidak ada model {model_name} untuk horizon={horizon!r} (HORIZONS={HORIZONS}).")
    return models


def load_best_model(client=None, station=None, horizon=None):
    """Muat bobot model terbaik (menurut model_selection) dari BigQuery.

    Return: (models, model_name)
    - arsitektur prophet: models = {station: {horizon: Prophet model}}
    - lainnya: models = {station: {horizon: nn.Module (eval mode)}}
    """
    if client is None:
        from .client import authenticate, get_client
        authenticate()
        client = get_client()

    model_name = get_best_model_name(client)
    architecture = parse_model_name(model_name).architecture

    if architecture == "prophet":
        models = load_prophet_models(client, model_name, station=station, horizon=horizon)
    elif architecture in TORCH_ARCHITECTURES:
        models = load_torch_models(client, model_name, station=station, horizon=horizon)
    else:
        raise ValueError(f"Model '{model_name}' tidak dikenal oleh load_best_model.")

    return models, model_name
