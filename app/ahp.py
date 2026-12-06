"""AHP calculations and provisional seed matrices."""
from __future__ import annotations
import json
from pathlib import Path
import numpy as np

BASE_DIR = Path(__file__).resolve().parent.parent
_RUBRIC_CONFIG = json.loads((BASE_DIR / "config" / "rubrics.json").read_text(encoding="utf-8"))
_SEED_DATA = json.loads((BASE_DIR / "data" / "example_ahp_matrices.json").read_text(encoding="utf-8"))

PARAMETERS = [f"{p['id']} {p['name']}" for p in _RUBRIC_CONFIG["parameters"]]

# These matrices are provisional constructed judgments, not collected expert data.
# Loaded from data/example_ahp_matrices.json to maintain a single source of truth.
FRESHER_MATRIX = np.array(_SEED_DATA["fresher"], dtype=float)
EXPERIENCED_MATRIX = np.array(_SEED_DATA["experienced"], dtype=float)

# The target proportions are the provisional framework from the discussion.
# The app uses the AHP matrix eigenvector weights as its actual calculated weights.
SEED_MATRICES = {"fresher": FRESHER_MATRIX, "experienced": EXPERIENCED_MATRIX}
RI_TABLE = {1: 0.0, 2: 0.0, 3: 0.58, 4: 0.90, 5: 1.12, 6: 1.24, 7: 1.32, 8: 1.41, 9: 1.45, 10: 1.49}

def calculate_ahp(matrix):
    a = np.asarray(matrix, dtype=float)
    if a.shape != (6, 6):
        raise ValueError("Matrix must be 6x6.")
    if not np.all(np.isfinite(a)) or np.any(a <= 0):
        raise ValueError("All matrix values must be finite and positive.")
    if not np.allclose(np.diag(a), 1.0, atol=1e-6):
        raise ValueError("Diagonal values must equal 1.")
    if not np.allclose(a * a.T, 1.0, atol=1e-5):
        raise ValueError("Matrix must be reciprocal: a[i,j] = 1/a[j,i].")
    values, vectors = np.linalg.eig(a)
    idx = int(np.argmax(values.real))
    lambda_max = float(values[idx].real)
    weights = np.abs(vectors[:, idx].real)
    weights = weights / weights.sum()
    n = a.shape[0]
    ci = max(0.0, (lambda_max - n) / (n - 1))
    ri = RI_TABLE[n]
    cr = ci / ri if ri else 0.0
    return {
        "weights": weights.tolist(),
        "weights_percent": (weights * 100).tolist(),
        "lambda_max": lambda_max,
        "consistency_index": ci,
        "random_index": ri,
        "consistency_ratio": cr,
        "consistency_acceptable": cr <= 0.10,
        "note": "CR <= 0.10 is a common guideline. Review judgments if higher."
    }
