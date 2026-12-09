from contextlib import asynccontextmanager
from importlib.util import find_spec
from pathlib import Path, PurePosixPath
import io
import uuid
import json
import zipfile
from fastapi import Depends, FastAPI, UploadFile, File, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from pypdf import PdfReader
from docx import Document
from starlette.concurrency import run_in_threadpool

from .ahp import PARAMETERS, SEED_MATRICES, calculate_ahp, calculate_topsis_score, evaluate_hurdles, parse_min_scores
from .auth import (
    SESSION_COOKIE_NAME,
    VALID_USER_ROLES,
    auth_enabled,
    cookie_secure,
    create_session_token,
    extract_request_user,
    hash_password,
    require_role,
    verify_password,
)
from .db import (
    VALID_PIPELINE_STATUSES,
    add_calibration_review,
    apply_blind_redaction,
    bootstrap_admin,
    count_users,
    create_role,
    create_user,
    delete_evaluation,
    delete_role,
    get_calibration_summary,
    get_evaluation,
    get_user,
    init_db,
    list_audit_logs,
    list_evaluations,
    list_roles,
    list_users,
    purge_old_evaluations,
    redact_stored_pii,
    save_evaluation,
    update_evaluation_review,
    update_evaluation_verification,
)
from .scoring import DOMAIN_CONFIG, RUBRIC_CONFIG, extract_features, job_description_overlap, required_criteria_check, weighted_score
from .semantic import analyze_semantics, _TORCH_AVAILABLE as SEMANTIC_TORCH_AVAILABLE
from .taxonomy import recommend_departments
from .verifier import extract_project_links, verify_project_links

BASE_DIR = Path(__file__).resolve().parent.parent
ALLOWED_EXTENSIONS = (".pdf", ".docx", ".txt", ".text")
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_ZIP_BYTES = 50 * 1024 * 1024
MAX_ZIP_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
MAX_ZIP_ENTRIES = 100
MIN_EXTRACTED_CHARS = 200

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    init_db()
    yield

app = FastAPI(title="Domain-Independent CV Evaluator", version="1.0.0",
              description="AHP-weighted HR CV evidence evaluator with transparent heuristics, SQLite workspace, and auditability.",
              lifespan=_lifespan)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

def ocr_available() -> bool:
    return find_spec("pytesseract") is not None and (
        find_spec("fitz") is not None or find_spec("pdf2image") is not None
    )

def try_ocr_pdf(data: bytes) -> str:
    """Optional OCR fallback for scanned PDFs when pytesseract + fitz/pdf2image are installed."""
    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        return ""
    try:
        import fitz  # PyMuPDF
        doc = fitz.open(stream=data, filetype="pdf")
        pages_text = []
        for page in doc:
            pix = page.get_pixmap(dpi=200)
            img = Image.open(io.BytesIO(pix.tobytes("png")))
            pages_text.append(pytesseract.image_to_string(img) or "")
        return "\n".join(pages_text)
    except ImportError:
        pass
    except Exception:
        return ""
    try:
        from pdf2image import convert_from_bytes
        images = convert_from_bytes(data, dpi=200)
        return "\n".join(pytesseract.image_to_string(img) or "" for img in images)
    except Exception:
        return ""

def read_cv(filename, data):
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError("Unsupported file type. Upload PDF, DOCX, or TXT.")
    try:
        if ext == ".pdf":
            reader = PdfReader(io.BytesIO(data))
            return "\n".join(page.extract_text() or "" for page in reader.pages)
        if ext == ".docx":
            doc = Document(io.BytesIO(data))
            parts = [p.text for p in doc.paragraphs]
            for table in doc.tables:
                for row in table.rows:
                    parts.append(" | ".join(cell.text for cell in row.cells))
            return "\n".join(parts)
        return data.decode("utf-8", errors="replace")
    except Exception as exc:
        raise ValueError(f"Could not extract CV text: {exc}") from exc

def weights_for(group):
    return calculate_ahp(SEED_MATRICES[group])

def _validate_group_and_domain(group: str, domain: str):
    if group not in ("fresher", "experienced"):
        raise HTTPException(400, "group must be fresher or experienced")
    if domain not in DOMAIN_CONFIG["profiles"]:
        raise HTTPException(400, f"Unknown domain profile. Choose one of: {', '.join(DOMAIN_CONFIG['profiles'])}")

def _resolve_ahp(group: str, custom_matrix: str | None) -> tuple[dict, bool]:
    if not custom_matrix:
        return weights_for(group), False
    try:
        matrix = json.loads(custom_matrix)
        return calculate_ahp(matrix), True
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(400, f"Invalid custom AHP matrix: {exc}")

def _evaluate_cv_bytes(
    filename: str,
    data: bytes,
    group: str,
    domain: str,
    ahp: dict,
    custom_weights_used: bool,
    job_description: str | None = None,
    required_terms: str | None = None,
    verify_links: bool = False,
    use_semantic: bool = True,
    min_scores: list[int | None] | None = None,
    require_all_must_have: bool = False,
) -> dict:
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(400, "Unsupported file type. Upload PDF, DOCX, or TXT.")
    if not data:
        raise HTTPException(400, "The uploaded file is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File is larger than 15 MB. Please upload a smaller CV.")
    try:
        text = read_cv(filename, data)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    ocr_used = False
    if len(text.strip()) < MIN_EXTRACTED_CHARS and ext == ".pdf":
        ocr_text = try_ocr_pdf(data)
        if len(ocr_text.strip()) >= MIN_EXTRACTED_CHARS:
            text = ocr_text
            ocr_used = True
    if len(text.strip()) < MIN_EXTRACTED_CHARS:
        ocr_hint = "" if ocr_available() else " Optional OCR engine (pytesseract + PyMuPDF/pdf2image) is not installed."
        raise HTTPException(422, f"Too little text was extracted to score this CV reliably. The file may be scanned or extraction may have failed.{ocr_hint} Try a text-based PDF/DOCX/TXT or review it manually.")
    result = extract_features(text, group, domain)
    result["ocr_used"] = ocr_used
    if ocr_used:
        result["warnings"].insert(0, "OCR fallback was used on this PDF; verify extracted text for character recognition errors.")
    result["review_id"] = str(uuid.uuid4())
    result["custom_weights_used"] = custom_weights_used
    result["education_taxonomy"] = result["evidence"]["education_taxonomy"]
    result["department_persona"] = recommend_departments(text)
    result["job_description_overlap"] = job_description_overlap(text, job_description)
    result["required_criteria_check"] = required_criteria_check(text, required_terms)
    result["project_links_detected"] = extract_project_links(text)
    result["semantic_analysis"] = (
        analyze_semantics(text, group, ahp["weights"], job_description) if use_semantic else None
    )
    if verify_links:
        meta = result.get("candidate_metadata") or {}
        result["project_verification"] = verify_project_links(
            text,
            claimed_skills=(result.get("evidence") or {}).get("skills_detected"),
            candidate_name=meta.get("name"),
            candidate_email=meta.get("email"),
        )
    else:
        result["project_verification"] = None
    result["group"] = group
    result["weights"] = ahp["weights"]
    result["weights_percent"] = ahp["weights_percent"]
    result["ahp_consistency_ratio"] = ahp["consistency_ratio"]
    result["ahp_consistency_acceptable"] = ahp["consistency_acceptable"]
    result["ahp_weights_provisional"] = not custom_weights_used
    result["score_interpretation"] = "Weighted CV-evidence score, not a probability of hiring or a verified measure of candidate ability."
    result["overall_ahp_score"] = weighted_score(result["scores"], result["weights"])
    result["topsis_score"] = calculate_topsis_score(result["scores"], result["weights"])
    result["hurdle_check"] = evaluate_hurdles(
        result["scores"],
        min_scores=min_scores,
        required_check=result["required_criteria_check"],
        require_all_must_have=require_all_must_have,
    )
    result["weighted_contributions"] = [round(100 * float(w) * float(r) / 5, 2) for r, w in zip(result["scores"], result["weights"])]
    result["ahp_lambda_max"] = ahp["lambda_max"]
    result["ahp_consistency_index"] = ahp["consistency_index"]
    result["ahp_random_index"] = ahp["random_index"]
    result["applied_weights_note"] = "AHP weights encode criterion importance; 1–5 ratings encode CV evidence. They are not interchangeable."
    result["parameters"] = PARAMETERS
    return result

@app.get("/", response_class=HTMLResponse)
def home():
    return (BASE_DIR / "static" / "index.html").read_text(encoding="utf-8")

@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "app_version": app.version,
        "rubric_version": RUBRIC_CONFIG["version"],
        "domain_profiles_version": DOMAIN_CONFIG["version"],
        "auth_enabled": auth_enabled(),
        "ocr_available": ocr_available(),
        "semantic_engine": "pytorch-subword-neural" if SEMANTIC_TORCH_AVAILABLE else "numpy-subword-neural",
        "database_ready": True,
        "notice": "Decision-support tool; review scores manually.",
    }

class AuthCredentialsRequest(BaseModel):
    username: str
    password: str

class CreateUserRequest(BaseModel):
    username: str
    password: str
    role: str = "recruiter"

@app.get("/api/auth/status")
def api_auth_status(request: Request):
    user = extract_request_user(request) if auth_enabled() else {"username": "local_reviewer", "role": "admin"}
    return {
        "auth_enabled": auth_enabled(),
        "has_users": count_users() > 0,
        "user": user,
    }

@app.post("/api/auth/bootstrap")
def api_auth_bootstrap(req: AuthCredentialsRequest, request: Request, response: Response):
    try:
        pw_hash = hash_password(req.password)
        user = bootstrap_admin(req.username, pw_hash)
    except FileExistsError as exc:
        raise HTTPException(409, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    token = create_session_token(user["username"], user["role"])
    response.set_cookie(SESSION_COOKIE_NAME, token, httponly=True, samesite="lax", secure=cookie_secure(request))
    return {"user": user, "token": token}

@app.post("/api/auth/login")
def api_auth_login(req: AuthCredentialsRequest, request: Request, response: Response):
    user = get_user(req.username)
    if not user or not verify_password(req.password, user["password_hash"]):
        raise HTTPException(401, "Invalid username or password.")
    token = create_session_token(user["username"], user["role"])
    response.set_cookie(SESSION_COOKIE_NAME, token, httponly=True, samesite="lax", secure=cookie_secure(request))
    return {"user": {"username": user["username"], "role": user["role"]}, "token": token}

@app.post("/api/auth/logout")
def api_auth_logout(response: Response):
    response.delete_cookie(SESSION_COOKIE_NAME)
    return {"logged_out": True}

@app.get("/api/users")
def api_list_users(_user: dict = Depends(require_role(("admin",)))):
    return {"users": list_users()}

@app.post("/api/users")
def api_create_user(req: CreateUserRequest, current: dict = Depends(require_role(("admin",)))):
    if req.role not in VALID_USER_ROLES:
        raise HTTPException(400, f"role must be one of: {', '.join(VALID_USER_ROLES)}")
    try:
        pw_hash = hash_password(req.password)
        return create_user(req.username, pw_hash, req.role, actor=current["username"])
    except ValueError as exc:
        raise HTTPException(400, str(exc))

@app.get("/api/weights/{group}")
def get_weights(group: str):
    if group not in ("fresher", "experienced"):
        raise HTTPException(400, "group must be fresher or experienced")
    result = weights_for(group)
    result["parameters"] = PARAMETERS
    result["provisional_matrix"] = SEED_MATRICES[group].tolist()
    result["provisional"] = True
    return result

class AHPRequest(BaseModel):
    group: str
    matrix: list[list[float]]

@app.post("/api/ahp/weights")
def calculate_custom_weights(req: AHPRequest):
    if req.group not in ("fresher", "experienced"):
        raise HTTPException(400, "group must be fresher or experienced")
    try:
        result = calculate_ahp(req.matrix)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    result["group"] = req.group
    result["parameters"] = PARAMETERS
    result["provisional"] = False
    return result

async def _read_upload_bounded(file: UploadFile, max_bytes: int, label: str = "File") -> bytes:
    chunks = []
    total = 0
    while True:
        chunk = await file.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            mb = max_bytes // (1024 * 1024)
            raise HTTPException(413, f"{label} is larger than {mb} MB. Please upload a smaller CV.")
        chunks.append(chunk)
    return b"".join(chunks)


@app.post("/api/evaluate")
async def evaluate_cv(
    file: UploadFile = File(...),
    group: str = Form(...),
    custom_matrix: str | None = Form(None),
    domain: str = Form("general"),
    job_description: str | None = Form(None),
    required_terms: str | None = Form(None),
    role_id: str | None = Form(None),
    min_scores: str | None = Form(None),
    require_all_must_have: bool = Form(False),
    verify_links: bool = Form(False),
    use_semantic: bool = Form(True),
    save: bool = Form(True),
    current_user: dict = Depends(require_role(("admin", "recruiter"))),
):
    _validate_group_and_domain(group, domain)
    ahp, custom_weights_used = _resolve_ahp(group, custom_matrix)
    try:
        parsed_min_scores = parse_min_scores(min_scores)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(400, f"Invalid min_scores: {exc}")
    data = await _read_upload_bounded(file, MAX_UPLOAD_BYTES, "File")
    filename = file.filename or ""
    result = await run_in_threadpool(
        _evaluate_cv_bytes,
        filename,
        data,
        group,
        domain,
        ahp,
        custom_weights_used,
        job_description,
        required_terms,
        verify_links,
        use_semantic,
        parsed_min_scores,
        require_all_must_have,
    )
    if save:
        try:
            saved = await run_in_threadpool(save_evaluation, result, filename or "uploaded_cv", role_id, current_user["username"])
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        result["saved"] = True
        result["role_id"] = saved["role_id"]
        result["pipeline_status"] = saved["pipeline_status"]
    else:
        result["saved"] = False
    return result

def _expand_zip_archive(zip_name: str, data: bytes) -> tuple[list[tuple[str, bytes]], list[dict], list[dict]]:
    """Safely expand a ZIP archive into CV (filename, bytes), skipped entries, and entry errors."""
    if not data:
        return [], [], [{"filename": zip_name, "status": "error", "error": "The uploaded ZIP archive is empty."}]
    if len(data) > MAX_ZIP_BYTES:
        return [], [], [{"filename": zip_name, "status": "error", "error": "ZIP archive exceeds 50 MB."}]
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return [], [], [{"filename": zip_name, "status": "error", "error": "Invalid or corrupted ZIP archive."}]

    candidates: list[tuple[str, bytes]] = []
    skipped: list[dict] = []
    errors: list[dict] = []
    total_uncompressed = 0

    with zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            posix = PurePosixPath(info.filename.replace("\\", "/"))
            parts = [p for p in posix.parts if p not in ("", ".", "..")]
            if not parts:
                continue
            if any(p == "__MACOSX" or p.startswith(".") for p in parts):
                skipped.append({"filename": f"{zip_name}:{posix.as_posix()}", "reason": "Hidden or system metadata file"})
                continue
            rel_name = "/".join(parts)
            display_name = f"{zip_name}/{rel_name}"
            if posix.suffix.lower() not in ALLOWED_EXTENSIONS:
                skipped.append({"filename": display_name, "reason": "Unsupported file type (skipped non-CV file)"})
                continue
            if len(candidates) >= MAX_ZIP_ENTRIES:
                errors.append({"filename": display_name, "status": "error", "error": f"ZIP archive exceeds maximum {MAX_ZIP_ENTRIES} CV entries."})
                break
            if info.file_size > MAX_UPLOAD_BYTES:
                errors.append({"filename": display_name, "status": "error", "error": "File is larger than 15 MB."})
                continue
            with zf.open(info, "r") as stream:
                entry_bytes = stream.read(MAX_UPLOAD_BYTES + 1)
            if len(entry_bytes) > MAX_UPLOAD_BYTES:
                errors.append({"filename": display_name, "status": "error", "error": "File is larger than 15 MB."})
                continue
            total_uncompressed += len(entry_bytes)
            if total_uncompressed > MAX_ZIP_UNCOMPRESSED_BYTES:
                errors.append({"filename": display_name, "status": "error", "error": "Uncompressed ZIP contents exceed 100 MB safety limit."})
                break
            candidates.append((display_name, entry_bytes))

    return candidates, skipped, errors

@app.post("/api/evaluate/batch")
async def evaluate_batch(
    files: list[UploadFile] = File(...),
    group: str = Form(...),
    custom_matrix: str | None = Form(None),
    domain: str = Form("general"),
    job_description: str | None = Form(None),
    required_terms: str | None = Form(None),
    role_id: str | None = Form(None),
    min_scores: str | None = Form(None),
    require_all_must_have: bool = Form(False),
    verify_links: bool = Form(False),
    use_semantic: bool = Form(True),
    save: bool = Form(True),
    current_user: dict = Depends(require_role(("admin", "recruiter"))),
):
    """Evaluate multiple CVs (or ZIP archives of CVs) independently and return a comparison-ready summary."""
    _validate_group_and_domain(group, domain)
    if not files:
        raise HTTPException(400, "Upload at least one CV.")
    if len(files) > 30:
        raise HTTPException(413, "Upload up to 30 files per batch request.")
    ahp, custom_weights_used = _resolve_ahp(group, custom_matrix)
    try:
        parsed_min_scores = parse_min_scores(min_scores)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(400, f"Invalid min_scores: {exc}")

    work_items: list[tuple[str, bytes]] = []
    skipped_files: list[dict] = []
    results: list[dict] = []

    for file in files:
        filename = file.filename or "unnamed"
        is_zip = Path(filename).suffix.lower() == ".zip"
        limit = MAX_ZIP_BYTES if is_zip else MAX_UPLOAD_BYTES
        try:
            data = await _read_upload_bounded(file, limit, "ZIP archive" if is_zip else "File")
        except HTTPException as exc:
            results.append({"filename": filename, "status": "error", "error": exc.detail})
            continue
        if is_zip:
            zip_candidates, zip_skipped, zip_errors = await run_in_threadpool(_expand_zip_archive, filename, data)
            work_items.extend(zip_candidates)
            skipped_files.extend(zip_skipped)
            results.extend(zip_errors)
        else:
            work_items.append((filename, data))

    seen_fingerprints: dict[str, str] = {}
    duplicate_groups: dict[str, list[str]] = {}

    for filename, data in work_items:
        item = {"filename": filename, "status": "error", "error": None}
        try:
            result = await run_in_threadpool(
                _evaluate_cv_bytes,
                filename,
                data,
                group,
                domain,
                ahp,
                custom_weights_used,
                job_description,
                required_terms,
                verify_links,
                use_semantic,
                parsed_min_scores,
                require_all_must_have,
            )
            meta = result.get("candidate_metadata") or {}
            if save:
                saved = await run_in_threadpool(save_evaluation, result, filename, role_id, current_user["username"])
                result["saved"] = True
                result["role_id"] = saved["role_id"]
                result["pipeline_status"] = saved["pipeline_status"]
            else:
                result["saved"] = False
            fp = result.get("content_fingerprint")
            duplicate_of = None
            if fp:
                if fp in seen_fingerprints:
                    duplicate_of = seen_fingerprints[fp]
                    duplicate_groups.setdefault(fp, [duplicate_of]).append(filename)
                else:
                    seen_fingerprints[fp] = filename
            item.update({
                "status": "success",
                "review_id": result["review_id"],
                "candidate_name": meta.get("name"),
                "candidate_email": meta.get("email"),
                "candidate_phone": meta.get("phone"),
                "pipeline_status": result.get("pipeline_status", "new"),
                "content_fingerprint": fp,
                "duplicate_warning": duplicate_of is not None,
                "duplicate_of": duplicate_of,
                "result": result,
                "score": result["overall_ahp_score"],
                "topsis_score": result["topsis_score"],
                "hurdle_passed": (result["hurdle_check"] or {}).get("passed", True),
                "ratings": result.get("scores"),
                "persona": result["department_persona"].get("suggestions", []),
            })
        except HTTPException as exc:
            item["error"] = exc.detail
        except Exception as exc:
            item["error"] = f"Evaluation error: {exc}"
        results.append(item)
    successful = [x for x in results if x["status"] == "success"]
    ranked = sorted(successful, key=lambda x: (x.get("hurdle_passed", True), x["score"]), reverse=True)
    return {
        "group": group,
        "count": len(results),
        "successful": len(successful),
        "failed": len(results) - len(successful),
        "skipped_count": len(skipped_files),
        "skipped_files": skipped_files,
        "duplicate_count": sum(1 for x in successful if x.get("duplicate_warning")),
        "duplicate_groups": list(duplicate_groups.values()),
        "results": results,
        "ranking": [
            {
                "rank": i + 1,
                "filename": x["filename"],
                "candidate_name": x.get("candidate_name"),
                "candidate_email": x.get("candidate_email"),
                "duplicate_warning": x.get("duplicate_warning", False),
                "duplicate_of": x.get("duplicate_of"),
                "score": x["score"],
                "topsis_score": x.get("topsis_score"),
                "hurdle_passed": x.get("hurdle_passed", True),
                "ratings": x["ratings"],
            }
            for i, x in enumerate(ranked)
        ],
        "note": "Scores rank extracted CV evidence under the selected common rubric; they are not hiring recommendations. Compare like candidate groups and manually review evidence.",
    }


@app.get("/api/config/rubrics")
def get_rubrics():
    return RUBRIC_CONFIG

@app.get("/api/config/domains")
def get_domain_profiles():
    return DOMAIN_CONFIG


class RoleCreateRequest(BaseModel):
    title: str
    group: str
    domain: str = "general"
    job_description: str = ""
    required_terms: str = ""
    custom_matrix: list[list[float]] | None = None
    min_scores: list[int | None] | None = None
    actor: str = "hr_reviewer"


@app.get("/api/roles")
def api_list_roles(_user: dict = Depends(require_role(("admin", "recruiter", "hiring_manager")))):
    return {"roles": list_roles()}


@app.post("/api/roles")
def api_create_role(req: RoleCreateRequest, current: dict = Depends(require_role(("admin", "recruiter")))):
    _validate_group_and_domain(req.group, req.domain)
    if req.custom_matrix is not None:
        try:
            calculate_ahp(req.custom_matrix)
        except ValueError as exc:
            raise HTTPException(400, f"Invalid custom AHP matrix: {exc}")
    try:
        parsed_min = parse_min_scores(req.min_scores)
    except ValueError as exc:
        raise HTTPException(400, f"Invalid min_scores: {exc}")
    actor = current["username"] if current.get("auth_enabled") else req.actor
    try:
        role = create_role(
            title=req.title,
            group=req.group,
            domain=req.domain,
            job_description=req.job_description,
            required_terms=req.required_terms,
            custom_matrix=req.custom_matrix,
            min_scores=parsed_min,
            actor=actor,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return role


@app.delete("/api/roles/{role_id}")
def api_delete_role(role_id: str, current: dict = Depends(require_role(("admin", "recruiter")))):
    if not delete_role(role_id, actor=current["username"]):
        raise HTTPException(404, "Job role preset not found.")
    return {"deleted": True, "role_id": role_id}


class EvaluationUpdateRequest(BaseModel):
    adjusted_scores: list[int | None] | None = None
    clear_adjusted_scores: bool = False
    pipeline_status: str | None = None
    reviewer_notes: str | None = None
    actor: str = "hr_reviewer"


@app.get("/api/evaluations")
def api_list_evaluations(
    role_id: str | None = None,
    status: str | None = None,
    q: str | None = None,
    blind: bool = False,
    limit: int = 200,
    _user: dict = Depends(require_role(("admin", "recruiter", "hiring_manager"))),
):
    if status and status not in VALID_PIPELINE_STATUSES:
        raise HTTPException(400, f"status must be one of: {', '.join(VALID_PIPELINE_STATUSES)}")
    items = list_evaluations(role_id=role_id, status=status, q=q, limit=limit, blind=blind)
    if blind:
        items = [apply_blind_redaction(x) for x in items]
    return {"count": len(items), "blind_mode": blind, "evaluations": items}


@app.get("/api/evaluations/{review_id}")
def api_get_evaluation(
    review_id: str,
    blind: bool = False,
    _user: dict = Depends(require_role(("admin", "recruiter", "hiring_manager"))),
):
    item = get_evaluation(review_id)
    if not item:
        raise HTTPException(404, "Evaluation not found.")
    return apply_blind_redaction(item) if blind else item


@app.patch("/api/evaluations/{review_id}")
def api_update_evaluation(
    review_id: str,
    req: EvaluationUpdateRequest,
    current: dict = Depends(require_role(("admin", "recruiter", "hiring_manager"))),
):
    actor = current["username"] if current.get("auth_enabled") else req.actor
    try:
        updated = update_evaluation_review(
            review_id=review_id,
            adjusted_scores=req.adjusted_scores,
            pipeline_status=req.pipeline_status,
            reviewer_notes=req.reviewer_notes,
            clear_adjusted_scores=req.clear_adjusted_scores,
            actor=actor,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not updated:
        raise HTTPException(404, "Evaluation not found.")
    return updated


@app.delete("/api/evaluations/{review_id}")
def api_delete_evaluation(review_id: str, current: dict = Depends(require_role(("admin", "recruiter")))):
    if not delete_evaluation(review_id, actor=current["username"]):
        raise HTTPException(404, "Evaluation not found.")
    return {"deleted": True, "review_id": review_id}


class CalibrationReviewRequest(BaseModel):
    reviewer_name: str
    adjusted_scores: list[int | None]
    notes: str = ""


@app.post("/api/evaluations/{review_id}/reviews")
def api_add_calibration_review(
    review_id: str,
    req: CalibrationReviewRequest,
    current: dict = Depends(require_role(("admin", "recruiter", "hiring_manager"))),
):
    try:
        summary = add_calibration_review(
            review_id=review_id,
            reviewer_name=req.reviewer_name,
            adjusted_scores=req.adjusted_scores,
            notes=req.notes,
            actor=current["username"] if current.get("auth_enabled") else None,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not summary:
        raise HTTPException(404, "Evaluation not found.")
    return summary


@app.get("/api/evaluations/{review_id}/reviews")
def api_get_calibration_reviews(
    review_id: str,
    _user: dict = Depends(require_role(("admin", "recruiter", "hiring_manager"))),
):
    summary = get_calibration_summary(review_id)
    if not summary:
        raise HTTPException(404, "Evaluation not found.")
    return summary


@app.post("/api/evaluations/{review_id}/verify-links")
async def api_verify_evaluation_links(
    review_id: str,
    blind: bool = False,
    current: dict = Depends(require_role(("admin", "recruiter", "hiring_manager"))),
):
    existing = await run_in_threadpool(get_evaluation, review_id)
    if not existing:
        raise HTTPException(404, "Evaluation not found.")
    res = existing["result"]
    links_obj = res.get("project_links_detected") or {}
    raw_urls = [
        *(r.get("url", "") for r in links_obj.get("github_repos") or []),
        *(p.get("url", "") for p in links_obj.get("github_profiles") or []),
        *(links_obj.get("live_urls") or []),
        *((res.get("candidate_metadata") or {}).get("links") or []),
    ]
    link_text = "\n".join(u for u in raw_urls if u)
    meta = res.get("candidate_metadata") or {}
    claimed_skills = (res.get("evidence") or {}).get("skills_detected") or []
    verification = await run_in_threadpool(
        verify_project_links,
        link_text,
        claimed_skills,
        meta.get("name"),
        meta.get("email"),
    )
    updated = await run_in_threadpool(update_evaluation_verification, review_id, verification, current["username"])
    return apply_blind_redaction(updated) if blind else updated


@app.post("/api/evaluations/{review_id}/redact-pii")
def api_redact_evaluation_pii(review_id: str, current: dict = Depends(require_role(("admin", "recruiter")))):
    updated = redact_stored_pii(review_id, actor=current["username"])
    if not updated:
        raise HTTPException(404, "Evaluation not found.")
    return updated


@app.post("/api/admin/purge")
def api_purge_evaluations(older_than_days: int = 90, current: dict = Depends(require_role(("admin",)))):
    try:
        return purge_old_evaluations(older_than_days=older_than_days, actor=current["username"])
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/evaluations/{review_id}/audit")
def api_get_evaluation_audit(
    review_id: str,
    limit: int = 100,
    blind: bool = False,
    _user: dict = Depends(require_role(("admin", "recruiter", "hiring_manager"))),
):
    return {"review_id": review_id, "blind_mode": blind, "logs": list_audit_logs(entity_id=review_id, limit=limit, blind=blind)}


@app.get("/api/audit")
def api_list_audit_logs(
    limit: int = 100,
    blind: bool = False,
    _user: dict = Depends(require_role(("admin", "recruiter", "hiring_manager"))),
):
    return {"blind_mode": blind, "logs": list_audit_logs(limit=limit, blind=blind)}


