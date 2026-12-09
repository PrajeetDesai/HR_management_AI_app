"""
Resume screening: score candidates against a job (0-100) with reasons.

score = 40% must-have skills coverage
      + 25% text similarity between JD and resume (scikit-learn TF-IDF cosine)
      + 15% experience vs the job minimum
      + 10% location fit
      + 10% nice-to-have skills

Scores only *rank and explain*. They never move a candidate - shortlisting
and rejection are always a human decision.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import linear_kernel

from app.services.recruitment.parsing import find_skills, normalize_city

WEIGHTS = {"must_have": 0.40, "similarity": 0.25, "experience": 0.15, "location": 0.10, "preferred": 0.10}
SIMILARITY_FULL_MARKS = 0.35  # TF-IDF cosine at/above this counts as a perfect text match


@dataclass
class ScoreResult:
    score: float
    details: dict


def job_text(job) -> str:
    required = " ".join(job.skills_required or [])
    preferred = " ".join(job.skills_preferred or [])
    # Required skills are repeated so they weigh more in TF-IDF.
    return f"{job.title} {job.title} {required} {required} {preferred} {job.description or ''}"


def candidate_text(c) -> str:
    base = c.resume_text or ""
    extra = f"{c.current_title or ''} {' '.join(c.skills or [])} {' '.join(c.education or [])}"
    return f"{base} {extra}".strip() or (c.full_name or "")


def similarities(jd: str, docs: list[str]) -> list[float]:
    """TF-IDF cosine similarity of each doc to the JD."""
    if not docs:
        return []
    try:
        vec = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), sublinear_tf=True, min_df=1, token_pattern=r"(?u)\b[\w+#.]{2,}\b")
        matrix = vec.fit_transform([jd, *docs])
    except ValueError:  # empty vocabulary (e.g. blank texts)
        return [0.0] * len(docs)
    return [float(x) for x in linear_kernel(matrix[0:1], matrix[1:]).ravel()]


def _skill_set(candidate, dictionary, read_resume: bool = True) -> set[str]:
    found = set(candidate.skills or [])
    if read_resume and candidate.resume_text:
        found |= set(find_skills(candidate.resume_text, dictionary))
    return {s.lower() for s in found}


def _fmt_years(v: float) -> str:
    return f"{v:g} yr" + ("" if v == 1 else "s")


def score_one(job, candidate, similarity: float, dictionary, read_resume: bool = True) -> ScoreResult:
    have = _skill_set(candidate, dictionary, read_resume)
    required = list(job.skills_required or [])
    preferred = list(job.skills_preferred or [])
    matched = [s for s in required if s.lower() in have]
    missing = [s for s in required if s.lower() not in have]
    pref_matched = [s for s in preferred if s.lower() in have]
    must_cov = len(matched) / len(required) if required else 1.0
    pref_cov = len(pref_matched) / len(preferred) if preferred else 1.0
    reasons: list[str] = []

    if required:
        reasons.append(f"Has {len(matched)} of {len(required)} must-have skills" + (f" (missing: {', '.join(missing)})" if missing else ""))

    exp = candidate.total_experience
    need = job.experience_min or 0
    if exp is None:
        exp_score, exp_ok = 0.5, None
        reasons.append("Experience not stated")
    elif exp >= need:
        exp_ok = True
        exp_score = 1.0
        if job.experience_max and exp > job.experience_max + 3:
            exp_score = 0.8
            reasons.append(f"{_fmt_years(exp)} experience - above the {_fmt_years(job.experience_max)} range")
        else:
            reasons.append(f"{_fmt_years(exp)} experience meets the {_fmt_years(need)} minimum")
    else:
        exp_ok = False
        exp_score = max(0.0, exp / need) if need else 1.0
        reasons.append(f"{_fmt_years(exp)} experience is below the {_fmt_years(need)} minimum")

    job_city = normalize_city(job.location) if job.location else None
    cand_city = normalize_city(candidate.location) if candidate.location else None
    if job.remote_ok or not job_city:
        loc_score, loc_ok = 1.0, True
        reasons.append("Location flexible (remote allowed)" if job.remote_ok else "No location requirement")
    elif not cand_city:
        loc_score, loc_ok = 0.5, None
        reasons.append("Candidate location not stated")
    elif cand_city.lower() == job_city.lower() or cand_city == "Remote" and job.remote_ok:
        loc_score, loc_ok = 1.0, True
        reasons.append(f"Based in {cand_city} (job location)")
    else:
        loc_score, loc_ok = 0.0, False
        reasons.append(f"Based in {cand_city}; job is in {job_city}")

    sim_score = min(1.0, similarity / SIMILARITY_FULL_MARKS)
    reasons.append(f"Resume text matches the job description {round(sim_score * 100)}%")
    if preferred:
        reasons.append(f"Has {len(pref_matched)} of {len(preferred)} nice-to-have skills")

    total = (WEIGHTS["must_have"] * must_cov + WEIGHTS["similarity"] * sim_score + WEIGHTS["experience"] * exp_score
             + WEIGHTS["location"] * loc_score + WEIGHTS["preferred"] * pref_cov)
    return ScoreResult(round(total * 100, 1), {
        "must_have": {"matched": matched, "missing": missing, "coverage": round(must_cov, 3)},
        "preferred": {"matched": pref_matched, "coverage": round(pref_cov, 3)},
        "experience": {"years": exp, "minimum": need, "ok": exp_ok},
        "location": {"candidate": cand_city, "job": job_city, "remote_ok": bool(job.remote_ok), "ok": loc_ok},
        "similarity": round(similarity, 4),
        "components": {"must_have": round(must_cov, 3), "similarity": round(sim_score, 3), "experience": round(exp_score, 3),
                       "location": round(loc_score, 3), "preferred": round(pref_cov, 3)},
        "weights": WEIGHTS,
        "reasons": reasons,
    })


def shortlist(job, pool: Iterable, size: int = 300) -> list[int]:
    """
    Ids of the candidates worth a full comparison, when there are more than `size`: the best by stored skills,
    experience and location. Reading and comparing thousands of resumes would take far too long.
    """
    pool = list(pool)
    if len(pool) <= size:
        return [c.id for c in pool]
    return [c.id for c in sorted(pool, key=lambda c: -score_one(job, c, 0.0, [], read_resume=False).score)[:size]]


def score_candidates(job, candidates: Iterable, dictionary) -> dict[int, ScoreResult]:
    """Score many candidates in one TF-IDF pass. Returns {candidate_id: ScoreResult}."""
    candidates = list(candidates)
    dictionary = list(dictionary)
    sims = similarities(job_text(job), [candidate_text(c) for c in candidates])
    return {c.id: score_one(job, c, s, dictionary) for c, s in zip(candidates, sims)}
