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


def calculate_topsis_score(scores: list[int | float | None], weights: list[float]) -> float:
    """TOPSIS closeness coefficient (0-100) using fixed 1-5 rubric ideal/anti-ideal anchors."""
    if len(scores) != 6 or len(weights) != 6:
        raise ValueError("Expected six scores and six weights.")
    pairs = []
    for s, w in zip(scores, weights):
        if s is None:
            continue
        val = float(s)
        wt = float(w)
        if val < 1 or val > 5 or wt < 0:
            raise ValueError("Scores must be 1..5 (or None) and weights non-negative.")
        pairs.append((val, wt))
    w_sum = sum(wt for _, wt in pairs)
    if w_sum <= 0:
        raise ValueError("At least one applicable criterion with positive weight is required.")
    d_pos_sq = 0.0
    d_neg_sq = 0.0
    for val, wt in pairs:
        wn = wt / w_sum
        v = wn * (val / 5.0)
        v_pos = wn * 1.0
        v_neg = wn * (1.0 / 5.0)
        d_pos_sq += (v - v_pos) ** 2
        d_neg_sq += (v - v_neg) ** 2
    d_pos = float(np.sqrt(d_pos_sq))
    d_neg = float(np.sqrt(d_neg_sq))
    denom = d_pos + d_neg
    return round(100.0 * (d_neg / denom), 2) if denom > 0 else 0.0


def parse_min_scores(raw_min_scores: str | list | None) -> list[int | None] | None:
    """Parse optional per-criterion minimum thresholds from JSON string or list."""
    if raw_min_scores is None or raw_min_scores == "":
        return None
    parsed = json.loads(raw_min_scores) if isinstance(raw_min_scores, str) else raw_min_scores
    if not isinstance(parsed, list) or len(parsed) != 6:
        raise ValueError("min_scores must be a list of 6 values (each 1-5 or null).")
    out: list[int | None] = []
    for val in parsed:
        if val is None or val == "":
            out.append(None)
        else:
            iv = int(val)
            if iv < 1 or iv > 5:
                raise ValueError("Each min_score threshold must be between 1 and 5.")
            out.append(iv)
    return out if any(v is not None for v in out) else None


def evaluate_hurdles(
    scores: list[int | None],
    min_scores: list[int | None] | None = None,
    required_check: dict | None = None,
    require_all_must_have: bool = False,
) -> dict | None:
    """Non-compensatory hurdle gate check flagging criterion/keyword gaps without auto-rejecting."""
    has_min = bool(min_scores and any(v is not None for v in min_scores))
    if not has_min and not require_all_must_have:
        return None
    failed = []
    if has_min and min_scores:
        for idx, minimum in enumerate(min_scores):
            if minimum is None:
                continue
            actual = scores[idx] if idx < len(scores) else None
            if actual is None or actual < minimum:
                failed.append({
                    "type": "criterion_minimum",
                    "parameter": PARAMETERS[idx],
                    "parameter_index": idx + 1,
                    "actual": actual,
                    "minimum": minimum,
                })
    if require_all_must_have and required_check:
        missing = required_check.get("missing_required") or []
        if missing:
            failed.append({
                "type": "required_keywords",
                "missing_terms": missing,
            })
    return {
        "passed": len(failed) == 0,
        "min_scores": min_scores,
        "require_all_must_have": bool(require_all_must_have),
        "failed_gates": failed,
        "note": "Hurdle gates highlight unmet minimum criteria for human review; they never auto-reject candidates.",
    }
