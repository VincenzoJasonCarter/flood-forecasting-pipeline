"""Model features built on top of station_features: cyclical calendar encoding,
per-station catchment rainfall accumulations, and water-level rate of change.

Dipakai oleh pipeline preprocessing (training) dan package prediction
(serving), supaya fitur keduanya dihitung oleh kode yang sama.
"""

import logging

import numpy as np
import pandas as pd
from sklearn.preprocessing import MinMaxScaler

from .config import CALENDAR_ABLATION, CALENDAR_BINARY, CALENDAR_COLS, CALENDAR_CYCLICAL, LEGACY_CALENDAR_COLS

logger = logging.getLogger(__name__)

# Kolom kalender siklik -> periodenya. Encoding sin/cos membuat jam 23 dan
# jam 0 (Desember dan Januari, Minggu dan Senin) berdekatan, dan skalanya
# [-1, 1] seperti fitur lain (nilai mentah month 1..12 / hour 0..23 tidak).
CYCLICAL_PERIODS = {"hour": 24, "month": 12, "day_of_week": 7}

# Kolom kalender yang sudah tidak ada di station_features, tapi masih dipakai
# model lama: diturunkan dari kolom mentah dengan encoding saat model itu
# dilatih. is_rainy_season dulu TERBALIK: 0 = Nov-Apr (hujan), 1 = Mei-Okt.
LEGACY_CALENDAR = {
    "is_rainy_season": lambda df: (~df["month"].isin([11, 12, 1, 2, 3, 4])).astype(int),
}


def calendar_feature_cols(cyclical, binary):
    """Nama kolom fitur kalender: <x>_sin, <x>_cos untuk tiap `cyclical`, lalu `binary`."""
    unknown = [c for c in cyclical if c not in CYCLICAL_PERIODS]
    if unknown:
        raise ValueError(f"Kalender siklik tidak dikenal: {unknown} (pilihan: {list(CYCLICAL_PERIODS)})")
    return [f"{col}_{fn}" for col in cyclical for fn in ("sin", "cos")] + list(binary)


def calendar_ablation_cols(feature_cols, variables):
    """Kolom di `feature_cols` milik `variables` (kedua sisi pasangan sin/cos ikut)."""
    def variable(col):
        base, _, fn = col.rpartition("_")
        return base if fn in ("sin", "cos") and base in CYCLICAL_PERIODS else col
    return [c for c in feature_cols if variable(c) in variables]


# Fitur kalender default (config/preprocessing.yaml `calendar`).
CALENDAR_FEATURE_COLS = calendar_feature_cols(CALENDAR_CYCLICAL, CALENDAR_BINARY)
CALENDAR_ABLATION_COLS = calendar_ablation_cols(CALENDAR_FEATURE_COLS, CALENDAR_ABLATION)


def encode_calendar(df, feature_cols=None):
    """Ganti kolom kalender mentah dengan `feature_cols` (default: config):
    <x>_sin/<x>_cos untuk kalender siklik, kolom biner apa adanya, kolom lama
    (LEGACY_CALENDAR) diturunkan bila tidak ada di `df`. Kolom lain (stasiun,
    flag observasi) tetap, di depan."""
    feature_cols = CALENDAR_FEATURE_COLS if feature_cols is None else list(feature_cols)
    new = {}
    for col in feature_cols:
        base, _, fn = col.rpartition("_")
        if fn in ("sin", "cos") and base in CYCLICAL_PERIODS:
            angle = 2 * np.pi * df[base].astype(float) / CYCLICAL_PERIODS[base]
            new[col] = np.sin(angle) if fn == "sin" else np.cos(angle)
        elif col in df.columns:
            new[col] = df[col]
        elif col in LEGACY_CALENDAR:
            new[col] = LEGACY_CALENDAR[col](df)
        else:
            raise KeyError(f"Kolom kalender {col!r} tidak ada di data dan tidak bisa diturunkan.")
    raw = set(CALENDAR_COLS) | set(LEGACY_CALENDAR_COLS) | set(feature_cols)
    others = [c for c in df.columns if c not in raw]
    return pd.concat([df[others], pd.DataFrame(new, index=df.index)], axis=1)


def delta_feature_col(station_bq, hours):
    return f"dtma_{station_bq}_{hours}h"


def delta_sources(station_cols, upstream):
    """{stasiun: [stasiun sumber ΔTMA]}: stasiun itu sendiri + hulunya di `upstream`."""
    unknown = sorted({u for ups in upstream.values() for u in ups} - set(station_cols))
    if unknown:
        raise KeyError(f"Stasiun hulu {unknown} di config delta.upstream tidak ada di data.")
    return {s: [s] + [u for u in upstream.get(s, []) if u != s] for s in station_cols}


def delta_features(df_scaled, sources_by_station, hours, column_map):
    """ΔTMA: selisih TMA ter-scale antara baris t dan t-k (k di `hours`) untuk
    tiap stasiun sumber. Grid harus per jam dan kontinu. Baris tanpa riwayat
    cukup diisi 0. Kolom satu sumber dipakai bersama (mis. ΔTMA Katulampa untuk
    Katulampa dan Depok).

    Return (features, {stasiun: [kolom fitur]})."""
    columns, cols_by_station = {}, {}
    for station, sources in sources_by_station.items():
        cols_by_station[station] = []
        for src in sources:
            for k in hours:
                name = delta_feature_col(column_map[src], k)
                if name not in columns:
                    columns[name] = df_scaled[src].diff(k).fillna(0.0)
                cols_by_station[station].append(name)
    return pd.DataFrame(columns, index=df_scaled.index), cols_by_station


def top_cells_by_station(ranking, top):
    """{station: [kolom sel]}: `top` sel dengan korelasi tertinggi tiap
    stasiun dari ranking `rainfall.analysis` (kolom station, cell, corr)."""
    ranked = ranking.dropna(subset=["corr"]).sort_values("corr", ascending=False)
    return {station: grp["cell"].head(top).tolist() for station, grp in ranked.groupby("station", sort=False)}


def rain_feature_col(station_bq, hours):
    return f"rain_{station_bq}_{hours}h"


def rain_features(rain, cells_by_station, accum_hours, column_map, index):
    """Fitur hujan tiap stasiun pada grid per jam `index`: rata-rata hujan
    sel-sel stasiun itu, dijumlah selama k jam terakhir (termasuk jam ini)
    untuk tiap k di `accum_hours`.

    Hujan di timestamp t adalah hujan selama (t-1 jam, t], jadi fitur di baris
    t hanya memakai hujan yang sudah turun. Jam tanpa data hujan dianggap 0.

    Return (features, {station: [kolom fitur]})."""
    columns, cols_by_station = {}, {}
    for station, cells in cells_by_station.items():
        missing = [c for c in cells if c not in rain.columns]
        if missing:
            raise KeyError(f"Sel hujan {missing} untuk {station!r} tidak ada di data hujan "
                           f"(ambil dengan `make rainfall-bq` / TOP yang cukup).")
        catchment = rain[cells].mean(axis=1).reindex(index)
        n_missing = int(catchment.isna().sum())
        if n_missing:
            logger.info("[%s] %s jam tanpa data hujan diisi 0", station, f"{n_missing:,}")
        catchment = catchment.fillna(0.0)
        cols_by_station[station] = []
        for hours in accum_hours:
            name = rain_feature_col(column_map[station], hours)
            columns[name] = catchment.rolling(hours, min_periods=1).sum()
            cols_by_station[station].append(name)
    return pd.DataFrame(columns, index=index), cols_by_station


def rain_missing_hours(rain, cells_by_station, splits):
    """Jam tanpa data hujan per stasiun dan split, sebelum `rain_features` mengisinya dengan 0.

    Satu jam dihitung kosong kalau tidak ada satu pun sel stasiun itu yang punya data (rata-rata
    sel-selnya NaN, termasuk jam di luar rentang data hujan). `splits` = {nama: DatetimeIndex}.
    Return {stasiun: {split: {"hours": int, "pct": float}}}."""
    out = {}
    for station, cells in cells_by_station.items():
        catchment = rain[cells].mean(axis=1)
        out[station] = {}
        for name, index in splits.items():
            n_missing = int(catchment.reindex(index).isna().sum())
            out[station][name] = {"hours": n_missing,
                                  "pct": round(100 * n_missing / len(index), 3) if len(index) else 0.0}
    return out


def fit_rain_scalers(features, cols):
    """MinMaxScaler per kolom hujan, di-fit pada log1p(mm): hujan sangat
    miring (kebanyakan 0, sedikit nilai ekstrem). Fit di periode train saja."""
    return {c: MinMaxScaler().fit(np.log1p(features[[c]].to_numpy())) for c in cols}


def apply_rain_scalers(features, scalers, cols):
    out = features.copy()
    for c in cols:
        out[c] = scalers[c].transform(np.log1p(out[[c]].to_numpy())).ravel()
    return out
