import io

import pandas as pd
import pytest
import torch

from prediction import best_model
from prediction.architectures import TORCH_ARCHITECTURES, HorizonOutput
from prediction.config import HORIZONS, Q_MEDIAN, QUANTILES
from prediction.inference import forecast_torch

N_Q = len(QUANTILES)

META = {
    "feature_cols": ["A", "B", "cal"],
    "base_feature_cols": ["A", "B", "cal"],
    "feature_cols_by_station": {"A": ["A", "B", "cal", "rain_A_1h"], "B": ["A", "B", "cal"]},
}


def _blob(model):
    buf = io.BytesIO()
    torch.save(model.state_dict(), buf)
    return buf.getvalue()


@pytest.mark.parametrize("architecture", sorted(TORCH_ARCHITECTURES))
def test_architectures_output_shape_direct_and_mimo(architecture):
    x = torch.randn(5, 12, 4)
    build = TORCH_ARCHITECTURES[architecture]
    assert build(4).eval()(x).shape == (5,)
    assert build(4, n_outputs=3).eval()(x).shape == (5, 3)


def test_horizon_output_selects_one_column():
    torch.manual_seed(0)
    model = TORCH_ARCHITECTURES["tft"](4, n_outputs=3).eval()
    x = torch.randn(2, 12, 4)
    with torch.no_grad():
        full = model(x)
        for j in range(3):
            assert torch.equal(HorizonOutput(model, j)(x), full[:, j])


def test_quantiles_config_has_median():
    assert QUANTILES == sorted(QUANTILES) and QUANTILES[Q_MEDIAN] == 0.5


def test_horizon_output_selects_quantile_block():
    # Layout output MIMO kuantil: kolom j * N_Q + k = horizon ke-j, kuantil ke-k.
    torch.manual_seed(0)
    model = TORCH_ARCHITECTURES["gru"](4, n_outputs=3 * N_Q).eval()
    x = torch.randn(2, 12, 4)
    with torch.no_grad():
        full = model(x)
        for j in range(3):
            out = HorizonOutput(model, j, n_quantiles=N_Q)(x)
            assert out.shape == (2, N_Q)
            assert torch.equal(out, full[:, j * N_Q:(j + 1) * N_Q])


@pytest.fixture
def fake_bq(monkeypatch):
    """Ganti I/O BigQuery: rows = isi tabel bobot yang dikembalikan query."""
    state = {}
    monkeypatch.setattr(best_model, "load_metadata", lambda client: META)
    monkeypatch.setattr(best_model, "run_query", lambda client, name, table, params: state["rows"])
    return state


def test_load_mimo_weights_expands_to_every_horizon(fake_bq):
    torch.manual_seed(0)
    mimo = TORCH_ARCHITECTURES["tft"](4, n_outputs=len(HORIZONS)).eval()   # stasiun A: 4 fitur
    fake_bq["rows"] = pd.DataFrame({"station": ["A"], "horizon": pd.array([None], dtype="Int64"),
                                    "weights": [_blob(mimo)]})

    models = best_model.load_torch_models(client=None, model_name="tft")

    assert sorted(models["A"]) == sorted(HORIZONS)
    x = torch.randn(1, 12, 4)
    with torch.no_grad():
        expected = mimo(x)
        for j, h in enumerate(HORIZONS):
            assert torch.allclose(models["A"][h](x), expected[:, j])


def test_load_mimo_weights_with_horizon_filter(fake_bq):
    mimo = TORCH_ARCHITECTURES["tft"](4, n_outputs=len(HORIZONS))
    fake_bq["rows"] = pd.DataFrame({"station": ["A"], "horizon": pd.array([None], dtype="Int64"),
                                    "weights": [_blob(mimo)]})

    models = best_model.load_torch_models(client=None, model_name="tft", horizon=HORIZONS[1])

    assert list(models["A"]) == [HORIZONS[1]]


def test_load_mimo_weights_rejects_mismatched_horizons(fake_bq):
    wrong = TORCH_ARCHITECTURES["tft"](4, n_outputs=len(HORIZONS) + 1)
    fake_bq["rows"] = pd.DataFrame({"station": ["A"], "horizon": pd.array([None], dtype="Int64"),
                                    "weights": [_blob(wrong)]})

    with pytest.raises(RuntimeError, match="HORIZONS"):
        best_model.load_torch_models(client=None, model_name="tft")


@pytest.mark.parametrize("architecture", sorted(TORCH_ARCHITECTURES))
def test_load_quantile_mimo_weights(fake_bq, architecture):
    torch.manual_seed(0)
    mimo = TORCH_ARCHITECTURES[architecture](4, n_outputs=len(HORIZONS) * N_Q).eval()
    fake_bq["rows"] = pd.DataFrame({"station": ["A"], "horizon": pd.array([None], dtype="Int64"),
                                    "weights": [_blob(mimo)]})

    models = best_model.load_torch_models(client=None, model_name=architecture)

    x = torch.randn(1, 12, 4)
    with torch.no_grad():
        expected = mimo(x)
        for j, h in enumerate(HORIZONS):
            out = models["A"][h](x)
            assert out.shape == (1, N_Q)
            assert torch.allclose(out, expected[:, j * N_Q:(j + 1) * N_Q])


def test_load_point_mimo_weights_still_supported(fake_bq):
    # Bobot MIMO lama (MSE, satu nilai per horizon) tetap bisa dimuat sampai dilatih ulang.
    torch.manual_seed(0)
    mimo = TORCH_ARCHITECTURES["lstm"](4, n_outputs=len(HORIZONS)).eval()
    fake_bq["rows"] = pd.DataFrame({"station": ["A"], "horizon": pd.array([None], dtype="Int64"),
                                    "weights": [_blob(mimo)]})

    models = best_model.load_torch_models(client=None, model_name="lstm")

    x = torch.randn(1, 12, 4)
    with torch.no_grad():
        for j, h in enumerate(HORIZONS):
            assert torch.allclose(models["A"][h](x), mimo(x)[:, j])


class _Const(torch.nn.Module):
    def __init__(self, values):
        super().__init__()
        self.values = torch.tensor([values], dtype=torch.float32)

    def forward(self, x):
        return self.values.squeeze(-1) if self.values.shape[-1] == 1 else self.values


def _scaled_frame(n=12):
    idx = pd.date_range("2026-01-01", periods=n, freq="h")
    return pd.DataFrame({"a": range(n)}, index=idx, dtype=float)


def test_forecast_torch_quantile_returns_sorted_median_and_bounds():
    # Kuantil yang bersilangan diurutkan dulu: median = nilai tengah, batas = min/max.
    crossed = [0.1 * k for k in range(N_Q, 0, -1)]   # urutan terbalik
    df = _scaled_frame()
    as_of, forecast_time, median, lower, upper = forecast_torch(_Const(crossed), df, 12, 3, "cpu")
    expected = sorted(crossed)
    assert as_of == df.index[-1] and forecast_time == df.index[-1] + pd.Timedelta(hours=3)
    assert median == pytest.approx(expected[Q_MEDIAN])
    assert (lower, upper) == (pytest.approx(expected[0]), pytest.approx(expected[-1]))


def test_forecast_torch_point_model_has_no_bounds():
    _, _, median, lower, upper = forecast_torch(_Const([0.42]), _scaled_frame(), 12, 1, "cpu")
    assert median == pytest.approx(0.42) and lower is None and upper is None


def test_load_direct_weights_still_supported(fake_bq):
    direct = TORCH_ARCHITECTURES["gru"](3)   # stasiun B tanpa hujan: 3 fitur
    fake_bq["rows"] = pd.DataFrame({"station": ["B", "B"], "horizon": pd.array([1, 3], dtype="Int64"),
                                    "weights": [_blob(direct), _blob(direct)]})

    models = best_model.load_torch_models(client=None, model_name="gru")

    assert sorted(models["B"]) == [1, 3]
    assert models["B"][1](torch.randn(2, 12, 3)).shape == (2,)


@pytest.mark.parametrize("architecture,hparams", [
    ("lstm", {"hidden_size": 64, "num_layers": 1, "dropout": 0.1, "lr": 3e-4, "batch_size": 128}),
    ("gru", {"hidden_size": 256, "num_layers": 2, "dropout": 0.3}),
    ("tft", {"hidden_size": 32, "n_heads": 1, "dropout": 0.1, "lstm_layers": 2, "lr": 1e-3}),
])
def test_load_weights_trained_with_tuned_hparams(fake_bq, architecture, hparams):
    import json
    from prediction.architectures import build_model
    torch.manual_seed(0)
    tuned = build_model(architecture, 4, n_outputs=len(HORIZONS) * N_Q, hparams=hparams).eval()
    fake_bq["rows"] = pd.DataFrame({"station": ["A"], "horizon": pd.array([None], dtype="Int64"),
                                    "weights": [_blob(tuned)], "hparams": [json.dumps(hparams)]})

    models = best_model.load_torch_models(client=None, model_name=architecture)

    x = torch.randn(2, 12, 4)
    with torch.no_grad():
        assert torch.allclose(models["A"][HORIZONS[0]](x), tuned(x)[:, :N_Q])


def test_build_model_defaults_match_the_untuned_architectures():
    from prediction.architectures import DEFAULT_HPARAMS, build_model
    for architecture, build in TORCH_ARCHITECTURES.items():
        a, b = build(4, n_outputs=3), build_model(architecture, 4, n_outputs=3, hparams=None)
        assert [p.shape for p in a.parameters()] == [p.shape for p in b.parameters()]
    assert DEFAULT_HPARAMS["lstm"] == {"hidden_size": 128, "num_layers": 2, "dropout": 0.2}
    assert DEFAULT_HPARAMS["tft"] == {"hidden_size": 64, "n_heads": 4, "dropout": 0.2, "lstm_layers": 1}


def test_null_hparams_column_falls_back_to_defaults(fake_bq):
    mimo = TORCH_ARCHITECTURES["gru"](4, n_outputs=len(HORIZONS) * N_Q)
    fake_bq["rows"] = pd.DataFrame({"station": ["A"], "horizon": pd.array([None], dtype="Int64"),
                                    "weights": [_blob(mimo)], "hparams": [None]})
    models = best_model.load_torch_models(client=None, model_name="gru")
    assert sorted(models["A"]) == sorted(HORIZONS)
