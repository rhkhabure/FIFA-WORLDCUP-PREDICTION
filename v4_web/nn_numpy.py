"""NumPy inference for the live networks (plan Phase 8, P2).

Both live networks are small multilayer perceptrons:
  football v5  8 -> 40 -> 20 -> 3   (ReLU; dropout is inactive at inference)
  NBA v4      14 -> 128 -> 64 -> 32 -> 1  (Linear -> BatchNorm -> ReLU per block)
so serving them needs only matrix products. That removes PyTorch (about 1 GB)
from the app runtime; training keeps PyTorch in .venv-train.

Weights are exported from the PyTorch checkpoints by
scripts/export_numpy_weights.py into ``.npz`` files next to them. Each file
records the checkpoint's SHA-256, and tests/test_numpy_inference.py checks
that NumPy and PyTorch give the same outputs (to 1e-5) on the same inputs.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np


class NumpyMLP:
    """A feed-forward network as an ordered list of layers.

    Layer kinds: ("linear", W, b) with W shaped (out, in) like PyTorch;
    ("batchnorm", mean, var, gamma, beta, eps) in inference form; ("relu",).
    """

    def __init__(self, layers: list[tuple], meta: dict):
        self.layers = layers
        self.meta = meta

    @property
    def n_features(self) -> int:
        return int(self.layers[0][1].shape[1])

    def logits(self, x: np.ndarray) -> np.ndarray:
        h = np.asarray(x, dtype=np.float64)
        if h.ndim == 1:
            h = h[None, :]
        for layer in self.layers:
            kind = layer[0]
            if kind == "linear":
                _, w, b = layer
                h = h @ w.T + b
            elif kind == "batchnorm":
                _, mean, var, gamma, beta, eps = layer
                h = (h - mean) / np.sqrt(var + eps) * gamma + beta
            elif kind == "relu":
                h = np.maximum(h, 0.0)
            else:                                      # pragma: no cover
                raise ValueError(f"unknown layer {kind}")
        return h

    # ── Persistence ─────────────────────────────────────────────────────────

    def save(self, path: Path) -> None:
        arrays: dict[str, np.ndarray] = {}
        spec = []
        for i, layer in enumerate(self.layers):
            kind = layer[0]
            if kind == "linear":
                arrays[f"l{i}_w"], arrays[f"l{i}_b"] = layer[1], layer[2]
            elif kind == "batchnorm":
                (arrays[f"l{i}_mean"], arrays[f"l{i}_var"],
                 arrays[f"l{i}_gamma"], arrays[f"l{i}_beta"]) = layer[1:5]
                arrays[f"l{i}_eps"] = np.array(layer[5])
            spec.append(kind)
        arrays["meta_json"] = np.array(json.dumps({**self.meta, "layers": spec}))
        np.savez(path, **arrays)

    @classmethod
    def load(cls, path: Path) -> "NumpyMLP":
        with np.load(path, allow_pickle=False) as data:
            meta = json.loads(str(data["meta_json"]))
            layers = []
            for i, kind in enumerate(meta["layers"]):
                if kind == "linear":
                    layers.append(("linear", data[f"l{i}_w"].astype(np.float64),
                                   data[f"l{i}_b"].astype(np.float64)))
                elif kind == "batchnorm":
                    layers.append(("batchnorm",) + tuple(
                        data[f"l{i}_{k}"].astype(np.float64)
                        for k in ("mean", "var", "gamma", "beta")) + (float(data[f"l{i}_eps"]),))
                else:
                    layers.append((kind,))
        return cls(layers, {k: v for k, v in meta.items() if k != "layers"})


def softmax(logits: np.ndarray, temperature: float = 1.0) -> np.ndarray:
    z = np.asarray(logits, dtype=np.float64) / temperature
    z = z - z.max(axis=-1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=-1, keepdims=True)


def sigmoid(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    return np.where(x >= 0, 1.0 / (1.0 + np.exp(-np.abs(x))), np.exp(-np.abs(x)) / (1.0 + np.exp(-np.abs(x))))
