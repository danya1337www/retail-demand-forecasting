import numpy as np
import pandas as pd

from autozakaz.models import Quantiles, policy_quantiles


def test_quantiles_order_guardrails_and_short_history():
    features = pd.DataFrame({
        "lag_7": [2, 2], "lag_14": [2, 2], "lag_28": [2, 2], "mean_7": [2, 2],
        "age": [10, 45], "category_group": [1, 1],
    })
    raw = np.array([3.0, 3.0])
    calibration = Quantiles.fit(np.ones(100), np.linspace(0.5, 3.0, 100), np.ones(100))
    predictions = policy_quantiles(raw, features, calibration)
    assert predictions[0.5][0] == predictions[0.8][0] == 2
    assert 1 <= predictions[0.5][1] <= predictions[0.8][1] <= 4
