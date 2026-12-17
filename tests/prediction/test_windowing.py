import pandas as pd
import pytest
import torch

from prediction.windowing import torch_window


def test_torch_window_shape_matches_lookback_and_features():
    df = pd.DataFrame({"station_a": range(10), "station_b": range(10, 20)})

    window = torch_window(df, lookback=4)

    assert window.shape == (1, 4, 2)
    assert torch.equal(window[0, -1], torch.tensor([9.0, 19.0]))


def test_torch_window_raises_when_not_enough_rows():
    df = pd.DataFrame({"station_a": range(3)})

    with pytest.raises(RuntimeError):
        torch_window(df, lookback=5)

