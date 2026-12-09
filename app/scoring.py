"""Transparent rule-based CV feature extraction and rubric scoring."""
from __future__ import annotations
from datetime import datetime, timezone
import math
import re
import hashlib
import json
from pathlib import Path
from .taxonomy import education_taxonomy, infer_skill_hierarchy

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"
DOMAIN_CONFIG = json.loads((CONFIG_DIR / "domain_profiles.json").read_text(encoding="utf-8"))
RUBRIC_CONFIG = json.loads((CONFIG_DIR / "rubrics.json").read_text(encoding="utf-8"))

PARAMETER_NAMES = [p["name"] for p in RUBRIC_CONFIG["parameters"]]

SKILL_TERMS = {
    "Python", "Java", "C++", "C#", "SQL", "Excel", "Power BI", "Tableau",
    "AWS", "Azure", "GCP", "Git", "Linux", "HTML", "CSS", "JavaScript",
    "TypeScript", "React", "Node.js", "PostgreSQL", "Docker", "Kubernetes",
    "Machine Learning", "CI/CD",
    "communication", "project management", "leadership", "teamwork",
    "research", "data analysis", "customer service", "accounting",
    "sales", "budgeting", "planning", "problem solving", "testing",
    "documentation", "stakeholder management", "quality assurance",
    "financial reporting", "audit", "curriculum", "patient care",
    "logistics", "supply chain", "training", "marketing", "reporting",
}

SKILL_ALIASES = {
    "javascript": ["js", "ecmascript"],
    "typescript": ["ts"],
    "python": ["py"],
    "react": ["reactjs", "react.js"],
    "node.js": ["nodejs", "node js"],
    "postgresql": ["postgres", "psql"],
    "kubernetes": ["k8s"],
    "power bi": ["powerbi"],
    "excel": ["ms excel", "microsoft excel"],
    "aws": ["amazon web services"],
    "gcp": ["google cloud", "google cloud platform"],
    "machine learning": ["ml"],
    "project management": ["pm"],
    "quality assurance": ["qa"],
    "data analysis": ["data analytics"],
    "ci/cd": ["cicd", "ci cd"],
}

_ALIAS_TO_CANONICAL = {}
for _canon, _variants in SKILL_ALIASES.items():
    _ALIAS_TO_CANONICAL[_canon] = _canon
    for _v in _variants:
        _ALIAS_TO_CANONICAL[_v] = _canon
HEADINGS = {
    "experience": ["work experience", "professional experience", "employment history", "experience"],
    "education": ["education", "academic background", "qualifications"],
    "skills": ["skills", "technical skills", "core competencies", "competencies"],
    "projects": ["projects", "academic projects", "selected projects"],
    "certifications": ["certifications", "certificates", "licenses", "training"],
    "achievements": ["achievements", "awards", "accomplishments", "recognition"],
    "leadership": ["leadership", "volunteer experience", "activities", "extracurricular"],
}

ACTION_WORDS = [
    "improved", "reduced", "increased", "delivered", "achieved", "implemented",
    "developed", "created", "saved", "optimized", "streamlined", "launched",
    "managed", "led", "coordinated", "automated", "resolved", "built",
]
LEADERSHIP_WORDS = [
    "led", "lead", "managed", "mentored", "coordinated", "supervised",
    "collaborated", "team", "stakeholder", "volunteer", "organized",
    "communicated", "trained", "facilitated", "owned",
]
EDUCATION_TERMS = [
    "bachelor", "b.tech", "btech", "b.sc", "bachelor's", "master", "m.tech",
    "mtech", "m.sc", "phd", "doctorate", "diploma", "degree", "university",
    "college", "certification", "certified", "license", "licence",
]
DATE_RE = re.compile(r"\b(?:19|20)\d{2}\b|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s,.-]+(?:19|20)\d{2}\b", re.I)
# Require an explicit metric marker (%, currency, multiplier/scale, or countable unit) so bare years like 2024 do not match.
NUMBER_RE = re.compile(
    r"(?:"
    r"(?<!\w)\d+(?:[.,]\d+)?\s?%"
    r"|(?:[$₹€£]|(?<!\w)(?:USD|INR|EUR|GBP))\s?\d+(?:[.,]\d+)?(?:\s?[kKmMbB]\b)?"
    r"|(?<!\w)\d+(?:[.,]\d+)?\s?(?:[kKmMbBxX]\b|\+(?!\s*\d))"
    r"|(?<!\w)\d+(?:[.,]\d+)?\s?(?:percent|years?|months?|weeks?|days?|hours?|users?|customers?|clients?|projects?|employees?|teams?|students?|patients?|tickets?|orders?|records?|requests?|pipelines?|models?)\b"
    r")",
    re.I,
)

P1_EVIDENCE_RE = re.compile(r"\b(?:project|projects|internship|intern|freelance|built|developed|implemented|designed|deployed|employment|experience)\b", re.I)
P3_EVIDENCE_RE = re.compile(r"\b(?:degree|bachelor|b\.?tech|b\.?sc|master|m\.?tech|m\.?sc|diploma|phd|doctorate|university|college|gpa|cgpa)\b|certif|licen[cs]e|course|training", re.I)
P4_ACTION_RE = re.compile(r"\b(?:improved|reduced|increased|achieved|saved|optimized|delivered|award|won|result|outcome)\b", re.I)
P4_STRONG_OUTCOME_RE = re.compile(r"\b(?:award|won|achieved)\b", re.I)
P5_EVIDENCE_RE = re.compile(r"\b(?:" + "|".join(re.escape(w) for w in LEADERSHIP_WORDS) + r")\b", re.I)
HEADING_SPLIT_RE = re.compile(r"\s*(?:[&/|]|\band\b)\s*", re.I)
HEADING_CLEAN_RE = re.compile(r"[:\-–(].*$")

_CAR_CONTEXT_RE = re.compile(
    r"\b(?:for|across|during|within|under|when|while|legacy|high-traffic|production|enterprise|client|customers?|users?|pipeline|system|database|workflow|microservice|api)\b",
    re.I,
)
_CAR_PASSIVE_RE = re.compile(r"\b(?:responsible for|duties included|assisted with|helped with|worked on)\b", re.I)
_CAR_RESULT_RE = re.compile(
    r"\b(?:resulting in|leading to|cutting|reducing|improving|increasing|saving|achieving|delivered|launched|deployed to production|award|won)\b",
    re.I,
)
_CAR_ACTION_RES = [
    re.compile(r"\b" + re.escape(w) + r"\b", re.I)
    for w in (*ACTION_WORDS, "designed", "redesigned", "architected", "engineered", "deployed", "migrated", "refactored", "spearheaded")
]

_MONTH_MAP = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6,
    "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_DATE_RANGE_RE = re.compile(
    r"(?:(?P<sm>jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*[\s,.-]+)?(?P<sy>(?:19|20)\d{2})"
    r"\s*(?:-|–|—|to)\s*"
    r"(?:(?P<present>present|current|now|ongoing|till\s*date)|"
    r"(?:(?P<em>jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*[\s,.-]+)?(?P<ey>(?:19|20)\d{2}))",
    re.I,
)
_SINGLE_YEAR_RE = re.compile(r"(?:(?P<sm>jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*[\s,.-]+)?(?P<sy>(?:19|20)\d{2})\b", re.I)

def _has_word_match(text, patterns):
    return any(re.search(p, text, re.I) for p in patterns)

def _term_variants(term: str) -> list[str]:
    low = term.lower().strip()
    canon = _ALIAS_TO_CANONICAL.get(low, low)
    variants = [canon, *SKILL_ALIASES.get(canon, [])]
    if low not in variants:
        variants.append(low)
    return list(dict.fromkeys(variants))

def _count_terms(text, terms):
    lower = text.lower()
    counts = {}
    for term in terms:
        variants = _term_variants(term)
        counts[term] = sum(
            len(re.findall(r"(?<!\w)" + re.escape(v) + r"(?!\w)", lower))
            for v in variants
        )
    return counts

def _section_presence(text):
    found = {section: False for section in HEADINGS}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or len(line) > 65 or line.endswith("."):
            continue
        for part in HEADING_SPLIT_RE.split(line):
            cleaned = HEADING_CLEAN_RE.sub("", part).strip().lower()
            if not cleaned:
                continue
            for section, variants in HEADINGS.items():
                if cleaned in variants:
                    found[section] = True
    return found

def _sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if len(s.strip()) > 15]

_SECTION_INFER_CHECKS = [
    ("education", re.compile(r"\b(?:degree|bachelor|master|diploma|university|college|gpa|cgpa|phd)\b", re.I)),
    ("certifications", re.compile(r"certif|licen[cs]e|\b(?:course|training|credential)\b", re.I)),
    ("leadership", P5_EVIDENCE_RE),
    ("achievements", P4_ACTION_RE),
    ("projects", re.compile(r"\b(?:project|projects|built|developed|implemented|designed|deployed|dashboard|model|prototype)\b", re.I)),
    ("skills", re.compile(r"\b(?:python|java|sql|excel|communication|data analysis|software|accounting)\b", re.I)),
    ("experience", re.compile(r"\b(?:employment|professional experience|internship|consultant|worked at)\b", re.I)),
]

def _infer_section(sentence):
    """Best-effort section label based on sentence keywords; not a structural parser."""
    for name, pattern in _SECTION_INFER_CHECKS:
        if pattern.search(sentence):
            return name
    return "unclassified"

def _sentence_matches_skill(sentence, skills_found):
    sl = sentence.lower()
    return any(
        re.search(r"(?<!\w)" + re.escape(variant) + r"(?!\w)", sl)
        for term in skills_found
        for variant in _term_variants(term)
    )

def _sentence_parameter_ids(sentence, skills_found):
    mapped = []
    if P1_EVIDENCE_RE.search(sentence):
        mapped.append("P1")
    if _sentence_matches_skill(sentence, skills_found):
        mapped.append("P2")
    if P3_EVIDENCE_RE.search(sentence):
        mapped.append("P3")
    if P4_ACTION_RE.search(sentence) and (NUMBER_RE.search(sentence) or P4_STRONG_OUTCOME_RE.search(sentence)):
        mapped.append("P4")
    if P5_EVIDENCE_RE.search(sentence):
        mapped.append("P5")
    return mapped

def _rating_from_evidence(level):
    return max(1, min(5, int(level)))


def score_car_bullets(text: str) -> dict:
    """Evaluate bullets/statements using Context-Action-Result (CAR/STAR) completeness."""
    candidates = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if re.match(r"^(?:[-•*▪]|\d+[.)])\s+\S", line):
            cleaned = re.sub(r"^(?:[-•*▪]|\d+[.)])\s+", "", line).strip()
            if len(cleaned) >= 18:
                candidates.append(cleaned)
    if not candidates:
        candidates = [s for s in _sentences(text) if len(s) >= 22]

    full_car = []
    action_result = []
    action_only = []
    duty_only = []
    for stmt in candidates[:40]:
        has_action = any(p.search(stmt) for p in _CAR_ACTION_RES)
        has_passive = bool(_CAR_PASSIVE_RE.search(stmt))
        has_context = bool(_CAR_CONTEXT_RE.search(stmt)) or len(stmt.split()) >= 11
        has_result = bool(NUMBER_RE.search(stmt) or _CAR_RESULT_RE.search(stmt))
        if has_action and has_context and has_result:
            full_car.append(stmt)
        elif has_action and has_result:
            action_result.append(stmt)
        elif has_action and not has_passive:
            action_only.append(stmt)
        else:
            duty_only.append(stmt)

    total = len(full_car) + len(action_result) + len(action_only) + len(duty_only)
    strong_count = len(full_car) + len(action_result)
    ratio = round(strong_count / total, 2) if total else 0.0
    return {
        "total_statements_analyzed": total,
        "full_car_count": len(full_car),
        "action_result_count": len(action_result),
        "action_only_count": len(action_only),
        "duty_only_count": len(duty_only),
        "car_quality_ratio": ratio,
        "strong_examples": (full_car + action_result)[:4],
        "weak_examples": duty_only[:3],
    }


def _merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not intervals:
        return []
    ordered = sorted(intervals)
    merged = [ordered[0]]
    for start, end in ordered[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end + 1:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def parse_timeline_and_recency(text: str, skills_found: list[str], reference_year: int | None = None) -> dict:
    """Parse dated blocks, merge overlapping durations, and score skill recency."""
    now = datetime.now(timezone.utc)
    ref_year = reference_year or now.year
    ref_month = now.month if reference_year is None else 12
    ref_ym = ref_year * 12 + ref_month

    lines = (text or "").splitlines()
    intervals: list[tuple[int, int]] = []
    blocks: list[dict] = []
    current_block: dict | None = None
    in_education = False
    section_headings = {v for variants in HEADINGS.values() for v in variants}

    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        cleaned_heading = HEADING_CLEAN_RE.sub("", line).strip().lower()
        if len(line) <= 65 and cleaned_heading in section_headings:
            in_education = cleaned_heading in HEADINGS["education"]
            if in_education or cleaned_heading in HEADINGS["skills"]:
                current_block = None
            continue

        m = _DATE_RANGE_RE.search(line)
        if m:
            sy = int(m.group("sy"))
            sm = _MONTH_MAP.get((m.group("sm") or "").lower(), 1)
            if m.group("present"):
                ey, em = ref_year, ref_month
            else:
                ey = int(m.group("ey"))
                em = _MONTH_MAP.get((m.group("em") or "").lower(), 12)
            start_ym = sy * 12 + sm
            end_ym = min(ref_ym, max(start_ym, ey * 12 + em))
            if not in_education:
                intervals.append((start_ym, end_ym))
            current_block = {"header": line[:100], "start_year": sy, "end_year": min(ref_year, ey), "lines": [line]}
            blocks.append(current_block)
        else:
            sy_match = _SINGLE_YEAR_RE.search(line) if len(line) <= 90 else None
            if sy_match and not in_education and current_block is None:
                yr = min(ref_year, int(sy_match.group("sy")))
                current_block = {"header": line[:100], "start_year": yr, "end_year": yr, "lines": [line]}
                blocks.append(current_block)
            elif current_block is not None:
                current_block["lines"].append(line)

    merged = _merge_intervals(intervals)
    net_months = sum((end - start + 1) for start, end in merged)
    most_recent_year = max((b["end_year"] for b in blocks), default=None)

    skill_recency = []
    recent_skills, mid_skills, older_skills, undated_skills = [], [], [], []
    for skill in skills_found:
        variants = _term_variants(skill)
        last_yr = None
        for b in blocks:
            blob = " ".join(b["lines"]).lower()
            if any(re.search(r"(?<!\w)" + re.escape(v) + r"(?!\w)", blob) for v in variants):
                if last_yr is None or b["end_year"] > last_yr:
                    last_yr = b["end_year"]
        if last_yr is None:
            tier = "undated"
            undated_skills.append(skill)
        else:
            age = max(0, ref_year - last_yr)
            if age <= 2:
                tier = "recent"
                recent_skills.append(skill)
            elif age <= 5:
                tier = "mid"
                mid_skills.append(skill)
            else:
                tier = "older"
                older_skills.append(skill)
        skill_recency.append({"skill": skill, "last_used_year": last_yr, "recency": tier})

    return {
        "dated_blocks_count": len(blocks),
        "net_dated_months": net_months,
        "net_dated_years": round(net_months / 12.0, 1),
        "most_recent_year": most_recent_year,
        "recent_skills": recent_skills,
        "mid_skills": mid_skills,
        "older_skills": older_skills,
        "undated_skills": undated_skills,
        "skill_recency": skill_recency,
    }

def compute_content_fingerprint(text: str) -> str:
    normalized = re.sub(r"\s+", " ", text.lower()).strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]

def extract_features(text, group, domain="general"):
    if group not in ("fresher", "experienced"):
        raise ValueError("group must be fresher or experienced")
    if domain not in DOMAIN_CONFIG["profiles"]:
        raise ValueError(f"Unknown domain profile: {domain}")
    lower = text.lower()
    sections = _section_presence(text)
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    skills_found = [term for term, count in _count_terms(text, SKILL_TERMS).items() if count]
    dates = DATE_RE.findall(text)
    metrics = NUMBER_RE.findall(text)
    action_hits = [w for w in ACTION_WORDS if re.search(r"\b" + re.escape(w) + r"\b", lower)]
    leadership_hits = [w for w in LEADERSHIP_WORDS if re.search(r"\b" + re.escape(w) + r"\b", lower)]
    education_hits = [w for w in EDUCATION_TERMS if re.search(r"\b" + re.escape(w) + r"\b", lower)]
    project_mentions = len(re.findall(r"\b(project|internship|intern|freelance|capstone)\b", lower))
    quantified_sentences = [
        s for s in _sentences(text)
        if NUMBER_RE.search(s) and any(re.search(r"\b" + re.escape(w) + r"\b", s.lower()) for w in ACTION_WORDS)
    ]
    action_sentences = [s for s in _sentences(text) if any(re.search(r"\b"+re.escape(w)+r"\b", s.lower()) for w in ACTION_WORDS)]
    # Project-quality proxies for freshers: implementation detail, use of tools, concrete outputs,
    # and outcomes. These are still text heuristics, not semantic project-quality assessment.
    project_context = " ".join(line for line in lines if re.search(r"project|built|developed|implemented|designed|created|deployed|github|capstone|prototype|application|model|dashboard", line, re.I))
    project_implementation_terms = [term for term in ["implemented", "developed", "built", "designed", "deployed", "database", "api", "model", "dashboard", "automation", "testing", "github", "prototype", "application"] if re.search(r"\b" + re.escape(term) + r"\b", project_context, re.I)]
    project_quality_signals = {
        "project_section_or_applied_work": bool(sections["projects"] or sections["experience"] or project_mentions),
        "multiple_project_mentions": project_mentions >= 2,
        "technical_or_method_detail": len(skills_found) >= 2 and bool(sections["projects"] or project_mentions),
        "implementation_detail": len(project_implementation_terms) >= 2,
        "outcome_or_metric_evidence": bool(quantified_sentences),
    }
    # Domain vocabulary is surfaced as evidence context, not used as an unvalidated automatic score bonus.
    profile = DOMAIN_CONFIG["profiles"][domain]
    domain_terms_found = [term for term in profile.get("terms", []) if re.search(r"(?<!\w)" + re.escape(term.lower()) + r"(?!\w)", lower)]
    # Evidence ledger: deterministic claim IDs, source excerpt, section guess and parameter mappings.
    # Mapping is conservative but heuristic; overlapping mappings are explicit for review.
    sentences = _sentences(text)
    claim_rows = []
    evidence_by_parameter = [[], [], [], [], [], []]
    for sentence in sentences:
        mapped = _sentence_parameter_ids(sentence, skills_found)
        for pid in mapped:
            evidence_by_parameter[int(pid[1]) - 1].append(sentence)
        if mapped:
            digest = hashlib.sha1(sentence.encode("utf-8")).hexdigest()[:12]
            claim_rows.append({"claim_id": "CLM-" + digest, "text": sentence, "source_section": _infer_section(sentence), "parameter_ids": list(dict.fromkeys(mapped)), "overlap_warning": len(set(mapped)) > 1, "review_status": "unreviewed"})
    edu_tax = education_taxonomy(text)
    car_quality = score_car_bullets(text)
    timeline = parse_timeline_and_recency(text, skills_found)
    skill_tax = infer_skill_hierarchy(text, skills_found)
    # A minimum rating of 1 means weak/limited detected evidence, not confirmed ability.
    # For freshers, P1 is based primarily on project/applied-work quality, not employment history.
    if group == "fresher":
        p1_signal = sum(project_quality_signals.values())
    else:
        p1_signal = sum([
            sections["experience"],
            sections["projects"],
            project_mentions >= 2,
            len(dates) >= 2 or timeline["net_dated_months"] >= 6,
            len(action_sentences) >= 2 or car_quality["full_car_count"] >= 1,
        ])
    p2_signal = sum([sections["skills"], len(skills_found) >= 3, len(skills_found) >= 6, bool(action_sentences), sections["projects"]])
    # Education score is evidence/context, not a universal prestige score. A recognized degree family
    # and a known institution match add limited signals; unknown institutions are not penalized.
    p3_signal = sum([sections["education"], bool(education_hits), bool(re.search(r"\b(?:gpa|cgpa|percentage)\b", lower)), sections["certifications"], len(re.findall(r"\b(?:course|training|certified|certification)\b", lower)) > 1, edu_tax["degree_family"] != "unknown"])
    p4_signal = sum([
        sections["achievements"],
        len(quantified_sentences) >= 1,
        len(quantified_sentences) >= 2 or car_quality["full_car_count"] >= 1,
        len(action_hits) >= 2,
        bool(re.search(r"\b(award|won|increased|reduced|improved|saved|achieved|delivered)\b", lower)),
    ])
    p5_signal = sum([
        sections["leadership"],
        _has_word_match(lower, [r"\bteam\b", r"\bcollaborat\w*\b", r"\bstakeholder\b"]),
        _has_word_match(lower, [r"\bled\b", r"\blead\b", r"\bmanaged\b", r"\bmentored\b"]),
        _has_word_match(lower, [r"\bvolunteer\b", r"\borganized\b", r"\bcoordinated\b"]),
        _has_word_match(lower, [r"\bcommunicat\w*\b", r"\bpresented\b", r"\btrained\b"]),
    ])
    # Document-quality score uses parseable text structure, not aesthetic judgement.
    heading_count = sum(sections.values())
    bullets = sum(1 for line in lines if re.match(r"^[-•*▪]\s*", line))
    p6_signal = sum([len(text) >= 500, heading_count >= 3, heading_count >= 5, bullets >= 3, len(lines) >= 12])
    raw_signals = [p1_signal, p2_signal, p3_signal, p4_signal, p5_signal, p6_signal]
    scores = [_rating_from_evidence(x) for x in raw_signals]
    warnings = [
        "Ratings are provisional heuristic keyword/structure signals, not semantic judgments; review each score and its evidence.",
        "A missing detected section may reflect a nonstandard heading or parser failure; do not interpret it as proof the candidate lacks the skill.",
        "Numerical claims and qualifications are not independently verified.",
        "The AHP score is a general CV-evidence score, not job-specific suitability.",
        "Review all scores manually before consequential use."
    ]
    if len(text.strip()) < 500:
        warnings.append("Short CV text: some ratings may be unstable because limited evidence was available.")
    evidence = {
        "sections_detected": sections,
        "skills_detected": skills_found,
        "dates_detected": dates[:30],
        "metric_like_strings_detected": metrics[:30],
        "action_words_detected": action_hits,
        "achievement_sentences_detected": quantified_sentences[:10],
        "leadership_terms_detected": leadership_hits,
        "education_terms_detected": education_hits,
        "line_count": len(lines),
        "character_count": len(text),
        "heading_count": heading_count,
        "project_quality_signals": project_quality_signals,
        "project_implementation_terms_detected": project_implementation_terms,
        "car_bullet_quality": car_quality,
        "timeline_summary": timeline,
        "skill_taxonomy": skill_tax,
        "education_taxonomy": edu_tax,
        "evidence_ledger": claim_rows[:100],
        "domain_profile": {"id": domain, "label": profile["label"], "matched_terms": domain_terms_found, "profile_version": DOMAIN_CONFIG["version"], "terms_are_context_only": True},
        "rubric_version": RUBRIC_CONFIG["version"],
    }
    detail = []
    descriptions = [
        ("Fresher: project/applied-work evidence including implementation detail, technical/method detail and outcomes; employment history is not required." if group == "fresher" else "Career evidence: work/project sections, project mentions, dates and action sentences."),
        "Skill signals: skill dictionary matches, skills section and application phrases.",
        "Credential signals: education terms, academic metrics, certification/training indicators, and degree-family evidence. Institution reputation does not add points.",
        "Impact signals: achievement section, action language and metric-like outcome sentences.",
        "Collaboration signals: leadership section and teamwork/coordination language.",
        "Document signals: extracted length, detected sections, bullets and line structure.",
    ]
    evidence_by_parameter[5] = [s for s in lines if re.match(r"^[-•*▪]\s*", s)][:8]
    missing_by_parameter = [
        ["Specific contribution", "Testing/validation", "Outcome or limitation"] if group == "fresher" else ["Responsibility scope", "Progression", "Outcomes"],
        ["Examples demonstrating skill application", "Depth/proficiency evidence"],
        ["Qualification details", "Relevant coursework or credentials"],
        ["Attributable outcomes", "Context for reported metrics"],
        ["Specific role in collaboration", "Scope of ownership"],
        ["Clear section structure", "Consistent, readable formatting"],
    ]
    for i, score in enumerate(scores):
        excerpts = list(dict.fromkeys(evidence_by_parameter[i]))[:5]
        rubric_param = RUBRIC_CONFIG["parameters"][i]
        group_key = "freshers" if group == "fresher" else "experienced"
        detail.append({
            "parameter": PARAMETER_NAMES[i], "score_1_to_5": score, "signals": raw_signals[i],
            "rule_description": descriptions[i],
            "rubric_guidance": rubric_param.get(group_key, ""),
            "evidence_excerpts": excerpts,
            "evidence_state": "present" if excerpts else "absent_after_text_extraction",
            "confidence": "medium" if len(excerpts) >= 2 else "low",
            "uncertainty": "Rule-based matching cannot reliably infer context, ownership, or truth.",
            "missing_information": missing_by_parameter[i], "manual_review_required": True,
            "rubric_anchor_reference": f"{RUBRIC_CONFIG['version']}:P{i+1}:{group}",
            "rating_is_heuristic": True,
        })
    return {"scores": scores, "parameter_details": detail, "evidence": evidence, "warnings": warnings, "candidate_metadata": extract_candidate_metadata(text), "content_fingerprint": compute_content_fingerprint(text), "rubric_version": RUBRIC_CONFIG["version"], "domain_profile_version": DOMAIN_CONFIG["version"]}

def weighted_score(scores, weights):
    """Weighted evidence score; None denotes an explicitly N/A criterion."""
    if len(scores) != 6 or len(weights) != 6:
        raise ValueError("Expected six scores and six weights.")
    weights = [float(w) for w in weights]
    if any(not math.isfinite(w) or w < 0 for w in weights) or abs(sum(weights)-1) > 1e-5:
        raise ValueError("Weights must be finite, nonnegative and sum to 1.")
    applicable = []
    for score, weight in zip(scores, weights):
        if score is None:
            continue
        value = float(score)
        if not math.isfinite(value) or value < 1 or value > 5:
            raise ValueError("Scores must be between 1 and 5, or None for N/A.")
        applicable.append((value, weight))
    denominator = sum(weight for _, weight in applicable)
    if denominator <= 0:
        raise ValueError("At least one applicable criterion with positive weight is required.")
    return round(100 * sum(weight * value / 5 for value, weight in applicable) / denominator, 2)


_EMAIL_RE = re.compile(r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b")
_PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)|\d{2,5})[\s.-]?\d{3,5}[\s.-]?\d{3,5}(?!\w)")
_URL_RE = re.compile(r"(?:https?://[^\s,;|<>]+|(?:www\.)?(?:linkedin\.com/in/[a-zA-Z0-9_-]+|github\.com/[a-zA-Z0-9_.-]+))", re.I)
_NON_NAME_WORDS = {"resume", "curriculum", "vitae", "cv", "profile", "summary", "contact", "email", "phone", "address", "portfolio"}

def extract_candidate_metadata(text: str) -> dict:
    """Best-effort heuristic extraction of header contact fields for HR identification only."""
    email_match = _EMAIL_RE.search(text)
    email = email_match.group(0) if email_match else None

    phone = None
    for m in _PHONE_RE.finditer(text):
        candidate = m.group(0).strip()
        digits = re.sub(r"\D", "", candidate)
        # Require >=10 digits so date ranges like 2020-2024 or short IDs are not mistaken for phone numbers.
        if 10 <= len(digits) <= 15:
            phone = candidate
            break

    links = []
    for raw_url in _URL_RE.findall(text):
        cleaned = raw_url.rstrip(".,);:")
        if cleaned not in links:
            links.append(cleaned)
        if len(links) >= 5:
            break

    name = None
    heading_variants = {v for variants in HEADINGS.values() for v in variants}
    for raw_line in text.splitlines()[:10]:
        line = re.sub(r"^[\s•\-*▪]+", "", raw_line).strip()
        if not line:
            continue
        lower_line = line.lower()
        if (
            _EMAIL_RE.search(line)
            or _URL_RE.search(line)
            or any(ch.isdigit() for ch in line)
            or lower_line.rstrip(":") in heading_variants
        ):
            continue
        words = [w for w in re.split(r"\s+", line) if w]
        if not (2 <= len(words) <= 4):
            continue
        if any(w.lower().strip(".:,") in _NON_NAME_WORDS for w in words):
            continue
        if all(
            len(w.strip("'.-")) >= 1
            and w[0].isalpha()
            and all(ch.isalpha() or ch in "'.-" for ch in w)
            for w in words
        ):
            name = line
            break

    return {
        "name": name,
        "email": email,
        "phone": phone,
        "links": links,
        "used_in_scoring": False,
    }


_JD_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "being", "both", "but",
    "by", "can", "could", "did", "do", "does", "during", "each", "for", "from",
    "further", "had", "has", "have", "having", "how", "in", "into", "is", "it",
    "its", "may", "might", "more", "most", "must", "no", "nor", "not", "of",
    "on", "once", "only", "or", "other", "our", "own", "same", "should", "so",
    "some", "such", "than", "that", "the", "their", "them", "then", "there",
    "these", "they", "this", "those", "through", "to", "too", "under", "very",
    "was", "we", "were", "what", "when", "where", "which", "who", "why", "will",
    "with", "would", "you", "your",
}
_JD_TOKEN_RE = re.compile(r"(?<!\w)[a-z0-9][a-z0-9+#.-]*(?!\w)", re.I)

def _jd_tokens(text: str) -> set[str]:
    lower = text.lower()
    tokens = set()
    for raw in _JD_TOKEN_RE.findall(lower):
        tok = raw.rstrip(".-")
        if not tok or tok in _JD_STOPWORDS or tok.isdigit():
            continue
        if len(tok) >= 2 or tok in {"c", "r"}:
            tokens.add(_ALIAS_TO_CANONICAL.get(tok, tok))
    for canon, variants in SKILL_ALIASES.items():
        if any(sep in term for term in (canon, *variants) for sep in (" ", "/")):
            for variant in [canon, *variants]:
                if re.search(r"(?<!\w)" + re.escape(variant) + r"(?!\w)", lower):
                    tokens.add(canon)
    return tokens

def required_criteria_check(cv_text: str, required_terms: str | None):
    """Evaluate mandatory comma/newline-separated terms using alias-aware word boundaries + taxonomy hints."""
    if not required_terms or not required_terms.strip():
        return None
    raw_items = [item.strip() for item in re.split(r"[,;\n]+", required_terms) if item.strip()]
    items = list(dict.fromkeys(raw_items))
    if not items:
        return None
    lower = cv_text.lower()
    skill_tax = infer_skill_hierarchy(cv_text)
    parent_by_label = {}
    for node in skill_tax.get("parent_categories") or []:
        parent_by_label[node["parent_category"].lower()] = node["provenance"]
        parent_by_label[node["capability"].lower()] = node["provenance"]

    matched = []
    taxonomy_matched = []
    missing = []
    for item in items:
        variants = _term_variants(item)
        if any(re.search(r"(?<!\w)" + re.escape(v) + r"(?!\w)", lower) for v in variants):
            matched.append(item)
        elif item.lower() in parent_by_label:
            taxonomy_matched.append({"term": item, "via": parent_by_label[item.lower()]})
        else:
            missing.append(item)
    return {
        "required_count": len(items),
        "matched_required": matched,
        "taxonomy_related_matches": taxonomy_matched,
        "missing_required": missing,
        "all_required_matched": len(missing) == 0 and len(taxonomy_matched) == 0,
        "all_required_or_taxonomy_matched": len(missing) == 0,
        "included_in_ahp_score": False,
        "note": "Mandatory checklist uses alias-normalized keyword matching; taxonomy-inferred capabilities are shown separately.",
    }

def job_description_overlap(cv_text: str, job_description: str | None):
    """Compute a separate token-overlap estimate against an optional job description."""
    if not job_description or not job_description.strip():
        return None
    jd_terms = sorted(_jd_tokens(job_description))
    if not jd_terms:
        return {
            "overlap_percent": 0.0,
            "matched_count": 0,
            "jd_unique_term_count": 0,
            "matched_terms": [],
            "taxonomy_related_matches": [],
            "unmatched_terms_sample": [],
            "included_in_ahp_score": False,
            "note": "No meaningful non-stopword terms were extracted from the job description.",
        }
    cv_terms = _jd_tokens(cv_text)
    matched = [t for t in jd_terms if t in cv_terms]
    missing = [t for t in jd_terms if t not in cv_terms]
    skill_tax = infer_skill_hierarchy(cv_text)
    jd_low = job_description.lower()
    tax_related = []
    for node in skill_tax.get("parent_categories") or []:
        for lbl in (node["parent_category"], node["capability"]):
            if lbl.lower() in jd_low and node["provenance"] not in tax_related:
                tax_related.append(node["provenance"])
    return {
        "overlap_percent": round(100 * len(matched) / len(jd_terms), 2),
        "matched_count": len(matched),
        "jd_unique_term_count": len(jd_terms),
        "matched_terms": matched[:30],
        "taxonomy_related_matches": tax_related[:10],
        "unmatched_terms_sample": missing[:20],
        "included_in_ahp_score": False,
        "note": "Crude token-overlap estimate reported separately from the general AHP score; taxonomy-related capabilities are listed separately.",
    }
