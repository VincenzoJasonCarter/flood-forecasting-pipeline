"""Calendar features derived from the DatetimeIndex (hourly or daily)."""

import holidays
import pandas as pd


def add_calendar_features(df):
    df = df.copy()
    idx = df.index

    df["hour"] = idx.hour  # selalu 0 untuk index harian
    df["month"] = idx.month
    df["day_of_week"] = idx.dayofweek  # 0=Mon, 6=Sun
    df["is_weekend"] = (idx.dayofweek >= 5).astype(int)

    id_hol = holidays.Indonesia(years=idx.year.unique().tolist())
    # Cast eksplisit: isin terhadap objek datetime.date tanpa cast selalu
    # False di pandas >= 3 (di pandas 2.x hanya FutureWarning).
    holiday_dates = pd.to_datetime(list(id_hol.keys()))
    df["is_holiday"] = idx.normalize().isin(holiday_dates).astype(int)

    # `is_rainy_season` tidak lagi dibuat: encoding-nya dulu terbalik (1 = kemarau)
    # dan isinya sepenuhnya ditentukan `month`. Model lama yang memakainya dilayani
    # oleh preprocessing.features.encode_calendar (diturunkan dari month).
    return df
