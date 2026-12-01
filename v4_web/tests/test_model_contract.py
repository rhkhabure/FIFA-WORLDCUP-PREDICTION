import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from model_contract import (
    FOOTBALL_FEATURE_COLS,
    validate_football_contract,
    validate_nba_contract,
)


class ModelContractTests(unittest.TestCase):
    def test_accepts_matching_contract(self):
        state = {"fc.weight": np.zeros((4, len(FOOTBALL_FEATURE_COLS)))}
        checkpoint = {
            "feature_cols": list(FOOTBALL_FEATURE_COLS),
            "arch": {"n_features": len(FOOTBALL_FEATURE_COLS)},
            "model_state": state,
        }
        validate_football_contract(
            checkpoint,
            SimpleNamespace(n_features_in_=len(FOOTBALL_FEATURE_COLS)),
        )

    def test_rejects_feature_order_mismatch(self):
        with self.assertRaises(ValueError):
            validate_nba_contract(
                {
                    "feature_cols": ["wrong"],
                    "model_config": {"n_features": 1},
                },
                {"net.0.weight": np.zeros((4, 1))},
                SimpleNamespace(n_features_in_=1),
                ["expected"],
            )


if __name__ == "__main__":
    unittest.main()
