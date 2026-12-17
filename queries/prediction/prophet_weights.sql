-- Model Prophet per (stasiun, horizon). Baris lama dengan horizon NULL (satu model per
-- stasiun) ikut terbaca supaya Python bisa menolaknya dengan pesan yang jelas.
-- Placeholder: table = tabel bobot model (mis. prophet_weights_hourly)
-- Parameter  : @station STRING dan @horizon INT64, masing-masing boleh NULL (NULL = tanpa filter)
SELECT station, horizon, weights
FROM `{table}`
WHERE (@station IS NULL OR station = @station)
  AND (@horizon IS NULL OR horizon IS NULL OR horizon = @horizon)
