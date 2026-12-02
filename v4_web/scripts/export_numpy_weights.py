"""Export the live networks' PyTorch checkpoints to NumPy (plan Phase 8, P2).

Writes, next to each checkpoint:
  football_v5.npz       from football_v5.pth
  win_prob_net_v4.npz   from win_prob_net_v4.pth (+ model_config_v4.json)

Each file stores the layer arrays, the feature columns, the temperature and
the SHA-256 of its source checkpoint. Run after any retraining (needs torch):
    python v4_web/scripts/export_numpy_weights.py
"""

from __future__ import annotations

import hashlib
import json
import pickle
import sys
from pathlib import Path

import numpy as np

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))

from nn_numpy import NumpyMLP  # noqa: E402

FOOTBALL_DIR = WEB.parent / "v4_backend" / "notebooks" / "v4_backend" / "models"
NBA_DIR = WEB / "nba" / "model"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _arr(t) -> np.ndarray:
    return t.detach().cpu().numpy().astype(np.float64)


def football_layers(state: dict) -> list[tuple]:
    return [("linear", _arr(state["fc1.weight"]), _arr(state["fc1.bias"])), ("relu",),
            ("linear", _arr(state["fc2.weight"]), _arr(state["fc2.bias"])), ("relu",),
            ("linear", _arr(state["head.weight"]), _arr(state["head.bias"]))]


def nba_layers(state: dict, hidden_dims: list[int]) -> list[tuple]:
    """Walk net.<i> in order: Linear (no bias with batch-norm), BatchNorm, ReLU,
    Dropout per block, then the output Linear."""
    layers, i = [], 0
    for _ in hidden_dims:
        w = _arr(state[f"net.{i}.weight"])
        b = _arr(state[f"net.{i}.bias"]) if f"net.{i}.bias" in state else np.zeros(w.shape[0])
        layers.append(("linear", w, b))
        if f"net.{i + 1}.running_mean" in state:
            bn = i + 1
            layers.append(("batchnorm", _arr(state[f"net.{bn}.running_mean"]),
                           _arr(state[f"net.{bn}.running_var"]), _arr(state[f"net.{bn}.weight"]),
                           _arr(state[f"net.{bn}.bias"]), 1e-5))
            i += 4            # Linear, BatchNorm, ReLU, Dropout
        else:
            i += 3            # Linear, ReLU, Dropout
        layers.append(("relu",))
    layers.append(("linear", _arr(state[f"net.{i}.weight"]), _arr(state[f"net.{i}.bias"])))
    return layers


def export_football() -> Path:
    import torch
    src = FOOTBALL_DIR / "football_v5.pth"
    ckpt = torch.load(src, map_location="cpu", weights_only=False)
    meta = {"model": "football-neural-live-v5", "feature_cols": list(ckpt["feature_cols"]),
            "arch": ckpt["arch"], "temperature": float(ckpt.get("temperature", 1.0)),
            "output": "softmax over [away, draw, home]", "source": src.name,
            "source_sha256": sha256(src)}
    out = src.with_suffix(".npz")
    NumpyMLP(football_layers(ckpt["model_state"]), meta).save(out)
    return out


def export_nba() -> Path:
    import torch
    src = NBA_DIR / "win_prob_net_v4.pth"
    config = json.loads((NBA_DIR / "model_config_v4.json").read_text(encoding="utf-8"))
    raw = torch.load(src, map_location="cpu", weights_only=True)
    state = raw.get("state_dict", raw) if isinstance(raw, dict) else raw
    with open(NBA_DIR / "calibration_t_v4.pkl", "rb") as fh:
        t = pickle.load(fh)
    meta = {"model": "nba-neural-live-v2", "feature_cols": config["feature_cols"],
            "model_config": config["model_config"],
            "temperature": float(t.get("T", 1.0)) if isinstance(t, dict) else float(t),
            "output": "sigmoid -> P(home win)", "source": src.name, "source_sha256": sha256(src)}
    out = src.with_suffix(".npz")
    NumpyMLP(nba_layers(state, config["model_config"]["hidden_dims"]), meta).save(out)
    return out


def main() -> int:
    for path in (export_football(), export_nba()):
        print(f"wrote {path} ({path.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
