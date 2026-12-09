"""Lightweight SQLite persistence for job role presets, saved CV evaluations, and HR pipeline state."""
from __future__ import annotations
from contextlib import contextmanager
import copy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import uuid

from .scoring import weighted_score

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "cv_evaluator.db"
VALID_PIPELINE_STATUSES = ("new", "shortlisted", "interview", "hold", "rejected")

_INITIALIZED_PATHS: set[str] = set()


def _db_path() -> Path:
    override = os.environ.get("CV_EVALUATOR_DB_PATH", "").strip()
    return Path(override) if override else DEFAULT_DB_PATH


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def get_conn():
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    key = str(path.resolve())
    if key not in _INITIALIZED_PATHS:
        if str(path) != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL")
        _ensure_schema(conn)
        _INITIALIZED_PATHS.add(key)
    try:
        yield conn
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS job_roles (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            candidate_group TEXT NOT NULL,
            domain TEXT NOT NULL,
            job_description TEXT DEFAULT '',
            required_terms TEXT DEFAULT '',
            custom_matrix_json TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS evaluations (
            review_id TEXT PRIMARY KEY,
            role_id TEXT REFERENCES job_roles(id) ON DELETE SET NULL,
            filename TEXT NOT NULL,
            candidate_name TEXT,
            candidate_email TEXT,
            candidate_phone TEXT,
            candidate_group TEXT NOT NULL,
            domain TEXT NOT NULL,
            content_fingerprint TEXT,
            heuristic_scores_json TEXT NOT NULL,
            adjusted_scores_json TEXT,
            heuristic_overall REAL NOT NULL,
            effective_overall REAL NOT NULL,
            pipeline_status TEXT NOT NULL DEFAULT 'new',
            reviewer_notes TEXT DEFAULT '',
            rubric_version TEXT,
            ahp_weights_provisional INTEGER NOT NULL DEFAULT 1,
            result_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS reviewer_reviews (
            id TEXT PRIMARY KEY,
            review_id TEXT NOT NULL REFERENCES evaluations(review_id) ON DELETE CASCADE,
            reviewer_name TEXT NOT NULL,
            adjusted_scores_json TEXT NOT NULL,
            overall_score REAL NOT NULL,
            notes TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS audit_logs (
            id TEXT PRIMARY KEY,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            action TEXT NOT NULL,
            actor TEXT NOT NULL DEFAULT 'hr_reviewer',
            rubric_version TEXT,
            details_json TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(job_roles)").fetchall()}
    if "min_scores_json" not in cols:
        conn.execute("ALTER TABLE job_roles ADD COLUMN min_scores_json TEXT")
    conn.commit()


def init_db() -> None:
    with get_conn() as conn:
        _ensure_schema(conn)


def _row_to_role(row: sqlite3.Row) -> dict:
    min_scores_raw = row["min_scores_json"] if "min_scores_json" in row.keys() else None
    return {
        "id": row["id"],
        "title": row["title"],
        "group": row["candidate_group"],
        "domain": row["domain"],
        "job_description": row["job_description"] or "",
        "required_terms": row["required_terms"] or "",
        "custom_matrix": json.loads(row["custom_matrix_json"]) if row["custom_matrix_json"] else None,
        "min_scores": json.loads(min_scores_raw) if min_scores_raw else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def create_role(
    title: str,
    group: str,
    domain: str = "general",
    job_description: str = "",
    required_terms: str = "",
    custom_matrix: list[list[float]] | None = None,
    min_scores: list[int | None] | None = None,
    actor: str = "hr_reviewer",
) -> dict:
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("Role title is required.")
    now = _utc_now()
    role_id = str(uuid.uuid4())
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO job_roles (
                id, title, candidate_group, domain, job_description,
                required_terms, custom_matrix_json, min_scores_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                role_id,
                clean_title,
                group,
                domain,
                job_description or "",
                required_terms or "",
                json.dumps(custom_matrix) if custom_matrix is not None else None,
                json.dumps(min_scores) if min_scores is not None else None,
                now,
                now,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM job_roles WHERE id = ?", (role_id,)).fetchone()
    log_audit("role", role_id, "created", actor=actor, details={"title": clean_title, "group": group, "domain": domain})
    return _row_to_role(row)


def list_roles() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM job_roles ORDER BY updated_at DESC, title ASC").fetchall()
    return [_row_to_role(r) for r in rows]


def delete_role(role_id: str, actor: str = "hr_reviewer") -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM job_roles WHERE id = ?", (role_id,))
        conn.commit()
        deleted = cur.rowcount > 0
    if deleted:
        log_audit("role", role_id, "deleted", actor=actor)
    return deleted


def _row_to_evaluation_summary(row: sqlite3.Row) -> dict:
    heuristic_scores = json.loads(row["heuristic_scores_json"])
    adjusted_scores = json.loads(row["adjusted_scores_json"]) if row["adjusted_scores_json"] else None
    return {
        "review_id": row["review_id"],
        "role_id": row["role_id"],
        "role_title": row["role_title"] if "role_title" in row.keys() else None,
        "filename": row["filename"],
        "candidate_name": row["candidate_name"],
        "candidate_email": row["candidate_email"],
        "candidate_phone": row["candidate_phone"],
        "group": row["candidate_group"],
        "domain": row["domain"],
        "content_fingerprint": row["content_fingerprint"],
        "heuristic_scores": heuristic_scores,
        "adjusted_scores": adjusted_scores,
        "heuristic_overall": row["heuristic_overall"],
        "effective_overall": row["effective_overall"],
        "pipeline_status": row["pipeline_status"],
        "reviewer_notes": row["reviewer_notes"] or "",
        "rubric_version": row["rubric_version"],
        "ahp_weights_provisional": bool(row["ahp_weights_provisional"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def save_evaluation(result: dict, filename: str, role_id: str | None = None, actor: str = "hr_reviewer") -> dict:
    now = _utc_now()
    review_id = result["review_id"]
    meta = result.get("candidate_metadata") or {}
    domain = ((result.get("evidence") or {}).get("domain_profile") or {}).get("id", "general")
    overall = float(result["overall_ahp_score"])
    with get_conn() as conn:
        valid_role_id = None
        if role_id:
            role_row = conn.execute("SELECT id FROM job_roles WHERE id = ?", (role_id,)).fetchone()
            if not role_row:
                raise ValueError("Job role preset not found.")
            valid_role_id = role_row["id"]
        conn.execute(
            """
            INSERT INTO evaluations (
                review_id, role_id, filename, candidate_name, candidate_email, candidate_phone,
                candidate_group, domain, content_fingerprint, heuristic_scores_json, adjusted_scores_json,
                heuristic_overall, effective_overall, pipeline_status, reviewer_notes,
                rubric_version, ahp_weights_provisional, result_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, 'new', '', ?, ?, ?, ?, ?)
            """,
            (
                review_id,
                valid_role_id,
                filename,
                meta.get("name"),
                meta.get("email"),
                meta.get("phone"),
                result["group"],
                domain,
                result.get("content_fingerprint"),
                json.dumps(result["scores"]),
                overall,
                overall,
                result.get("rubric_version"),
                1 if result.get("ahp_weights_provisional", True) else 0,
                json.dumps(result),
                now,
                now,
            ),
        )
        conn.commit()
    log_audit(
        "evaluation",
        review_id,
        "created",
        actor=actor,
        rubric_version=result.get("rubric_version"),
        details={"filename": filename, "role_id": valid_role_id, "heuristic_overall": overall},
    )
    return get_evaluation(review_id)


def list_evaluations(
    role_id: str | None = None,
    status: str | None = None,
    q: str | None = None,
    limit: int = 200,
    blind: bool = False,
) -> list[dict]:
    clauses = []
    params: list = []
    if role_id:
        clauses.append("e.role_id = ?")
        params.append(role_id)
    if status:
        clauses.append("e.pipeline_status = ?")
        params.append(status)
    if q and q.strip():
        like = f"%{q.strip().lower()}%"
        if blind:
            clauses.append(
                "(LOWER(e.review_id) LIKE ? "
                "OR LOWER(e.domain) LIKE ? "
                "OR LOWER(e.candidate_group) LIKE ? "
                "OR LOWER(COALESCE(r.title, '')) LIKE ?)"
            )
            params.extend([like, like, like, like])
        else:
            clauses.append(
                "(LOWER(COALESCE(e.candidate_name, '')) LIKE ? "
                "OR LOWER(COALESCE(e.candidate_email, '')) LIKE ? "
                "OR LOWER(e.filename) LIKE ?)"
            )
            params.extend([like, like, like])
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"""
        SELECT e.*, r.title AS role_title
        FROM evaluations e
        LEFT JOIN job_roles r ON r.id = e.role_id
        {where}
        ORDER BY e.effective_overall DESC, e.updated_at DESC
        LIMIT ?
    """
    params.append(max(1, min(int(limit), 500)))
    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_row_to_evaluation_summary(r) for r in rows]


def get_evaluation(review_id: str) -> dict | None:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT e.*, r.title AS role_title
            FROM evaluations e
            LEFT JOIN job_roles r ON r.id = e.role_id
            WHERE e.review_id = ?
            """,
            (review_id,),
        ).fetchone()
    if not row:
        return None
    summary = _row_to_evaluation_summary(row)
    summary["result"] = json.loads(row["result_json"])
    return summary


def update_evaluation_review(
    review_id: str,
    adjusted_scores: list[int | None] | None = None,
    pipeline_status: str | None = None,
    reviewer_notes: str | None = None,
    clear_adjusted_scores: bool = False,
    actor: str = "hr_reviewer",
) -> dict | None:
    existing = get_evaluation(review_id)
    if not existing:
        return None
    weights = existing["result"]["weights"]

    new_adjusted = existing["adjusted_scores"]
    new_effective = existing["effective_overall"]
    if clear_adjusted_scores:
        new_adjusted = None
        new_effective = existing["heuristic_overall"]
    elif adjusted_scores is not None:
        new_effective = weighted_score(adjusted_scores, weights)
        new_adjusted = adjusted_scores

    new_status = existing["pipeline_status"]
    if pipeline_status is not None:
        if pipeline_status not in VALID_PIPELINE_STATUSES:
            raise ValueError(f"pipeline_status must be one of: {', '.join(VALID_PIPELINE_STATUSES)}")
        new_status = pipeline_status

    new_notes = existing["reviewer_notes"] if reviewer_notes is None else reviewer_notes
    now = _utc_now()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE evaluations
            SET adjusted_scores_json = ?,
                effective_overall = ?,
                pipeline_status = ?,
                reviewer_notes = ?,
                updated_at = ?
            WHERE review_id = ?
            """,
            (
                json.dumps(new_adjusted) if new_adjusted is not None else None,
                new_effective,
                new_status,
                new_notes,
                now,
                review_id,
            ),
        )
        conn.commit()
    log_audit(
        "evaluation",
        review_id,
        "updated",
        actor=actor,
        rubric_version=existing.get("rubric_version"),
        details={
            "pipeline_status": new_status,
            "effective_overall": new_effective,
            "adjusted_scores": new_adjusted,
        },
    )
    return get_evaluation(review_id)


def delete_evaluation(review_id: str, actor: str = "hr_reviewer") -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM evaluations WHERE review_id = ?", (review_id,))
        conn.commit()
        deleted = cur.rowcount > 0
    if deleted:
        log_audit("evaluation", review_id, "deleted", actor=actor)
    return deleted


def log_audit(
    entity_type: str,
    entity_id: str,
    action: str,
    actor: str = "hr_reviewer",
    rubric_version: str | None = None,
    details: dict | None = None,
) -> dict:
    entry_id = str(uuid.uuid4())
    now = _utc_now()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO audit_logs (id, entity_type, entity_id, action, actor, rubric_version, details_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                entry_id,
                entity_type,
                entity_id,
                action,
                (actor or "hr_reviewer").strip() or "hr_reviewer",
                rubric_version,
                json.dumps(details) if details is not None else None,
                now,
            ),
        )
        conn.commit()
    return {
        "id": entry_id,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "action": action,
        "actor": (actor or "hr_reviewer").strip() or "hr_reviewer",
        "rubric_version": rubric_version,
        "details": details,
        "created_at": now,
    }


def list_audit_logs(entity_id: str | None = None, limit: int = 100, blind: bool = False) -> list[dict]:
    lim = max(1, min(int(limit), 500))
    with get_conn() as conn:
        if entity_id:
            rows = conn.execute(
                "SELECT * FROM audit_logs WHERE entity_id = ? ORDER BY created_at DESC LIMIT ?",
                (entity_id, lim),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM audit_logs ORDER BY created_at DESC LIMIT ?",
                (lim,),
            ).fetchall()
    items = []
    for r in rows:
        details = json.loads(r["details_json"]) if r["details_json"] else None
        if blind and isinstance(details, dict) and "filename" in details:
            details = {**details, "filename": f"blind_cv_{str(r['entity_id'])[:6]}"}
        items.append({
            "id": r["id"],
            "entity_type": r["entity_type"],
            "entity_id": r["entity_id"],
            "action": r["action"],
            "actor": r["actor"],
            "rubric_version": r["rubric_version"],
            "details": details,
            "created_at": r["created_at"],
        })
    return items


def add_calibration_review(
    review_id: str,
    reviewer_name: str,
    adjusted_scores: list[int | None],
    notes: str = "",
    actor: str | None = None,
) -> dict | None:
    existing = get_evaluation(review_id)
    if not existing:
        return None
    clean_reviewer = (reviewer_name or "").strip()
    if not clean_reviewer:
        raise ValueError("reviewer_name is required.")
    weights = existing["result"]["weights"]
    overall = weighted_score(adjusted_scores, weights)
    entry_id = str(uuid.uuid4())
    now = _utc_now()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO reviewer_reviews (id, review_id, reviewer_name, adjusted_scores_json, overall_score, notes, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (entry_id, review_id, clean_reviewer, json.dumps(adjusted_scores), overall, notes or "", now),
        )
        conn.commit()
    log_audit(
        "calibration",
        review_id,
        "calibration_submitted",
        actor=(actor or clean_reviewer).strip() or clean_reviewer,
        rubric_version=existing.get("rubric_version"),
        details={"reviewer_name": clean_reviewer, "overall_score": overall, "adjusted_scores": adjusted_scores},
    )
    return get_calibration_summary(review_id)


def get_calibration_summary(review_id: str) -> dict | None:
    existing = get_evaluation(review_id)
    if not existing:
        return None
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM reviewer_reviews WHERE review_id = ? ORDER BY created_at ASC",
            (review_id,),
        ).fetchall()
    reviews = [
        {
            "id": r["id"],
            "reviewer_name": r["reviewer_name"],
            "adjusted_scores": json.loads(r["adjusted_scores_json"]),
            "overall_score": r["overall_score"],
            "notes": r["notes"] or "",
            "created_at": r["created_at"],
        }
        for r in rows
    ]
    param_spread = []
    for i in range(6):
        vals = [rev["adjusted_scores"][i] for rev in reviews if rev["adjusted_scores"][i] is not None]
        if vals:
            spread = max(vals) - min(vals)
            param_spread.append({
                "parameter_index": i + 1,
                "min": min(vals),
                "max": max(vals),
                "spread": spread,
                "high_disagreement": spread >= 2,
            })
        else:
            param_spread.append({"parameter_index": i + 1, "min": None, "max": None, "spread": 0, "high_disagreement": False})

    overalls = [rev["overall_score"] for rev in reviews]
    return {
        "review_id": review_id,
        "review_count": len(reviews),
        "reviews": reviews,
        "overall_min": min(overalls) if overalls else None,
        "overall_max": max(overalls) if overalls else None,
        "overall_spread": round(max(overalls) - min(overalls), 2) if overalls else 0.0,
        "overall_mean": round(sum(overalls) / len(overalls), 2) if overalls else None,
        "parameter_spread": param_spread,
    }


def apply_blind_redaction(record: dict) -> dict:
    """Return a deep copy with direct candidate PII and institution names redacted for blind review."""
    redacted = copy.deepcopy(record)
    rid = str(redacted.get("review_id") or "blind")[:6]
    alias = f"Candidate #{rid}"
    orig_name = redacted.get("candidate_name")
    orig_email = redacted.get("candidate_email")
    orig_phone = redacted.get("candidate_phone")
    result = redacted.get("result")
    orig_links = []
    if isinstance(result, dict) and isinstance(result.get("candidate_metadata"), dict):
        orig_links = list(result["candidate_metadata"].get("links") or [])

    redacted["candidate_name"] = alias
    redacted["candidate_email"] = None
    redacted["candidate_phone"] = None
    if "filename" in redacted:
        redacted["filename"] = f"blind_cv_{rid}"
    if redacted.get("reviewer_notes"):
        redacted["reviewer_notes"] = "[Redacted in blind review]"

    exact_secrets = [str(s).strip() for s in (orig_name, orig_email, orig_phone, *orig_links) if s and len(str(s).strip()) >= 3]
    name_parts = []
    if orig_name:
        name_parts = [
            part.strip(".,'\"")
            for part in re.split(r"\s+", str(orig_name))
            if len(part.strip(".,'\"")) >= 3
        ]

    def _scrub_text(val: str) -> str:
        out = val
        for secret in exact_secrets:
            out = re.sub(re.escape(secret), "[REDACTED]", out, flags=re.IGNORECASE)
        for part in name_parts:
            out = re.sub(r"(?<!\w)" + re.escape(part) + r"(?!\w)", "[REDACTED]", out, flags=re.IGNORECASE)
        return out

    def _redact_edu(edu_obj: dict | None) -> None:
        if isinstance(edu_obj, dict) and isinstance(edu_obj.get("institution"), dict):
            edu_obj["institution"]["institution_match"] = None
            edu_obj["institution_taxonomy_status"] = "redacted for blind review"

    if isinstance(result, dict):
        meta = result.get("candidate_metadata")
        if isinstance(meta, dict):
            meta["name"] = alias
            meta["email"] = None
            meta["phone"] = None
            meta["links"] = []
            meta["blind_redacted"] = True
        _redact_edu(result.get("education_taxonomy"))
        for p in result.get("parameter_details") or []:
            if isinstance(p.get("evidence_excerpts"), list):
                p["evidence_excerpts"] = [_scrub_text(x) for x in p["evidence_excerpts"]]
        ev = result.get("evidence") or {}
        if isinstance(ev, dict):
            _redact_edu(ev.get("education_taxonomy"))
            if isinstance(ev.get("achievement_sentences_detected"), list):
                ev["achievement_sentences_detected"] = [
                    _scrub_text(x) for x in ev["achievement_sentences_detected"] if isinstance(x, str)
                ]
            for row in ev.get("evidence_ledger") or []:
                if isinstance(row, dict) and isinstance(row.get("text"), str):
                    row["text"] = _scrub_text(row["text"])
            car = ev.get("car_bullet_quality")
            if isinstance(car, dict):
                for key in ("strong_examples", "weak_examples"):
                    if isinstance(car.get(key), list):
                        car[key] = [_scrub_text(x) for x in car[key] if isinstance(x, str)]
        if "project_links_detected" in result:
            result["project_links_detected"] = {"github_repos": [], "github_profiles": [], "live_urls": []}
        pv = result.get("project_verification")
        if isinstance(pv, dict):
            pv["github_repos"] = [
                {
                    "url": "[REDACTED]",
                    "full_name": f"repo_{idx + 1}",
                    "status": r.get("status"),
                    "verified": r.get("verified"),
                    "is_fork": r.get("is_fork"),
                    "languages": r.get("languages"),
                    "signals": r.get("signals"),
                    "author_match_hint": r.get("author_match_hint"),
                }
                for idx, r in enumerate(pv.get("github_repos") or [])
            ]
            pv["github_profiles"] = [
                {
                    "url": "[REDACTED]",
                    "owner": "[REDACTED]",
                    "status": p.get("status"),
                    "verified": p.get("verified"),
                    "public_repos": p.get("public_repos"),
                    "original_repos_sampled": p.get("original_repos_sampled"),
                    "languages": p.get("languages"),
                }
                for p in (pv.get("github_profiles") or [])
            ]
            pv["live_urls"] = [
                {"url": "[REDACTED]", "status": u.get("status"), "reachable": u.get("reachable"), "http_status": u.get("http_status")}
                for u in (pv.get("live_urls") or [])
            ]
            pv["blind_redacted"] = True
        sa = result.get("semantic_analysis")
        if isinstance(sa, dict):
            for crit in sa.get("criterion_alignment") or []:
                for ex in crit.get("top_semantic_excerpts") or []:
                    if isinstance(ex, dict) and isinstance(ex.get("text"), str):
                        ex["text"] = _scrub_text(ex["text"])
            jd_sem = sa.get("jd_semantic_match")
            if isinstance(jd_sem, dict):
                for ex in jd_sem.get("top_aligned_cv_excerpts") or []:
                    if isinstance(ex, dict) and isinstance(ex.get("text"), str):
                        ex["text"] = _scrub_text(ex["text"])
    redacted["blind_mode"] = True
    return redacted


def update_evaluation_verification(review_id: str, verification: dict, actor: str = "hr_reviewer") -> dict | None:
    existing = get_evaluation(review_id)
    if not existing:
        return None
    res = existing["result"]
    res["project_verification"] = verification
    now = _utc_now()
    with get_conn() as conn:
        conn.execute(
            "UPDATE evaluations SET result_json = ?, updated_at = ? WHERE review_id = ?",
            (json.dumps(res), now, review_id),
        )
        conn.commit()
    log_audit(
        "evaluation",
        review_id,
        "links_verified",
        actor=actor,
        rubric_version=existing.get("rubric_version"),
        details={
            "links_found_count": verification.get("links_found_count", 0),
            "verified_repo_count": verification.get("verified_repo_count", 0),
            "verification_score": verification.get("verification_score"),
        },
    )
    return get_evaluation(review_id)


def count_users() -> int:
    with get_conn() as conn:
        row = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()
    return int(row["cnt"]) if row else 0


def bootstrap_admin(username: str, password_hash: str) -> dict:
    clean_user = (username or "").strip().lower()
    if not clean_user or len(clean_user) < 2:
        raise ValueError("Username must be at least 2 characters.")
    now = _utc_now()
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()
        if row and int(row["cnt"]) > 0:
            raise FileExistsError("Initial admin already exists. Sign in instead.")
        conn.execute(
            "INSERT INTO users (username, password_hash, role, created_at) VALUES (?, ?, 'admin', ?)",
            (clean_user, password_hash, now),
        )
        conn.commit()
    log_audit("user", clean_user, "created", actor="bootstrap", details={"role": "admin"})
    return {"username": clean_user, "role": "admin", "created_at": now}


def create_user(username: str, password_hash: str, role: str, actor: str = "system") -> dict:
    clean_user = (username or "").strip().lower()
    if not clean_user or len(clean_user) < 2:
        raise ValueError("Username must be at least 2 characters.")
    if role not in ("admin", "recruiter", "hiring_manager"):
        raise ValueError("Invalid role.")
    now = _utc_now()
    with get_conn() as conn:
        existing = conn.execute("SELECT username FROM users WHERE username = ?", (clean_user,)).fetchone()
        if existing:
            raise ValueError("Username already exists.")
        conn.execute(
            "INSERT INTO users (username, password_hash, role, created_at) VALUES (?, ?, ?, ?)",
            (clean_user, password_hash, role, now),
        )
        conn.commit()
    log_audit("user", clean_user, "created", actor=actor, details={"role": role})
    return {"username": clean_user, "role": role, "created_at": now}


def get_user(username: str) -> dict | None:
    clean_user = (username or "").strip().lower()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (clean_user,)).fetchone()
    if not row:
        return None
    return {
        "username": row["username"],
        "password_hash": row["password_hash"],
        "role": row["role"],
        "created_at": row["created_at"],
    }


def list_users() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute("SELECT username, role, created_at FROM users ORDER BY created_at ASC").fetchall()
    return [{"username": r["username"], "role": r["role"], "created_at": r["created_at"]} for r in rows]


def redact_stored_pii(review_id: str, actor: str = "admin") -> dict | None:
    """Permanently scrub direct PII from a stored evaluation while preserving anonymized scores."""
    existing = get_evaluation(review_id)
    if not existing:
        return None
    redacted = apply_blind_redaction(existing)
    now = _utc_now()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE evaluations
            SET candidate_name = ?,
                candidate_email = NULL,
                candidate_phone = NULL,
                filename = ?,
                result_json = ?,
                updated_at = ?
            WHERE review_id = ?
            """,
            (
                redacted["candidate_name"],
                redacted["filename"],
                json.dumps(redacted["result"]),
                now,
                review_id,
            ),
        )
        conn.commit()
    log_audit("evaluation", review_id, "pii_redacted", actor=actor, rubric_version=existing.get("rubric_version"))
    return get_evaluation(review_id)


def purge_old_evaluations(older_than_days: int = 90, actor: str = "admin") -> dict:
    if older_than_days < 0:
        raise ValueError("older_than_days must be non-negative.")
    cutoff = (datetime.now(timezone.utc) - timedelta(days=int(older_than_days))).isoformat(timespec="seconds")
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM evaluations WHERE updated_at <= ?", (cutoff,))
        conn.commit()
        deleted_count = cur.rowcount
    log_audit("admin", "retention", "retention_purge", actor=actor, details={"older_than_days": older_than_days, "deleted_count": deleted_count})
    return {"deleted_count": deleted_count, "older_than_days": older_than_days, "cutoff": cutoff}
