-- Forecast run terbaru dari log forecast_output (WRITE_APPEND): hanya baris dengan as_of terakhir,
-- supaya papan dan grafik tidak mencampur horizon/stasiun dari run lama dengan "sekarang" yang
-- berbeda. Dalam as_of itu, baris terbaru per (stasiun, horizon): run ulang dengan --station /
-- --horizon pada as_of yang sama menimpa barisnya saja, baris lain tetap tampil.
-- Subquery MAX(as_of) hanya memindai kolom as_of; window function hanya jalan di satu run.
-- SELECT *: tabel lama (sebelum model kuantil) belum punya predicted_lower_cm / predicted_upper_cm;
-- load_forecast mengisinya kosong, jadi query yang menyebut kolom itu tidak gagal di tabel lama.
-- Placeholder: table = tabel forecast_output
SELECT *
FROM `{table}`
WHERE as_of = (SELECT MAX(as_of) FROM `{table}`)
QUALIFY generated_at = MAX(generated_at) OVER (PARTITION BY station, horizon)
ORDER BY station, horizon
