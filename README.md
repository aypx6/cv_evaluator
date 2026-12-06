# CV Evaluation Framework

A locally runnable and container-ready FastAPI + vanilla JavaScript HR decision-support platform that extracts transparent, rule-based evidence from CV documents (PDF, DOCX, TXT) and calculates an **Analytic Hierarchy Process (AHP)** weighted CV-evidence score (`20–100`) with full SQLite persistence, multi-reviewer calibration, blind screening, and audit logging.

> [!IMPORTANT]
> This system evaluates **visible evidence extracted from a CV document**, not verified candidate ability or hiring probability. It is a transparent HR decision-support workspace and must not be used for fully automated candidate acceptance or rejection.

---

## Key Features

- **Single, Folder, Multi-File & ZIP Intake:**
  - Single CV (`POST /api/evaluate`) and batch evaluation (`POST /api/evaluate/batch`) supporting **folder selection** (`webkitdirectory`), **`.zip` archive expansion** (with zip-bomb/size safeguards), and client-side chunking for large applicant pools.
  - Non-CV files inside folders or `.zip` archives are skipped cleanly and listed in the batch summary.
  - Normalized text-fingerprint **duplicate detection** across batches.
- **Multi-Format Parsing & Optional OCR Fallback:**
  - Parses `.pdf` (`pypdf`), `.docx` paragraphs and tables (`python-docx`), and `.txt` files up to **15 MB**.
  - When `pypdf` extracts `< 200` characters, attempts an optional OCR fallback (when `pytesseract` + `PyMuPDF`/`pdf2image` and `tesseract-ocr` are installed) and flags OCR usage in warnings.
- **Candidate Identification Metadata:** Extracts header contact info (`name`, `email`, `phone`, LinkedIn/GitHub links) for HR identification only (`used_in_scoring: false`).
- **Six Evaluation Parameters (`1–5` heuristic scale):**
  1. **P1 — Practical Experience and Applied Work:** Evaluates project quality signals (implementation, tools, outcomes) for **freshers** without requiring formal employment, and work/project sections, chronology, and action sentences for **experienced** candidates.
  2. **P2 — Skills and Competencies:** Matches cross-domain skill terms with **synonym/alias normalization** (e.g., `postgres` ↔ `postgresql`, `js` ↔ `javascript`, `ml` ↔ `machine learning`, `k8s` ↔ `kubernetes`).
  3. **P3 — Education, Credentials and Continuous Learning:** Detects education/certification signals, academic metrics (GPA/CGPA/percentage), and broad degree families without using institution prestige as a score bonus.
  4. **P4 — Achievements and Demonstrated Impact:** Identifies action verbs paired with explicit quantified metrics (`%`, currency, scale/unit indicators) or award/outcome phrases (excluding bare calendar years).
  5. **P5 — Leadership, Collaboration and Initiative:** Detects leadership, teamwork, mentoring, coordination, and ownership signals using word-boundary matching.
  6. **P6 — CV Quality and Parseability:** Checks extracted text length, detected section headings (including compound/dated headings), bullet structure, and line count.
- **Configurable AHP Weights & Consistency Check:** Includes provisional seed matrices for `fresher` and `experienced` candidates plus an interactive 15-pair Saaty (`1–9` and reciprocals) editor with eigenvector calculation and **Consistency Ratio (CR)** validation (`RI = 1.24` for $n=6$, guideline `CR <= 0.10`).
- **Optional JD Term Overlap & Must-Have Criteria:** Computes alias-normalized token overlap against an optional job description and checks comma-separated **must-have criteria**, reported separately without altering the general AHP score.
- **SQLite Workspace, Role Presets & Shortlist Pipeline:**
  - Save reusable **Job Role Presets** (group, domain, JD, must-have terms, custom AHP weights).
  - Persist evaluations, reviewer rating overrides (including `N/A` renormalization), notes, and pipeline status (`new`, `shortlisted`, `interview`, `hold`, `rejected`) with search/filtering and CSV/JSON exports.
- **Blind Review Mode, Multi-Reviewer Calibration & Audit Trail:**
  - Toggle **Blind Review Mode** (`?blind=true`) to redact candidate names, emails, phones, filenames, and institution names.
  - Submit independent **calibration reviews** from multiple hiring panel members and flag parameters with high disagreement ($\ge 2$ points).
  - Record an immutable **audit log** for evaluations, rating overrides, status updates, role changes, PII redactions, and retention purges.
- **Optional RBAC Auth & PII Hygiene:**
  - Enable `CV_EVALUATOR_AUTH_ENABLED=true` for salted PBKDF2 password auth + HMAC-signed sessions across `admin`, `recruiter`, and `hiring_manager` roles.
  - Supports permanent per-record **PII redaction** (`POST /api/evaluations/{id}/redact-pii`) and **data-retention purging** (`POST /api/admin/purge`).

---

## Project Structure

```text
CV_Evaluator/
├── app/
│   ├── main.py          # FastAPI app, endpoints, OCR/ZIP handling, RBAC wiring
│   ├── auth.py          # Optional RBAC & HMAC-signed session auth (stdlib)
│   ├── db.py            # SQLite persistence (roles, evaluations, calibration, audit, users)
│   ├── ahp.py           # AHP eigenvector weights & Saaty consistency ratio
│   ├── scoring.py       # Rule-based feature extraction, aliases, JD overlap & header metadata
│   └── taxonomy.py      # Degree-family & institution context + career-family suggestions
├── config/
│   ├── rubrics.json         # Single source of truth for P1–P6 rubric & anchors
│   └── domain_profiles.json # Contextual domain vocabulary profiles
├── data/
│   ├── example_ahp_matrices.json # Provisional seed pairwise matrices (fresher/experienced)
│   └── education_taxonomy.json   # Extensible institution registry schema (empty by default)
├── static/
│   ├── index.html       # HR workspace UI
│   ├── app.js           # Client logic, folder/chunked batching, calibration, blind mode
│   └── style.css        # Responsive UI & print stylesheet
├── tests/
│   └── test_core.py     # Unit & API integration tests (pytest)
├── Dockerfile           # Container image with Python 3.12 + Tesseract OCR
├── docker-compose.yml   # Persistent SQLite volume & auth env setup
├── .env.example         # Environment variable reference
├── RUBRIC.md            # Detailed rating anchors and methodological notes
└── requirements.txt     # Python dependencies
```

---

## Getting Started

### Local Setup (Windows PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m uvicorn app.main:app --reload
```

### Local Setup (macOS / Linux)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m uvicorn app.main:app --reload
```

Open **http://127.0.0.1:8000** in your browser. *(Do not open `static/index.html` directly via `file:///`.)*

### Docker Deployment (Recommended for Shared HR Teams)

```bash
cp .env.example .env
# Edit .env and set CV_EVALUATOR_AUTH_ENABLED=true and a strong CV_EVALUATOR_AUTH_SECRET
docker compose up --build -d
```

On first visit when `CV_EVALUATOR_AUTH_ENABLED=true`, the UI prompts you to bootstrap the initial **HR Admin** account.

---

## Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `CV_EVALUATOR_AUTH_ENABLED` | `false` | Set `true` to require login & RBAC (`admin`, `recruiter`, `hiring_manager`) |
| `CV_EVALUATOR_AUTH_SECRET` | random per-process | Secret key for signing session tokens/cookies |
| `CV_EVALUATOR_SESSION_TTL_HOURS` | `12` | Session expiration duration in hours |
| `CV_EVALUATOR_DB_PATH` | `data/cv_evaluator.db` | Path to SQLite workspace database |

---

## Empirical AHP Calibration Guide

1. **Replace provisional matrices:** Use the **Customize Parameter Weights** editor (or `POST /api/ahp/weights`) with a hiring panel's consensus judgments and verify `CR <= 0.10`, then save as a **Job Role Preset**.
2. **Calibrate against human reviewers:** Have 2+ reviewers evaluate a representative sample of anonymized CVs in **Blind Review Mode** and submit independent ratings in **Multi-reviewer calibration** to measure parameter-level spread.
3. **Audit & refine:** Review high-disagreement parameters ($\ge 2$-point spread) before deploying the role preset at scale.

---

## Running Tests

```powershell
.venv\Scripts\python.exe -m pytest -v
```

The test suite covers AHP validation, weighted-score `N/A` renormalization, fresher/experienced scoring, synonym/alias matching, OCR fallback & duplicate detection, ZIP archive expansion, SQLite persistence, role presets, blind-mode redaction, calibration spread, audit logs, RBAC auth, PII redaction, and retention purges.

---

## Methodological Limitations

- **Provisional Seed Weights:** Default AHP matrices are hand-constructed seed judgments, not expert-validated data.
- **Heuristic Extraction:** Keyword/regex extraction cannot reliably judge semantic context or nuance; every score requires human review.
- **No Prestige Bias:** Unknown institutions are treated as `unclassified` and never penalized; institution lookup adds zero points to `P3`.
- **No Automated Decisions:** General evidence scores, must-have checks, and department suggestions are decision-support aids only.
