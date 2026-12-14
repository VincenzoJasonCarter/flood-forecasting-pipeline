"""Full raw preprocessing pipeline, chaining every step of the package together."""

import logging
from datetime import date, timedelta

import pandas as pd

from .config import (
    CALENDAR_COLS,
    CLEAN_GLITCHES,
    LEGACY_CALENDAR_COLS,
    GAP_LIMIT,
    GRANULARITIES,
    GRANULARITY,
    INCREMENTAL_OVERLAP_DAYS,
    START_DATE,
    default_output_path,
    is_observed_col,
    station_columns,
    station_features_table,
)
from .crawler import crawl_range, get_token
from .features import add_calendar_features
from .gaps import fill_gaps, gap_lengths, observed_flags
from .outliers import OUTLIER_COLS, clean_glitches, flag_outliers
from .parsing import flatten_records
from .resampling import resample_hourly, to_daily_max, to_wide
from .storage import get_client, load_existing_features, save_parquet, save_station_features

logger = logging.getLogger(__name__)


def _resume_start(output_path, overlap_days):
    """Return (existing_df, start) untuk crawl incremental.

    Kalau output belum ada, existing_df None dan start None (caller jatuh
    ke full crawl)."""
    if not output_path.exists():
        return None, None
    existing = pd.read_parquet(output_path)
    if existing.empty:
        return None, None
    start = existing.index.max().date() - timedelta(days=overlap_days)
    return existing, start.isoformat()


def _bq_resume(client, table_id, overlap_days):
    """Seperti _resume_start, tapi titik lanjut diambil dari MAX(datetime) tabel BigQuery."""
    existing = load_existing_features(client, table_id)
    if existing is None:
        return None, None
    start = existing.index.max().date() - timedelta(days=overlap_days)
    return existing, start.isoformat()


def _merge_incremental(existing, new, start):
    """Gabungkan output lama dengan hasil crawl baru.

    Hari pertama window (`start`) hanya konteks interpolasi, jadi barisnya
    tetap dari `existing`; SEMUA baris sejak `start` + 1 hari diganti hasil
    baru — termasuk jam-jam terakhir output lama yang mungkin masih NaN (laporan
    telat), hasil ffill, atau rata-rata dari laporan yang belum lengkap.
    Kolom mengikuti `existing` supaya skema tabel tidak berubah. Kalau skema
    kolom turunan (flag observasi, kalender) berbeda, output lama dibuat versi
    kode sebelumnya dan harus dibangun ulang dengan full crawl."""
    stale = ([c for c in new.columns if c not in existing.columns and (is_observed_col(c) or c in CALENDAR_COLS)]
             + [c for c in existing.columns if c in LEGACY_CALENDAR_COLS])
    if stale:
        raise RuntimeError(f"Skema output lama tidak cocok dengan kode sekarang (kolom {stale}). "
                           f"Jalankan full crawl sekali (`make raw-preprocess-bq`) lalu incremental lagi.")
    cut = pd.Timestamp(start) + timedelta(days=1)
    extra = [c for c in new.columns if c not in existing.columns]
    if extra:
        logger.warning("Kolom tidak ada di output lama, dilewati: %s", extra)
    new = new.reindex(columns=existing.columns)
    merged = pd.concat([existing[existing.index < cut], new[new.index >= cut]])
    observed = [c for c in merged.columns if is_observed_col(c)]
    return merged[station_columns(merged.columns) + observed + CALENDAR_COLS]


def run(start=START_DATE, end=None, granularity=GRANULARITY, output_path=None, write_bq=False,
        incremental=False, overlap_days=INCREMENTAL_OVERLAP_DAYS):
    """Jalankan pipeline.

    incremental=True: crawl hanya dari `overlap_days` hari sebelum tanggal
    terakhir di `output_path`, lalu gabungkan dengan output lama. Kalau output
    belum ada, jatuh ke full crawl dari `start`.

    incremental=True + write_bq=True: sama, tapi output lama dibaca dari tabel
    BigQuery (sumber kebenaran, titik lanjut = MAX(datetime)). Hasil gabungan
    menimpa tabel (WRITE_TRUNCATE, atomik) dan parquet lokal."""
    # Validasi sebelum crawl, supaya typo tidak baru ketahuan setelah crawl panjang.
    if granularity not in GRANULARITIES:
        raise ValueError(f"granularity harus salah satu dari {GRANULARITIES}, bukan {granularity!r}")
    end = end or date.today().isoformat()
    output_path = output_path or default_output_path(granularity)
    table_id = station_features_table(granularity)
    token = get_token()

    existing = None
    client = get_client() if write_bq else None
    if incremental:
        if write_bq:
            existing, resume = _bq_resume(client, table_id, overlap_days)
            source = table_id
        else:
            existing, resume = _resume_start(output_path, overlap_days)
            source = output_path
        if existing is None:
            logger.info("Incremental: %s belum ada, full crawl dari %s", source, start)
        else:
            start = resume
            logger.info("Incremental: output lama s/d %s, crawl ulang dari %s", existing.index.max(), start)

    raw, failed = crawl_range(start, end, token)
    logger.info("rows: %s, failed days: %d", f"{len(raw):,}", len(failed))
    if failed:
        logger.warning("failed: %s", failed)
    if not raw:
        # Window incremental selalu mencakup hari yang sudah ada datanya, jadi
        # nol baris berarti API tidak terjangkau (mis. diblokir dari IP luar
        # Indonesia), bukan "tidak ada data baru" — gagal keras supaya run
        # terjadwal tidak sukses tanpa menulis apa pun.
        raise RuntimeError(f"API tidak mengembalikan data untuk {start} -> {end} "
                           f"({len(failed)} hari gagal).")

    df = flatten_records(raw)
    df_long = resample_hourly(df)
    logger.info("Resampled: %s | stations: %d", df_long.shape, df_long["station_name"].nunique())

    df_long = flag_outliers(df_long)
    outlier_stats = (df_long.groupby("station_name")[OUTLIER_COLS].mean()
                     .sort_values("outlier_any", ascending=False))
    logger.info("Outlier ratio per stasiun:\n%s", outlier_stats.round(4).to_string())

    df_wide = to_wide(df_long)
    logger.info("Wide: %s rows x %d stations | %s -> %s",
                f"{df_wide.shape[0]:,}", df_wide.shape[1], df_wide.index[0], df_wide.index[-1])

    if CLEAN_GLITCHES:
        # Sebelum fill_gaps, supaya nilai yang dibuang ikut diinterpolasi.
        df_wide, glitch_stats = clean_glitches(df_wide)
        logger.info("Glitch dibuang per stasiun:\n%s", glitch_stats.to_string())

    gap_summary = pd.DataFrame({
        station: {
            "missing_before": df_wide[station].isna().sum(),
            f"gaps_gt_{GAP_LIMIT}h": sum(1 for n in gap_lengths(df_wide[station]) if n > GAP_LIMIT),
        }
        for station in df_wide.columns
    }).T

    # Sebelum fill_gaps: jam yang nanti diisi (gaps di sini, median di
    # preprocessing) ditandai 0, supaya model tidak dievaluasi pada target isian.
    observed = observed_flags(df_wide)
    df_filled = fill_gaps(df_wide)
    gap_summary["missing_after"] = df_filled.isna().sum()
    logger.info("Missing per stasiun (sebelum/sesudah pengisian gap):\n%s",
                gap_summary.sort_values("missing_before", ascending=False).to_string())

    if granularity == "daily":
        df_out = to_daily_max(df_filled)
        # Hari dianggap terobservasi kalau minimal satu jamnya hasil pengukuran.
        observed = to_daily_max(observed)
        logger.info("Daily max: %s days x %d stations | days still NaN per stasiun: %s",
                    f"{df_out.shape[0]:,}", df_out.shape[1], df_out.isna().sum().to_dict())
    else:
        df_out = df_filled

    df_fe = add_calendar_features(df_out.join(observed))
    logger.info("%s station features: %s | holiday rows: %s", granularity, df_fe.shape, f"{df_fe['is_holiday'].sum():,}")

    if existing is not None:
        n_before = len(existing)
        df_fe = _merge_incremental(existing, df_fe, start)
        logger.info("Merged with existing output: %s (+%s rows) | %s -> %s",
                    df_fe.shape, f"{len(df_fe) - n_before:,}", df_fe.index[0], df_fe.index[-1])

    save_parquet(df_fe, output_path)
    if write_bq:
        # Seluruh tabel ditimpa (bukan APPEND) supaya jam-jam overlap ikut
        # terkoreksi. WRITE_TRUNCATE atomik dan tidak butuh DML.
        save_station_features(client, df_fe, table_id)
        logger.info("Saved: %s -> BigQuery", table_id)

    return df_fe
