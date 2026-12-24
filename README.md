# CV Evaluation Framework

[![CI](https://github.com/aypx6/cv_evaluator/actions/workflows/ci.yml/badge.svg)](https://github.com/aypx6/cv_evaluator/actions/workflows/ci.yml)

A locally runnable and container-ready FastAPI + vanilla JavaScript HR decision-support platform that extracts transparent, rule-based evidence from CV documents (PDF, DOCX, TXT, TEXT) and computes an **Analytic Hierarchy Process (AHP)** weighted CV-evidence score (`20–100`) alongside **TOPSIS** ideal-fit scoring, per-criterion **hurdle cutoffs**, **STAR/CAR** bullet analysis, **timeline & skill-recency** parsing, **hierarchical skill taxonomy** inference, **SSRF-safe GitHub project-link verification**, and an **advisory subword neural semantic** engine—backed by SQLite persistence, blind screening, multi-reviewer calibration, and audit logging.

> [!IMPORTANT]
> This system evaluates **visible evidence extracted from a CV document**, not verified candidate ability or hiring probability. It is a transparent HR decision-support workspace and must not be used for fully automated candidate acceptance or rejection.

---

## Current Project Stage

**Stage:** Feature-Complete Prototype / Decision-Support Beta (`41` unit & API integration tests passing in `pytest`).

### Implemented & Verified
- **Core Parsing & Evidence Engine:** Single, folder, multi-file, and `.zip` CV intake (`PDF`, `DOCX`, `TXT`, `TEXT`) with optional Tesseract OCR fallback, duplicate fingerprinting, header PII extraction (`used_in_scoring: false`), and deterministic claim ledger (`CLM-...`).
- **Structured Scoring & MCDA:**
  - `P1–P6` (`1–5`) heuristic rubric with `fresher` and `experienced` profiles.
  - **STAR / CAR bullet quality scoring** (`Full CAR`, `Action + Result`, `Action Only`, `Duty Only`).
  - **Timeline & skill-recency parsing** with overlapping-interval merging (`net_dated_months`) and recency tiers (`recent`, `mid`, `older`, `undated`).
  - **Hierarchical skill taxonomy** (`config/skill_taxonomy.json`) mapping concrete tools to parent categories and broad capabilities with explicit provenance.
  - **AHP eigenvector weighting** with Saaty Consistency Ratio check (`CR <= 0.10`), **TOPSIS** closeness scoring (`0–100`), and non-compensatory **hurdle cutoffs** (`min_scores`, `require_all_must_have`).
- **External Verification & Advisory Neural Layer (Isolated from AHP Score):**
  - **Project-link skill verification** (`app/verifier.py`) with DNS/IP SSRF guard, GitHub repository/profile inspection (languages, manifests, README, tests, CI, commit authorship hints), and on-demand `POST /api/evaluations/{review_id}/verify-links`.
  - **Offline advisory semantic alignment** (`app/semantic.py`) using a deterministic 2-layer subword neural projection (`PyTorch` with automatic `NumPy` fallback).
- **HR Workspace, Governance & UI:** Simplified 4-tab studio (`Evaluate CV`, `Batch Upload`, `Saved Pipeline`, `Weights & Roles`), SQLite persistence (WAL + `busy_timeout`), Job Role Presets, Blind Review Mode (`?blind=true` with nested PII/link/note redaction), multi-reviewer calibration, immutable audit logs, permanent PII redaction, retention purges, and optional PBKDF2/HMAC RBAC.

### Pending Empirical Validation (Before High-Stakes Production Use)
- Default AHP matrices in `data/example_ahp_matrices.json` remain **provisional seed judgments** until replaced with consensus judgments from your hiring panel.
- The institution registry (`data/education_taxonomy.json`) is intentionally empty by default until populated from a documented external source.
- Supervised ANN scoring remains excluded until independent multi-reviewer consensus labels and held-out candidate-level fairness/bias validation are conducted (see [RUBRIC.md](RUBRIC.md)).

---

## Working Tree

```text
cv_evaluator/
├── app/
│   ├── __init__.py (implicit namespace)
│   ├── main.py          # FastAPI app, endpoints, bounded uploads, OCR/ZIP handling, RBAC wiring
│   ├── auth.py          # Optional RBAC & HMAC-signed session auth (stdlib)
│   ├── db.py            # SQLite persistence (WAL, roles, evaluations, calibration, audit, users)
│   ├── ahp.py           # AHP eigenvector weights, Saaty CR, TOPSIS scoring & hurdle cutoffs
│   ├── scoring.py       # P1–P6 heuristics, CAR/STAR bullets, timeline/recency, JD overlap & metadata
│   ├── taxonomy.py      # Degree-family/institution context, career-track hints & skill hierarchy
│   ├── verifier.py      # SSRF-safe GitHub repo/profile & live project URL verification
│   └── semantic.py      # Offline advisory subword neural encoder (PyTorch with NumPy fallback)
├── config/
│   ├── rubrics.json         # Single source of truth for P1–P6 rubric & anchors
│   ├── domain_profiles.json # Contextual domain vocabulary profiles
│   └── skill_taxonomy.json  # Hierarchical tool -> parent category -> capability ontology
├── data/
│   ├── example_ahp_matrices.json # Provisional seed pairwise matrices (fresher/experienced)
│   └── education_taxonomy.json   # Extensible institution registry schema (empty by default)
├── static/
│   ├── images/
│   │   ├── hero-engine.jpg       # Header visual
│   │   ├── cv-intake.jpg         # Batch intake spotlight visual
│   │   └── blind-calibration.jpg # Blind review & calibration visual
│   ├── index.html       # Simplified 4-tab HR workspace UI
│   ├── app.js           # Client state, chunked batching, verification/semantic cards, blind mode
│   └── style.css        # Responsive glassmorphic UI, animations & print stylesheet
├── tests/
│   └── test_core.py     # 41 unit & API integration tests (pytest)
├── Dockerfile           # Container image (Python 3.12 + Tesseract OCR + Poppler)
├── docker-compose.yml   # Persistent SQLite volume & auth env setup
├── .env.example         # Environment variable reference
├── .gitignore           # Excludes .venv, __pycache__, .pytest_cache, .env, .vscode, *.db*
├── RUBRIC.md            # Detailed rating anchors and methodological notes
└── requirements.txt     # Python dependencies
```

---

## End-to-End Workflow & Flowchart

```mermaid
flowchart TD
    U["HR User / Browser UI (4-Tab Studio)"] --> A{"Auth Enabled?"}
    A -- "Yes" --> A1["Verify Bearer Token or HMAC Cookie (auth.py)"]
    A1 -- "Invalid / Wrong Role" --> E401["HTTP 401 / 403"]
    A -- "No (local_reviewer)" --> V["Validate Group, Domain, AHP Matrix & Min Hurdles"]
    A1 -- "Authorized" --> V

    V --> AHP["ahp.py: Eigenvector Weights & Saaty CR Check"]
    V --> IN{"Single CV or Batch?"}

    IN -- "POST /api/evaluate" --> READ["Bounded Stream Read <= 15 MB (main.py)"]
    IN -- "POST /api/evaluate/batch (<= 30 files)" --> ZIP{"ZIP Archive?"}
    ZIP -- "Yes" --> EXP["Expand ZIP <= 50 MB / 100 Entries; Skip Non-CVs"]
    ZIP -- "No" --> READ
    EXP --> READ

    READ --> PARSE["read_cv: Parse PDF (pypdf), DOCX, or TXT/TEXT"]
    PARSE --> LEN{"Extracted Text >= 200 chars?"}
    LEN -- "No and .pdf" --> OCR["try_ocr_pdf (pytesseract + PyMuPDF/pdf2image)"]
    OCR --> LEN2{"OCR Text >= 200 chars?"}
    LEN2 -- "No" --> E422["HTTP 422: Manual Review Required"]
    LEN -- "Yes" --> FEAT
    LEN2 -- "Yes" --> FEAT

    FEAT["extract_features (scoring.py)"] --> P16["Score P1-P6 (1-5) + Evidence Ledger"]
    FEAT --> CAR["score_car_bullets: Full CAR / Action+Result / Duty"]
    FEAT --> TL["parse_timeline_and_recency: Merged Months & Skill Recency"]
    FEAT --> TAX["taxonomy.py: Skill Hierarchy, Education & Career Hints"]
    FEAT --> JD["JD Token Overlap & Must-Have Check (+ Taxonomy Matches)"]

    P16 --> MCDA["weighted_score (20-100 AHP) + TOPSIS (0-100) + Hurdle Gates"]
    AHP --> MCDA

    FEAT --> OPT1{"verify_links = true?"}
    OPT1 -- "Yes" --> VER["verifier.py: SSRF Check + GitHub API / Live URLs"]
    OPT1 -- "No" --> OPT2{"use_semantic = true?"}
    VER --> OPT2
    OPT2 -- "Yes" --> SEM["semantic.py: Subword Neural Alignment (Advisory)"]
    OPT2 -- "No" --> DUP["Batch Fingerprint Duplicate Check"]
    SEM --> DUP

    MCDA --> DUP
    DUP --> SAVE{"save = true?"}
    SAVE -- "Yes" --> DB["Persist to SQLite: evaluations + audit_logs (db.py)"]
    SAVE -- "No" --> OUT["Return Evaluation JSON & Render Report"]
    DB --> OUT

    OUT --> HR["Human-in-the-Loop HR Review"]
    HR --> V2["POST /verify-links: On-Demand Link Verification"]
    HR --> OVR["PATCH /evaluations/id: Override P1-P6 or N/A, Status, Notes"]
    HR --> CAL["POST /reviews: Multi-Reviewer Calibration & Spread >= 2 Flag"]
    HR --> BLIND["?blind=true: Redact PII, Links, Notes & Institutions"]
    HR --> PII["POST /redact-pii or POST /api/admin/purge"]
```

---

## Key Features

- **Single, Folder, Multi-File & ZIP Intake:**
  - Single CV (`POST /api/evaluate`) and batch evaluation (`POST /api/evaluate/batch`) supporting **folder selection** (`webkitdirectory`), **`.zip` archive expansion** (with zip-bomb/size safeguards), and client-side chunking.
  - Normalized text-fingerprint **duplicate detection** across batches.
- **Multi-Format Parsing & Optional OCR Fallback:**
  - Parses `.pdf` (`pypdf`), `.docx` paragraphs and tables (`python-docx`), and `.txt`/`.text` files up to **15 MB** via bounded streaming reads.
  - When `pypdf` extracts `< 200` characters, attempts OCR fallback (when `pytesseract` + `PyMuPDF`/`pdf2image` and `tesseract-ocr` are installed).
- **Six Evaluation Parameters (`1–5` heuristic scale) + CAR & Recency:**
  1. **P1 — Practical Experience and Applied Work:** Project quality proxies for **freshers**; work/project sections, merged timeline tenure, action sentences, and CAR bullets for **experienced** candidates.
  2. **P2 — Skills and Competencies:** Cross-domain skill matching with **synonym/alias normalization** (`postgres` ↔ `postgresql`, `js` ↔ `javascript`, `ml` ↔ `machine learning`, `k8s` ↔ `kubernetes`, `ci/cd`), **skill recency** tagging, and **hierarchical capability inference** (`config/skill_taxonomy.json`).
  3. **P3 — Education, Credentials and Continuous Learning:** Education/certification signals, academic metrics, and broad degree families without institution prestige bonuses.
  4. **P4 — Achievements and Demonstrated Impact:** Action verbs paired with quantified metrics (`%`, currency, units) and **CAR/STAR** completeness (`Full CAR`, `Action + Result`, `Duty Only`).
  5. **P5 — Leadership, Collaboration and Initiative:** Word-boundary matching for leadership, mentoring, coordination, and ownership signals.
  6. **P6 — CV Quality and Parseability:** Extracted text length, section headings, bullet structure, and line count.
- **AHP Weights, TOPSIS & Hurdle Cutoffs:**
  - Interactive 15-pair Saaty (`1–9` and reciprocals) editor with eigenvector calculation and Consistency Ratio (`CR <= 0.10`) check.
  - **TOPSIS Ideal-Fit (`0–100`)** computed against fixed `1–5` rubric ideal/anti-ideal anchors.
  - Optional per-criterion **minimum hurdle cutoffs** (`min_scores`) and `require_all_must_have` gate flags saved per Job Role Preset.
- **Project-Link Skill Verification & Advisory Neural Alignment:**
  - SSRF-guarded GitHub repository/profile inspection (languages, manifests, README, tests, CI, commit authorship hints) and live demo URL checks (`verify_links=true` or on-demand `POST /api/evaluations/{review_id}/verify-links`).
  - Deterministic offline subword neural alignment (`app/semantic.py`) surfacing paraphrased criterion matches and semantic JD similarity separately from the AHP score.
- **SQLite Workspace, Blind Mode, Calibration & Audit Trail:**
  - Persistent Job Role Presets, reviewer overrides (`N/A` renormalization), shortlist pipeline (`new`, `shortlisted`, `interview`, `hold`, `rejected`), CSV/JSON exports, `?blind=true` redaction, multi-reviewer calibration (`spread >= 2` flagging), immutable audit logs, PII redaction, and retention purges.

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
| `CV_EVALUATOR_COOKIE_SECURE` | auto (`https`) | Force `Secure` attribute on session cookies (`true`/`false`) |
| `CV_EVALUATOR_DB_PATH` | `data/cv_evaluator.db` | Path to SQLite workspace database |
| `GITHUB_TOKEN` | unset | Optional GitHub token raising API rate limits (60/hr → 5,000/hr) for link verification |

---

## Running Tests

```powershell
python -m pytest -v
```

All **41** tests in [tests/test_core.py](tests/test_core.py) cover AHP/TOPSIS math, hurdle gates, `N/A` renormalization, CAR bullet quality, overlapping timeline merging & skill recency, hierarchical skill taxonomy, SSRF-safe GitHub link verification, offline advisory semantic alignment, OCR fallback & duplicate detection, ZIP expansion, SQLite persistence, role presets, blind-mode redaction, calibration spread, audit logs, RBAC auth, PII redaction, retention purges, and UI asset checks.

---

## Methodological Limitations

- **Provisional Seed Weights:** Default AHP matrices are hand-constructed seed judgments, not expert-validated data.
- **Heuristic & Subword Extraction:** Rule-based and offline subword models cannot replace human judgment of semantic context, ownership, or truthfulness.
- **No Prestige Bias:** Unknown institutions are treated as `unclassified` and never penalized; institution lookup adds zero points to `P3`.
- **No Automated Decisions:** AHP scores, TOPSIS closeness, hurdle gates, link verification, semantic alignment, and career-track hints are decision-support aids only.
