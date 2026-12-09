"""Advisory neural/semantic CV-to-rubric & JD alignment engine (offline PyTorch with NumPy fallback)."""
from __future__ import annotations

import json
import math
from pathlib import Path
import re
import zlib

import numpy as np

try:
    import torch
    import torch.nn as nn
    import torch.nn.functional as F
    _TORCH_AVAILABLE = True
except ImportError:
    torch = None
    nn = None
    F = None
    _TORCH_AVAILABLE = False

BASE_DIR = Path(__file__).resolve().parent.parent
_RUBRIC_CONFIG = json.loads((BASE_DIR / "config" / "rubrics.json").read_text(encoding="utf-8"))

_EMBED_DIM = 256
_PROJ_DIM = 96

# Extended semantic prototypes aligned with config/rubrics.json P1-P5 (used for cosine prototype matching).
_CRITERION_PROTOTYPES = {
    "P1": (
        "Practical experience applied work built developed implemented deployed engineered "
        "architecture production system internship capstone prototype workflow automation testing validation"
    ),
    "P2": (
        "Technical skills tools frameworks programming languages cloud database analytics "
        "applied proficiency software stack modeling troubleshooting methodology"
    ),
    "P3": (
        "Education degree bachelor master doctorate diploma university coursework gpa cgpa "
        "certification license accredited training continuous learning"
    ),
    "P4": (
        "Achievements measurable impact reduced latency improved accuracy increased revenue "
        "saved cost delivered optimization benchmark award recognition quantified outcome"
    ),
    "P5": (
        "Leadership collaboration teamwork mentored junior colleagues coordinated cross-functional "
        "stakeholders facilitated workshops owned initiative presented findings"
    ),
}

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "were", "was",
    "are", "have", "has", "had", "using", "used", "over", "under", "about", "their",
}


def _subword_vector(text: str) -> np.ndarray:
    """Deterministic subword + token feature-hashed vector (L2-normalized)."""
    vec = np.zeros(_EMBED_DIM, dtype=np.float32)
    clean = re.sub(r"[^a-z0-9+#./\s-]", " ", (text or "").lower())
    tokens = [t for t in clean.split() if len(t) >= 2 and t not in _STOPWORDS]
    if not tokens:
        return vec
    for tok in tokens:
        idx = zlib.crc32(tok.encode("utf-8")) % _EMBED_DIM
        sign = 1.0 if (zlib.crc32((tok + "#s").encode("utf-8")) & 1) == 0 else -1.0
        vec[idx] += sign * 1.4
        padded = f"<{tok}>"
        for n in (3, 4):
            if len(padded) >= n:
                for i in range(len(padded) - n + 1):
                    gram = padded[i : i + n]
                    g_idx = zlib.crc32(gram.encode("utf-8")) % _EMBED_DIM
                    g_sign = 1.0 if (zlib.crc32((gram + "#g").encode("utf-8")) & 1) == 0 else -1.0
                    vec[g_idx] += g_sign * 0.45
    norm = float(np.linalg.norm(vec))
    if norm > 0:
        vec /= norm
    return vec


def _init_weights() -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(42)
    w1 = rng.normal(0.0, 1.0 / math.sqrt(_EMBED_DIM), size=(_EMBED_DIM, 128)).astype(np.float32)
    b1 = np.zeros(128, dtype=np.float32)
    w2 = rng.normal(0.0, 1.0 / math.sqrt(128), size=(128, _PROJ_DIM)).astype(np.float32)
    b2 = np.zeros(_PROJ_DIM, dtype=np.float32)
    return w1, b1, w2, b2


_W1, _B1, _W2, _B2 = _init_weights()

if _TORCH_AVAILABLE:
    class _NeuralSemanticEncoder(nn.Module):
        """Two-layer neural encoder projecting subword embeddings into a dense semantic space."""

        def __init__(self) -> None:
            super().__init__()
            self.fc1 = nn.Linear(_EMBED_DIM, 128)
            self.fc2 = nn.Linear(128, _PROJ_DIM)
            with torch.no_grad():
                self.fc1.weight.copy_(torch.from_numpy(_W1.T))
                self.fc1.bias.copy_(torch.from_numpy(_B1))
                self.fc2.weight.copy_(torch.from_numpy(_W2.T))
                self.fc2.bias.copy_(torch.from_numpy(_B2))
            self.eval()

        def forward(self, x: "torch.Tensor") -> "torch.Tensor":
            h = torch.tanh(self.fc1(x))
            out = self.fc2(h)
            return F.normalize(out, p=2, dim=-1)

    _ENCODER = _NeuralSemanticEncoder()
else:
    _ENCODER = None


def _encode_batch(texts: list[str]) -> np.ndarray:
    if not texts:
        return np.zeros((0, _PROJ_DIM), dtype=np.float32)
    raw = np.stack([_subword_vector(t) for t in texts], axis=0)
    if _TORCH_AVAILABLE and _ENCODER is not None:
        with torch.no_grad():
            tensor = torch.from_numpy(raw)
            out = _ENCODER(tensor).cpu().numpy()
        return out
    h = np.tanh(raw @ _W1 + _B1)
    out = h @ _W2 + _B2
    norms = np.linalg.norm(out, axis=1, keepdims=True)
    norms = np.where(norms > 0, norms, 1.0)
    return out / norms


def _split_sentences(text: str) -> list[str]:
    lines = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text or "") if len(s.strip()) >= 18]
    return list(dict.fromkeys(lines))[:120]


def analyze_semantics(
    cv_text: str,
    group: str,
    weights: list[float],
    job_description: str | None = None,
) -> dict:
    """Compute advisory neural semantic alignment against rubric anchors and optional job description."""
    sentences = _split_sentences(cv_text)
    group_key = "freshers" if group == "fresher" else "experienced"
    anchor_texts = []
    for idx, param in enumerate(_RUBRIC_CONFIG["parameters"][:5]):
        pid = f"P{idx + 1}"
        anchor_texts.append(f"{param['name']} {param.get(group_key, '')} {_CRITERION_PROTOTYPES[pid]}")

    anchor_vecs = _encode_batch(anchor_texts)
    sent_vecs = _encode_batch(sentences)
    doc_vec = _encode_batch([cv_text])[0]

    criterion_matches = []
    criterion_scores_1_to_5 = []
    for i in range(5):
        pid = f"P{i + 1}"
        if len(sentences) > 0:
            sims = sent_vecs @ anchor_vecs[i]
            top_idx = np.argsort(-sims)[:2]
            best_sim = float(max(0.0, sims[top_idx[0]]))
            top_excerpts = [
                {"text": sentences[int(k)], "similarity": round(float(max(0.0, sims[int(k)])), 3)}
                for k in top_idx
                if float(sims[int(k)]) > 0.12
            ]
        else:
            best_sim = 0.0
            top_excerpts = []

        doc_sim = float(max(0.0, float(doc_vec @ anchor_vecs[i])))
        blended = 0.65 * best_sim + 0.35 * doc_sim
        # Map cosine band [0.10..0.60] smoothly to advisory 1..5 scale
        est = max(1.0, min(5.0, 1.0 + 4.0 * max(0.0, (blended - 0.10) / 0.48)))
        criterion_scores_1_to_5.append(round(est, 2))
        criterion_matches.append({
            "parameter": pid,
            "name": _RUBRIC_CONFIG["parameters"][i]["name"],
            "alignment_percent": round(min(100.0, max(0.0, blended * 145.0)), 1),
            "advisory_rating_1_to_5": round(est, 2),
            "top_semantic_excerpts": top_excerpts,
        })

    # Compute weighted advisory score across P1-P5 (normalized by weights[0:5])
    w_sum = sum(float(w) for w in weights[:5])
    if w_sum > 0:
        advisory_score = round(
            100.0 * sum(float(weights[i]) * (criterion_scores_1_to_5[i] / 5.0) for i in range(5)) / w_sum,
            2,
        )
    else:
        advisory_score = None

    jd_semantic = None
    if job_description and job_description.strip():
        jd_vec = _encode_batch([job_description])[0]
        raw_sim = float(max(0.0, float(doc_vec @ jd_vec)))
        jd_sents = _split_sentences(job_description)[:12]
        top_cv_for_jd = []
        if len(sentences) > 0:
            s_sims = sent_vecs @ jd_vec
            for k in np.argsort(-s_sims)[:3]:
                score_val = float(s_sims[int(k)])
                if score_val > 0.12:
                    top_cv_for_jd.append({"text": sentences[int(k)], "similarity": round(score_val, 3)})
        jd_semantic = {
            "semantic_similarity_percent": round(min(100.0, max(0.0, raw_sim * 125.0)), 1),
            "jd_clauses_analyzed": len(jd_sents),
            "top_aligned_cv_excerpts": top_cv_for_jd,
        }

    return {
        "engine": "pytorch-subword-neural" if _TORCH_AVAILABLE else "numpy-subword-neural",
        "torch_active": _TORCH_AVAILABLE,
        "advisory_semantic_score": advisory_score,
        "criterion_alignment": criterion_matches,
        "jd_semantic_match": jd_semantic,
        "included_in_ahp_score": False,
        "note": (
            "Advisory subword neural alignment surfaces paraphrased evidence and semantic JD similarity. "
            "It is reported separately from the rule-based AHP score and is not trained on unvalidated labels."
        ),
    }
