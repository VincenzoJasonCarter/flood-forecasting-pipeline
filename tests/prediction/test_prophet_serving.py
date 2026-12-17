"""Prophet serving: one model per (station, horizon), regressors at t, ds = t + h."""

import pickle

import pandas as pd
import pytest

from prediction import best_model
from prediction.config import TIME_STEP
from prediction.inference import forecast_prophet
from prediction.windowing import prophet_frame


class FakeProphet:
    """Stand-in for a fitted Prophet model: yhat = sum of regressors + offset; remembers its input."""

    def __init__(self, regressors, offset=0.0):
        self.extra_regressors = {r: {} for r in regressors}
        self.offset = offset
        self.seen = None

    def predict(self, df):
        self.seen = df.copy()
        return pd.DataFrame({"ds": df["ds"], "yhat": df[list(self.extra_regressors)].sum(axis=1) + self.offset})


def _frame():
    index = pd.date_range("2024-01-01", periods=3, freq="h", name="datetime")
    return pd.DataFrame({"target": [0.1, 0.2, 0.3], "other": [0.4, 0.5, 0.6]}, index=index)


def test_prophet_frame_takes_regressors_at_t_and_ds_at_forecast_time():
    df = _frame()
    t_h = df.index[-1] + 3 * TIME_STEP

    out = prophet_frame(df, regressors=["other"], forecast_time=t_h)

    assert list(out.columns) == ["ds", "other"]
    assert len(out) == 1
    assert out["ds"].iloc[0] == t_h
    assert out["other"].iloc[0] == pytest.approx(0.6)


def test_forecast_prophet_predicts_t_plus_h_from_latest_regressors():
    df = _frame()
    model = FakeProphet(["other"], offset=1.0)

    as_of, forecast_time, pred = forecast_prophet(model, df, regressors=["other"], horizon=3)

    assert as_of == df.index[-1]
    assert forecast_time == df.index[-1] + 3 * TIME_STEP
    assert model.seen["ds"].iloc[0] == forecast_time
    assert pred == pytest.approx(1.6)


@pytest.fixture
def fake_bq(monkeypatch):
    state = {}

    def run_query(client, name, table, params):
        state["params"] = {p.name: p.value for p in params}
        return state["rows"]

    monkeypatch.setattr(best_model, "run_query", run_query)
    return state


def _rows(entries):
    return pd.DataFrame({
        "station": [s for s, _, _ in entries],
        "horizon": pd.array([h for _, h, _ in entries], dtype="Int64"),
        "weights": [pickle.dumps(m) for _, _, m in entries],
    })


def test_load_prophet_models_per_station_and_horizon(fake_bq):
    fake_bq["rows"] = _rows([("A", 1, FakeProphet(["B"], 1.0)), ("A", 3, FakeProphet(["B"], 3.0)),
                             ("B", 1, FakeProphet(["A"], 5.0))])

    models = best_model.load_prophet_models(client=None)

    assert sorted(models) == ["A", "B"]
    assert sorted(models["A"]) == [1, 3]
    assert models["A"][3].offset == 3.0
    assert models["B"][1].offset == 5.0


def test_load_prophet_models_passes_horizon_filter(fake_bq):
    fake_bq["rows"] = _rows([("A", 3, FakeProphet(["B"]))])

    models = best_model.load_prophet_models(client=None, station="A", horizon=3)

    assert fake_bq["params"] == {"station": "A", "horizon": 3}
    assert list(models["A"]) == [3]


def test_load_prophet_models_rejects_old_single_model_weights(fake_bq):
    fake_bq["rows"] = _rows([("A", None, FakeProphet(["B"]))])

    with pytest.raises(RuntimeError, match="per horizon"):
        best_model.load_prophet_models(client=None)
