"""Check that the app's runtime requirements can load both prediction models.

Run from the repository root after installing only ``v4_web/requirements.txt``:

    python v4_web/scripts/runtime_smoke.py

It imports ``main`` (which loads the football network and scaler) and loads
the NBA model artifacts. It does not start the server, call any sports
provider, or write to the prediction databases.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    os.chdir(WEB_ROOT)
    sys.path.insert(0, str(WEB_ROOT))

    import main as app_main  # noqa: PLC0415 - import is the check
    from nba_model import nba_model  # noqa: PLC0415

    nba_model.setup()
    checks = {
        "football_model_loaded": app_main.nn_model is not None,
        "football_scaler_loaded": app_main.nn_scaler is not None,
        "nba_model_loaded": bool(nba_model.loaded),
    }
    for name, passed in checks.items():
        print(f"{name}: {'ok' if passed else 'FAILED'}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
