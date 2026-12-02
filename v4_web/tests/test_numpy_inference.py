"""NumPy serving of the live networks (plan Phase 8, P2)."""

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

import numpy as np

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))

from nn_numpy import NumpyMLP, sigmoid, softmax

FOOTBALL = WEB.parent / "v4_backend" / "notebooks" / "v4_backend" / "models"
NBA = WEB / "nba" / "model"
PAIRS = ((FOOTBALL / "football_v5.npz", FOOTBALL / "football_v5.pth"),
         (NBA / "win_prob_net_v4.npz", NBA / "win_prob_net_v4.pth"))
HAVE_TORCH = importlib.util.find_spec("torch") is not None


class ExportFreshnessTests(unittest.TestCase):
    def test_npz_matches_current_checkpoint(self):
        for npz, pth in PAIRS:
            meta = NumpyMLP.load(npz).meta
            self.assertEqual(meta["source_sha256"], hashlib.sha256(pth.read_bytes()).hexdigest(),
                             f"{npz.name} is stale: run scripts/export_numpy_weights.py")

    def test_metadata_matches_app_contracts(self):
        from model_contract import FOOTBALL_FEATURE_COLS
        football = NumpyMLP.load(PAIRS[0][0])
        self.assertEqual(tuple(football.meta["feature_cols"]), FOOTBALL_FEATURE_COLS)
        self.assertEqual(football.n_features, 8)
        nba = NumpyMLP.load(PAIRS[1][0])
        config = json.loads((NBA / "model_config_v4.json").read_text(encoding="utf-8"))
        self.assertEqual(nba.meta["feature_cols"], config["feature_cols"])
        self.assertEqual(nba.n_features, 14)


@unittest.skipUnless(HAVE_TORCH, "torch not installed")
class TorchParityTests(unittest.TestCase):
    def test_football_and_nba_match_torch(self):
        import torch
        from torch_models import FootballWinProbNet, WinProbNet
        rng = np.random.default_rng(42)

        ckpt = torch.load(PAIRS[0][1], map_location="cpu", weights_only=False)
        net = FootballWinProbNet(**ckpt["arch"])
        net.load_state_dict(ckpt["model_state"])
        net.eval()
        x = rng.normal(size=(2000, 8)).astype("float32")
        with torch.no_grad():
            expected = softmax(net(torch.tensor(x)).numpy(), ckpt["temperature"])
        got = softmax(NumpyMLP.load(PAIRS[0][0]).logits(x), ckpt["temperature"])
        self.assertLess(float(np.abs(got - expected).max()), 1e-5)

        config = json.loads((NBA / "model_config_v4.json").read_text(encoding="utf-8"))["model_config"]
        raw = torch.load(PAIRS[1][1], map_location="cpu", weights_only=True)
        nba = WinProbNet(config["n_features"], config["hidden_dims"], config["dropout"],
                         config["use_batchnorm"])
        nba.load_state_dict(raw.get("state_dict", raw))
        nba.eval()
        x = rng.normal(size=(2000, 14)).astype("float32")
        with torch.no_grad():
            expected = torch.sigmoid(nba.logits(torch.tensor(x))).numpy()[:, 0]
        got = sigmoid(NumpyMLP.load(PAIRS[1][0]).logits(x))[:, 0]
        self.assertLess(float(np.abs(got - expected).max()), 1e-5)


class RuntimeImportTests(unittest.TestCase):
    def test_app_and_nba_model_load_without_torch(self):
        code = ("import sys; sys.path.insert(0, '.'); import main; from nba_model import NBAModel; "
                "m = NBAModel(); m.setup(); "
                "print('LOADED', m.loaded, main.nn_model is not None, 'torch' in sys.modules)")
        env = {**os.environ, "LIVE_CAPTURE_ENABLED": "0", "KEEP_WARM_ENABLED": "0", "PYTHONUTF8": "1"}
        out = subprocess.run([sys.executable, "-c", code], cwd=WEB, env=env,
                             capture_output=True, text=True, timeout=180).stdout
        line = next(l for l in out.splitlines() if l.startswith("LOADED"))
        self.assertEqual(line, "LOADED True True False")


if __name__ == "__main__":
    unittest.main()
