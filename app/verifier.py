"""SSRF-safe verification of candidate project links (GitHub repositories, profiles, and live demos)."""
from __future__ import annotations

import ipaddress
import os
import re
import socket
from urllib.parse import urlparse

import httpx

_URL_SCAN_RE = re.compile(
    r"(?:https?://[^\s,;|<>\"'()]+|(?:www\.)?github\.com/[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.-]+)?)",
    re.I,
)
_GITHUB_RESERVED_OWNERS = {
    "about", "apps", "collections", "enterprise", "explore", "features",
    "issues", "login", "marketplace", "notifications", "orgs", "pricing",
    "pulls", "search", "settings", "sponsors", "topics", "trending",
}
_SOCIAL_SKIP_HOSTS = {
    "linkedin.com", "www.linkedin.com", "twitter.com", "x.com",
    "facebook.com", "instagram.com", "youtube.com", "youtu.be",
}
_LANG_TO_CANONICAL = {
    "python": "python",
    "javascript": "javascript",
    "typescript": "typescript",
    "java": "java",
    "c++": "c++",
    "c#": "c#",
    "sql": "sql",
    "plpgsql": "sql",
    "tsql": "sql",
    "html": "html",
    "css": "css",
    "scss": "css",
    "dockerfile": "docker",
    "shell": "linux",
    "jupyter notebook": "python",
}
_MANIFEST_TO_SKILL = {
    "dockerfile": "docker",
    "docker-compose.yml": "docker",
    "docker-compose.yaml": "docker",
    "requirements.txt": "python",
    "pyproject.toml": "python",
    "package.json": "javascript",
    "tsconfig.json": "typescript",
}


def _normalize_url(raw: str) -> str:
    cleaned = raw.strip().rstrip(".,);:!?")
    if cleaned.lower().startswith("www."):
        cleaned = "https://" + cleaned
    elif not cleaned.lower().startswith(("http://", "https://")):
        cleaned = "https://" + cleaned
    return cleaned


def extract_project_links(text: str) -> dict:
    """Extract unique GitHub repos, GitHub profiles, and live demo URLs from CV text."""
    github_repos: list[dict] = []
    github_profiles: list[dict] = []
    live_urls: list[str] = []
    seen_repos: set[str] = set()
    seen_profiles: set[str] = set()
    seen_live: set[str] = set()

    for match in _URL_SCAN_RE.findall(text or ""):
        url = _normalize_url(match)
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if not host:
            continue
        if host in ("github.com", "www.github.com"):
            parts = [p for p in parsed.path.split("/") if p]
            if not parts:
                continue
            owner = parts[0]
            if owner.lower() in _GITHUB_RESERVED_OWNERS:
                continue
            if len(parts) >= 2:
                repo = re.sub(r"\.git$", "", parts[1], flags=re.I)
                key = f"{owner.lower()}/{repo.lower()}"
                if key not in seen_repos and repo:
                    seen_repos.add(key)
                    github_repos.append({
                        "owner": owner,
                        "repo": repo,
                        "url": f"https://github.com/{owner}/{repo}",
                    })
            else:
                key = owner.lower()
                if key not in seen_profiles:
                    seen_profiles.add(key)
                    github_profiles.append({
                        "owner": owner,
                        "url": f"https://github.com/{owner}",
                    })
        elif host not in _SOCIAL_SKIP_HOSTS:
            if url not in seen_live:
                seen_live.add(url)
                live_urls.append(url)

    return {
        "github_repos": github_repos[:4],
        "github_profiles": github_profiles[:2],
        "live_urls": live_urls[:3],
    }


def _is_ip_public(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def is_safe_public_url(url: str) -> tuple[bool, str]:
    """Validate URL scheme/port and ensure DNS resolves only to public IP addresses (SSRF guard)."""
    try:
        parsed = urlparse(url)
    except Exception:
        return False, "Malformed URL"
    if parsed.scheme.lower() not in ("http", "https"):
        return False, "Unsupported URL scheme"
    host = (parsed.hostname or "").strip().lower()
    if not host or host == "localhost" or host.endswith((".local", ".internal", ".localhost")):
        return False, "Blocked local or internal hostname"
    if parsed.port not in (None, 80, 443):
        return False, "Blocked non-standard port"
    # Reject raw private IP literals directly
    try:
        ipaddress.ip_address(host)
        if not _is_ip_public(host):
            return False, "Blocked non-public IP address"
        return True, "ok"
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror:
        return False, "Could not resolve hostname"
    if not infos:
        return False, "No DNS records found"
    for info in infos:
        addr = info[4][0]
        if not _is_ip_public(addr):
            return False, "Hostname resolves to a non-public IP address"
    return True, "ok"


def _github_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "cv-evaluator-verifier/1.0",
    }
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _author_matches_candidate(commits: list[dict], owner: str, candidate_name: str | None, candidate_email: str | None) -> bool:
    name_tokens = [
        t.lower()
        for t in re.split(r"\s+", (candidate_name or "").strip())
        if len(t) >= 3
    ]
    email_low = (candidate_email or "").strip().lower()
    owner_low = owner.lower()
    for c in commits:
        author_obj = c.get("author") or {}
        commit_author = ((c.get("commit") or {}).get("author") or {})
        login = (author_obj.get("login") or "").lower()
        c_name = (commit_author.get("name") or "").lower()
        c_email = (commit_author.get("email") or "").lower()
        if email_low and c_email == email_low:
            return True
        if login and login == owner_low:
            return True
        if name_tokens and all(tok in c_name for tok in name_tokens):
            return True
    return False


def _inspect_github_repo(client: httpx.Client, owner: str, repo: str, headers: dict[str, str], candidate_name: str | None, candidate_email: str | None) -> dict:
    base = f"https://api.github.com/repos/{owner}/{repo}"
    entry = {
        "url": f"https://github.com/{owner}/{repo}",
        "full_name": f"{owner}/{repo}",
        "status": "error",
        "verified": False,
        "is_fork": None,
        "stars": 0,
        "languages": [],
        "language_breakdown": {},
        "signals": {},
        "recent_commits_sampled": 0,
        "author_match_hint": "unconfirmed",
        "error": None,
    }
    try:
        res = client.get(base, headers=headers)
        if res.status_code == 404:
            entry["status"] = "not_found"
            entry["error"] = "Repository not found or private."
            return entry
        if res.status_code in (403, 429):
            entry["status"] = "rate_limited"
            entry["error"] = "GitHub API rate limit reached; set GITHUB_TOKEN for higher limits."
            return entry
        if res.status_code != 200:
            entry["error"] = f"GitHub API returned HTTP {res.status_code}"
            return entry
        meta = res.json()
        entry["status"] = "verified"
        entry["verified"] = True
        entry["full_name"] = meta.get("full_name", entry["full_name"])
        entry["description"] = meta.get("description") or ""
        entry["is_fork"] = bool(meta.get("fork"))
        entry["archived"] = bool(meta.get("archived"))
        entry["stars"] = int(meta.get("stargazers_count") or 0)
        entry["forks"] = int(meta.get("forks_count") or 0)
        entry["pushed_at"] = meta.get("pushed_at")
        entry["topics"] = list(meta.get("topics") or [])[:10]

        lang_res = client.get(f"{base}/languages", headers=headers)
        if lang_res.status_code == 200:
            lang_bytes = lang_res.json() or {}
            total_b = sum(lang_bytes.values()) or 1
            entry["languages"] = list(lang_bytes.keys())
            entry["language_breakdown"] = {
                k: round(100 * v / total_b, 1) for k, v in lang_bytes.items()
            }
        elif meta.get("language"):
            entry["languages"] = [meta["language"]]

        contents_res = client.get(f"{base}/contents/", headers=headers)
        signals = {
            "has_readme": False,
            "has_tests": False,
            "has_ci": False,
            "has_docker": False,
            "manifests": [],
        }
        if contents_res.status_code == 200 and isinstance(contents_res.json(), list):
            names = [str(item.get("name", "")) for item in contents_res.json()]
            low_names = {n.lower(): n for n in names}
            signals["has_readme"] = any(n.startswith("readme") for n in low_names)
            signals["has_tests"] = any(n in ("test", "tests", "__tests__", "spec", "pytest.ini") for n in low_names)
            signals["has_ci"] = ".github" in low_names or ".gitlab-ci.yml" in low_names
            signals["has_docker"] = any(n in ("dockerfile", "docker-compose.yml", "docker-compose.yaml") for n in low_names)
            signals["manifests"] = [
                low_names[k] for k in ("package.json", "requirements.txt", "pyproject.toml", "pom.xml", "go.mod", "cargo.toml", "dockerfile")
                if k in low_names
            ]
        entry["signals"] = signals

        commits_res = client.get(f"{base}/commits?per_page=10", headers=headers)
        if commits_res.status_code == 200 and isinstance(commits_res.json(), list):
            commits = commits_res.json()
            entry["recent_commits_sampled"] = len(commits)
            if _author_matches_candidate(commits, owner, candidate_name, candidate_email):
                entry["author_match_hint"] = "matched_name_or_handle"
        return entry
    except httpx.HTTPError as exc:
        entry["error"] = f"Network error: {exc}"
        return entry


def _inspect_github_profile(client: httpx.Client, owner: str, headers: dict[str, str]) -> dict:
    entry = {
        "url": f"https://github.com/{owner}",
        "owner": owner,
        "status": "error",
        "verified": False,
        "public_repos": 0,
        "original_repos_sampled": 0,
        "languages": [],
        "error": None,
    }
    try:
        u_res = client.get(f"https://api.github.com/users/{owner}", headers=headers)
        if u_res.status_code == 404:
            entry["status"] = "not_found"
            entry["error"] = "GitHub user profile not found."
            return entry
        if u_res.status_code in (403, 429):
            entry["status"] = "rate_limited"
            entry["error"] = "GitHub API rate limit reached."
            return entry
        if u_res.status_code != 200:
            entry["error"] = f"GitHub API returned HTTP {u_res.status_code}"
            return entry
        udata = u_res.json()
        entry["status"] = "verified"
        entry["verified"] = True
        entry["public_repos"] = int(udata.get("public_repos") or 0)
        entry["followers"] = int(udata.get("followers") or 0)

        r_res = client.get(f"https://api.github.com/users/{owner}/repos?sort=pushed&per_page=6&type=owner", headers=headers)
        if r_res.status_code == 200 and isinstance(r_res.json(), list):
            repos = [r for r in r_res.json() if not r.get("fork")]
            entry["original_repos_sampled"] = len(repos)
            langs = []
            for r in repos:
                lang = r.get("language")
                if lang and lang not in langs:
                    langs.append(lang)
            entry["languages"] = langs
        return entry
    except httpx.HTTPError as exc:
        entry["error"] = f"Network error: {exc}"
        return entry


def _check_live_url(client: httpx.Client, url: str) -> dict:
    ok, reason = is_safe_public_url(url)
    if not ok:
        return {"url": url, "status": "blocked", "reachable": False, "http_status": None, "reason": reason}
    try:
        res = client.head(url, headers={"User-Agent": "cv-evaluator-verifier/1.0"})
        if res.status_code == 405:
            res = client.get(url, headers={"User-Agent": "cv-evaluator-verifier/1.0"})
        reachable = 200 <= res.status_code < 400
        return {"url": url, "status": "reachable" if reachable else "unreachable", "reachable": reachable, "http_status": res.status_code}
    except httpx.HTTPError as exc:
        return {"url": url, "status": "unreachable", "reachable": False, "http_status": None, "reason": str(exc)}


def verify_project_links(
    cv_text: str,
    claimed_skills: list[str] | None = None,
    candidate_name: str | None = None,
    candidate_email: str | None = None,
    client: httpx.Client | None = None,
) -> dict:
    """Verify project/portfolio URLs in a CV and cross-check repository evidence against claimed skills."""
    extracted = extract_project_links(cv_text)
    total_links = len(extracted["github_repos"]) + len(extracted["github_profiles"]) + len(extracted["live_urls"])
    if total_links == 0:
        return {
            "links_found_count": 0,
            "github_repos": [],
            "github_profiles": [],
            "live_urls": [],
            "corroborated_skills": [],
            "uncorroborated_claimed_skills": list(claimed_skills or []),
            "additional_repo_skills": [],
            "verification_score": None,
            "included_in_ahp_score": False,
            "note": "No GitHub or project URLs were detected in the CV text.",
        }

    headers = _github_headers()
    own_client = client is None
    active_client = client or httpx.Client(timeout=5.0, follow_redirects=False)
    try:
        repo_results = [
            _inspect_github_repo(active_client, r["owner"], r["repo"], headers, candidate_name, candidate_email)
            for r in extracted["github_repos"]
        ]
        profile_results = [
            _inspect_github_profile(active_client, p["owner"], headers)
            for p in extracted["github_profiles"]
        ]
        live_results = [_check_live_url(active_client, u) for u in extracted["live_urls"]]
    finally:
        if own_client:
            active_client.close()

    repo_skill_set: set[str] = set()
    for r in repo_results:
        if not r.get("verified"):
            continue
        for lang in r.get("languages") or []:
            canon = _LANG_TO_CANONICAL.get(lang.lower(), lang.lower())
            repo_skill_set.add(canon)
        for topic in r.get("topics") or []:
            repo_skill_set.add(topic.lower())
        for m in (r.get("signals") or {}).get("manifests") or []:
            mapped = _MANIFEST_TO_SKILL.get(m.lower())
            if mapped:
                repo_skill_set.add(mapped)
        if (r.get("signals") or {}).get("has_tests"):
            repo_skill_set.add("testing")
            repo_skill_set.add("quality assurance")
        if (r.get("signals") or {}).get("has_ci"):
            repo_skill_set.add("ci/cd")
    for p in profile_results:
        if p.get("verified"):
            for lang in p.get("languages") or []:
                repo_skill_set.add(_LANG_TO_CANONICAL.get(lang.lower(), lang.lower()))

    claimed_list = list(claimed_skills or [])
    corroborated = [s for s in claimed_list if s.lower() in repo_skill_set]
    uncorroborated = [s for s in claimed_list if s.lower() not in repo_skill_set]
    claimed_lower = {s.lower() for s in claimed_list}
    additional = sorted(s for s in repo_skill_set if s not in claimed_lower)

    verified_repos = [r for r in repo_results if r.get("verified")]
    original_repos = [r for r in verified_repos if not r.get("is_fork")]
    verified_profiles = [p for p in profile_results if p.get("verified")]
    reachable_live = [u for u in live_results if u.get("reachable")]

    # Compute an informational 0-100 project-verification completeness indicator (not an AHP score).
    points = 0.0
    if verified_repos or verified_profiles:
        points += 30.0
    if original_repos or any(p.get("original_repos_sampled", 0) > 0 for p in verified_profiles):
        points += 20.0
    if any((r.get("signals") or {}).get("has_readme") for r in verified_repos):
        points += 15.0
    if any((r.get("signals") or {}).get("has_tests") or (r.get("signals") or {}).get("has_ci") for r in verified_repos):
        points += 15.0
    if corroborated:
        points += min(20.0, 10.0 * len(corroborated))
    elif reachable_live:
        points += 10.0

    return {
        "links_found_count": total_links,
        "verified_repo_count": len(verified_repos),
        "original_repo_count": len(original_repos),
        "verified_profile_count": len(verified_profiles),
        "reachable_live_count": len(reachable_live),
        "github_repos": repo_results,
        "github_profiles": profile_results,
        "live_urls": live_results,
        "corroborated_skills": corroborated,
        "uncorroborated_claimed_skills": uncorroborated,
        "additional_repo_skills": additional[:12],
        "verification_score": round(min(100.0, points), 1),
        "included_in_ahp_score": False,
        "note": (
            "Public repository inspection corroborates language, commit, and engineering-hygiene signals. "
            "Uncorroborated skills may come from private/work projects; verify authorship manually."
        ),
    }
