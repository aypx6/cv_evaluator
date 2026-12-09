"""Small, transparent education taxonomy seed. Not a complete global ranking."""
import json
import re
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"
TAXONOMY_DATA = json.loads((DATA_DIR / "education_taxonomy.json").read_text(encoding="utf-8"))
SKILL_TAXONOMY_DATA = json.loads((CONFIG_DIR / "skill_taxonomy.json").read_text(encoding="utf-8"))

# No institution tiers are assigned: the prototype has no verified, comparable source.
# Extend data/education_taxonomy.json only with documented source, methodology, date, geography and coverage.
_raw_institutions = TAXONOMY_DATA.get("institutions", [])
if isinstance(_raw_institutions, dict):
    INSTITUTION_REGISTRY = _raw_institutions
else:
    INSTITUTION_REGISTRY = {
        rec["name"]: rec for rec in _raw_institutions if isinstance(rec, dict) and rec.get("name")
    }
TAXONOMY_VERSION = TAXONOMY_DATA.get("taxonomy_version", "0.2.0-starter")
TAXONOMY_SOURCE = TAXONOMY_DATA.get("source")  # No external institution-classification source has been validated yet.

DEGREE_FAMILIES = {
    "computing_and_it": ["computer science", "computer engineering", "information technology", "software engineering", "b.tech cse", "btech cse", "b.e. cse", "bca", "mca", "computer applications"],
    "engineering_general": ["engineering", "b.tech", "btech", "b.e.", "bachelor of engineering", "mechanical engineering", "chemical engineering", "civil engineering", "electrical engineering", "electronics engineering"],
    "mathematics_statistics": ["mathematics", "statistics", "applied mathematics", "mathematical sciences"],
    "business_finance": ["business administration", "mba", "finance", "accounting", "commerce", "economics", "b.com", "management"],
    "science_research": ["physics", "chemistry", "biology", "biotechnology", "biochemistry", "environmental science"],
    "humanities_communication": ["english", "communication", "journalism", "psychology", "sociology", "humanities", "design", "arts"],
    "healthcare": ["medicine", "nursing", "pharmacy", "public health", "physiotherapy", "dentistry"],
}

SKILL_FAMILY_MAP = {
    "computing_and_it": ["python", "java", "c++", "c programming", "sql", "javascript", "git", "linux", "html", "css", "api", "software", "database", "cloud"],
    "data_analytics": ["data analysis", "pandas", "numpy", "power bi", "tableau", "excel", "statistics", "sql", "visualization", "dashboard"],
    "ai_ml": ["machine learning", "deep learning", "neural network", "tensorflow", "pytorch", "computer vision", "nlp", "artificial intelligence", "model training"],
    "business_finance": ["accounting", "financial", "budget", "forecast", "audit", "sales", "revenue", "crm", "business analysis"],
    "marketing_communications": ["marketing", "seo", "content", "social media", "campaign", "copywriting", "communication", "public relations"],
    "operations_project": ["operations", "project management", "process improvement", "logistics", "supply chain", "agile", "scrum", "coordination"],
    "people_hr": ["recruitment", "human resources", "hr", "onboarding", "employee relations", "training", "talent acquisition"],
    "research_quality": ["research", "literature review", "experiment", "quality assurance", "testing", "validation", "publication"],
    "design_product": ["figma", "ui", "ux", "wireframe", "prototype", "product design", "user research", "accessibility"],
    "customer_support": ["customer service", "customer support", "troubleshooting", "ticketing", "client relations", "help desk"],
}

DEPARTMENT_LABELS = {
    "computing_and_it": "Software / IT",
    "data_analytics": "Data Analytics / BI",
    "ai_ml": "AI / Machine Learning",
    "business_finance": "Business / Finance",
    "marketing_communications": "Marketing / Communications",
    "operations_project": "Operations / Project Management",
    "people_hr": "Human Resources / People Operations",
    "research_quality": "Research / Quality / Testing",
    "design_product": "Design / Product",
    "customer_support": "Customer Support / Client Services",
}

def education_taxonomy(text: str):
    low = text.lower()
    degree_family = "unknown"
    best_rank = (0, 0)
    for family, terms in DEGREE_FAMILIES.items():
        hits = [term for term in terms if re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", low)]
        if hits:
            rank = (len(hits), max(len(t) for t in hits))
            if rank > best_rank:
                best_rank = rank
                degree_family = family
    matched = []
    for canonical, record in sorted(INSTITUTION_REGISTRY.items(), key=lambda item: len(item[0]), reverse=True):
        aliases = [canonical, *record.get("aliases", [])]
        if any(re.search(r"(?<!\w)" + re.escape(alias.lower()) + r"(?!\w)", low) for alias in aliases):
            matched.append({"institution_match": record.get("name", canonical), **record})
    institution = matched[0] if matched else {"institution_match": None}
    return {"degree_family": degree_family,
            "institution": {"institution_match": institution.get("institution_match"),
                            "institution_type": institution.get("institution_type"),
                            "country": institution.get("country"), "location": institution.get("location"),
                            "classification_source": institution.get("source_url"),
                            "source_name": institution.get("source_name"),
                            "last_verified": institution.get("last_verified"),
                            "ranking_methodology": institution.get("ranking_methodology"),
                            "ranking_year": institution.get("ranking_year"),
                            "confidence": institution.get("confidence", "unknown"),
                            "used_in_p3_score": False},
            "taxonomy_version": TAXONOMY_VERSION,
            "taxonomy_source": TAXONOMY_SOURCE,
            "institution_taxonomy_status": "unclassified: no verified institution source configured" if not matched else "matched to locally configured registry; verify provenance",
            "caution": "Institution context is separate from degree relevance and does not add to or subtract from P3. Unknown means unclassified, not low quality. Degree family is a text heuristic and does not prove skill proficiency."}

def recommend_departments(text: str):
    low = text.lower()
    results = []
    for family, terms in SKILL_FAMILY_MAP.items():
        hits = [term for term in terms if re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", low)]
        if hits:
            results.append({"department": DEPARTMENT_LABELS[family], "signal_count": len(hits), "matched_signals": hits[:8]})
    results.sort(key=lambda x: (-x["signal_count"], x["department"]))
    return {"suggestions": results[:3], "note": "Exploratory CV-keyword suggestions only—not an actual assignment or validated aptitude test. Preferences and human review are needed."}


def infer_skill_hierarchy(text: str, detected_skills: list[str] | None = None) -> dict:
    """Infer parent skill categories and broader capabilities from concrete CV tools/terms."""
    low = (text or "").lower()
    detected_low = {s.lower() for s in (detected_skills or [])}
    parents = []
    capabilities: dict[str, set[str]] = {}
    inferred_terms: set[str] = set()

    for node in SKILL_TAXONOMY_DATA.get("nodes", []):
        matched_children = []
        for child in node.get("children", []):
            c_low = child.lower()
            if c_low in detected_low or re.search(r"(?<!\w)" + re.escape(c_low) + r"(?!\w)", low):
                matched_children.append(child)
        if matched_children:
            parent = node["parent"]
            capability = node["capability"]
            parents.append({
                "id": node["id"],
                "parent_category": parent,
                "capability": capability,
                "matched_children": matched_children,
                "provenance": f"{parent} (via {', '.join(matched_children[:4])})",
            })
            capabilities.setdefault(capability, set()).update(matched_children)
            inferred_terms.add(parent.lower())
            inferred_terms.add(capability.lower())

    cap_summary = [
        {"capability": cap, "supporting_skills": sorted(skills)}
        for cap, skills in sorted(capabilities.items())
    ]
    return {
        "taxonomy_version": SKILL_TAXONOMY_DATA.get("version", "1.0.0"),
        "parent_categories": parents,
        "capabilities": cap_summary,
        "inferred_labels": sorted(inferred_terms),
        "note": "Hierarchical capability inference maps specific tools to broader categories with explicit provenance; review context manually.",
    }
