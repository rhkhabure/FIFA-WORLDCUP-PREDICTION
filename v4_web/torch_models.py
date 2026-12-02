"""PyTorch definitions of the live networks, for training and export only.

The app serves the networks with NumPy (nn_numpy.py). Training scripts,
scripts/export_numpy_weights.py and the parity tests import these classes;
the app runtime does not import PyTorch.
"""

import torch
import torch.nn as nn


class FootballWinProbNet(nn.Module):
    """Football live network (v4/v5 shape): n -> 40 -> 20 -> 3."""

    def __init__(self, n_features=11, n_classes=3, h1=40, h2=20, dropout=0.30):
        super().__init__()
        self.fc1 = nn.Linear(n_features, h1)
        self.fc2 = nn.Linear(h1, h2)
        self.head = nn.Linear(h2, n_classes)
        self.drop = nn.Dropout(dropout)
        self.act = nn.ReLU()

    def forward(self, x):
        x = self.drop(self.act(self.fc1(x)))
        x = self.drop(self.act(self.fc2(x)))
        return self.head(x)


class WinProbNet(nn.Module):
    """NBA live network: (Linear -> BatchNorm -> ReLU -> Dropout)* -> Linear."""

    def __init__(self, n_features, hidden_dims, dropout=0.25, use_batchnorm=True):
        super().__init__()
        layers = []
        in_dim = n_features
        for out_dim in hidden_dims:
            layers.append(nn.Linear(in_dim, out_dim, bias=not use_batchnorm))
            if use_batchnorm:
                layers.append(nn.BatchNorm1d(out_dim))
            layers.append(nn.ReLU(inplace=True))
            layers.append(nn.Dropout(p=dropout))
            in_dim = out_dim
        layers.append(nn.Linear(in_dim, 1))
        self.net = nn.Sequential(*layers)

    def forward(self, x):
        return torch.sigmoid(self.net(x))

    def logits(self, x):
        return self.net(x)
