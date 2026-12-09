"""
Employee Relations logic.

sentiment / topics    vaderSentiment on survey comments + a keyword topic summary (6.1)
classify_grievance    TF-IDF + Logistic Regression trained on labelled examples (seeded + HR corrections),
                      keyword rules as the fallback; safety/harassment words raise priority (6.3)
rate                  appraisal score from KPI and competency scores with configurable weights and bands (6.6)
increments            proposals through the `increment_approval` workflow; approval updates the salary structure (6.7)
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
from collections import Counter

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError
from app.db.base import utcnow
from app.models.employee import Employee
from app.models.relations import GrievanceExample, IncrementProposal
from app.services import approval_engine as approvals

logger = logging.getLogger(__name__)


def private_key(purpose: str, user_id: int, scope: int | str = "") -> str:
    """Stable, non-reversible key (HMAC) - lets us stop double answers / show 'my' anonymous records without storing who."""
    return hmac.new(settings.jwt_secret_key.encode(), f"{purpose}:{scope}:{user_id}".encode(), hashlib.sha256).hexdigest()


# ---------------------------------------------------------------------------
# Sentiment & topics (6.1)
# ---------------------------------------------------------------------------
_analyzer = None


def sentiment(text: str) -> float:
    global _analyzer
    if _analyzer is None:
        from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

        _analyzer = SentimentIntensityAnalyzer()
    return round(_analyzer.polarity_scores(text or "")["compound"], 3)


def sentiment_label(compound: float) -> str:
    return "positive" if compound >= 0.05 else "negative" if compound <= -0.05 else "neutral"


STOPWORDS = set("""a an the and or but if then so to of in on at for with from by about as is are was were be been being it its this that these those
i me my we our you your he she they them their his her not no yes very more most much many some any all can could would should will just also
have has had do does did really too than there here what which who whom when where why how get got make made feel felt team work company need needs better
""".split())


def topics(comments: list[str], top: int = 8) -> list[dict]:
    """Most frequent meaningful words and two-word phrases, with the average sentiment of comments mentioning them."""
    words: Counter = Counter()
    per_term: dict[str, list[float]] = {}
    for c in comments:
        tokens = [t for t in re.findall(r"[a-z][a-z'-]{2,}", c.lower()) if t not in STOPWORDS]
        terms = set(tokens) | {f"{a} {b}" for a, b in zip(tokens, tokens[1:])}
        s = sentiment(c)
        for t in terms:
            words[t] += 1
            per_term.setdefault(t, []).append(s)
    # prefer phrases over their single words when equally common
    ranked = sorted(words.items(), key=lambda kv: (-kv[1], -len(kv[0].split()), kv[0]))
    out, used = [], set()
    for term, n in ranked:
        if n < 2 or len(out) >= top:
            continue
        if any(term in u or u in term for u in used):
            continue
        used.add(term)
        avg = sum(per_term[term]) / len(per_term[term])
        out.append({"term": term, "mentions": n, "sentiment": round(avg, 2), "label": sentiment_label(avg)})
    return out


# ---------------------------------------------------------------------------
# Grievance classification (6.3)
# ---------------------------------------------------------------------------
CATEGORIES = ["harassment", "discrimination", "compensation", "workload", "manager_conflict", "safety", "facilities", "policy", "other"]
PRIORITIES = ["high", "medium", "low"]
RULES = {
    "harassment": ["harass", "bully", "inappropriate", "touch", "abuse", "threat", "intimidat", "sexual", "stalk", "insult"],
    "discrimination": ["discriminat", "bias", "caste", "religion", "gender", "racist", "pregnan", "disabilit", "unfair because"],
    "compensation": ["salary", "pay", "bonus", "reimburse", "increment", "payslip", "overtime pay", "allowance", "deduction", "arrear"],
    "workload": ["workload", "overtime", "long hours", "weekend", "burnout", "deadline", "too much work", "understaffed", "leave denied"],
    "manager_conflict": ["manager", "supervisor", "team lead", "boss", "reporting", "micromanag", "favourit", "favorit"],
    "safety": ["safety", "unsafe", "injur", "fire", "accident", "hazard", "helmet", "electric", "chemical", "first aid", "gas", "leak",
               "smoke", "boiler", "spark", "collapse"],
    "facilities": ["air condition", " ac ", "washroom", "toilet", "canteen", "food", "parking", "wifi", "chair", "cab", "transport", "water"],
    "policy": ["policy", "leave policy", "attendance policy", "wfh", "work from home", "dress code", "rule", "notice period", "transfer"],
}
URGENT = ["harass", "sexual", "threat", "violence", "unsafe", "injur", "fire", "abuse", "suicid", "assault", "stalk", "gas leak", "smoke"]
HIGH_RISK = ("harassment", "safety", "discrimination")
LOW_HINTS = ["suggest", "would be nice", "minor", "small issue", "request", "please consider"]
MIN_CONFIDENCE = 0.35

_model_cache: dict = {"key": None, "category": None, "priority": None}


def rule_based(text: str) -> tuple[str, str]:
    t = f" {text.lower()} "
    scores = {c: sum(t.count(k) for k in kws) for c, kws in RULES.items()}
    category = max(scores, key=lambda c: (scores[c], -CATEGORIES.index(c))) if any(scores.values()) else "other"
    if any(k in t for k in URGENT) or category in ("harassment", "safety", "discrimination"):
        priority = "high"
    elif any(k in t for k in LOW_HINTS) or category == "facilities":
        priority = "low"
    else:
        priority = "medium"
    return category, priority


def _train(db: Session):
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline

    rows = db.execute(select(GrievanceExample.text, GrievanceExample.category, GrievanceExample.priority)).all()
    key = (len(rows), db.scalar(select(func.max(GrievanceExample.updated_at))))
    if _model_cache["key"] == key:
        return _model_cache["category"], _model_cache["priority"]
    texts = [r[0] for r in rows]

    def fit(labels):
        if len(set(labels)) < 2:
            return None
        return make_pipeline(TfidfVectorizer(ngram_range=(1, 2), min_df=1, sublinear_tf=True, stop_words="english"),
                             LogisticRegression(max_iter=1000, C=4.0, class_weight="balanced")).fit(texts, labels)

    cat, pri = (fit([r[1] for r in rows]), fit([r[2] for r in rows])) if len(rows) >= 10 else (None, None)
    _model_cache.update(key=key, category=cat, priority=pri)
    return cat, pri


def classify_grievance(db: Session, text: str) -> dict:
    """{category, priority, confidence, method: model|rules, scores: top categories}."""
    rule_cat, rule_pri = rule_based(text)
    try:
        cat_model, pri_model = _train(db)
    except Exception as exc:  # noqa: BLE001 - classification must never block filing a grievance
        logger.warning("Grievance model unavailable", extra={"error": str(exc)})
        cat_model = pri_model = None
    if cat_model is None:
        return {"category": rule_cat, "priority": rule_pri, "confidence": None, "method": "rules", "scores": []}
    probs = cat_model.predict_proba([text])[0]
    classes = list(cat_model.classes_)
    order = sorted(range(len(classes)), key=lambda i: -probs[i])
    best, conf = classes[order[0]], float(probs[order[0]])
    scores = [{"category": classes[i], "probability": round(float(probs[i]), 3)} for i in order[:3]]
    if conf < MIN_CONFIDENCE or (rule_cat in HIGH_RISK and best != rule_cat):
        # low confidence, or keywords point to a safety / harassment / discrimination case the model missed:
        # never let the model talk a serious report down
        return {"category": rule_cat, "priority": rule_pri, "confidence": round(conf, 3), "method": "rules", "scores": scores}
    priority = pri_model.predict([text])[0] if pri_model is not None else rule_pri
    if rule_pri == "high" and any(k in text.lower() for k in URGENT):
        priority = "high"  # never let the model downgrade a safety / harassment report
    return {"category": best, "priority": priority, "confidence": round(conf, 3), "method": "model", "scores": scores}


# ---------------------------------------------------------------------------
# Appraisal rating (6.6)
# ---------------------------------------------------------------------------
DEFAULT_WEIGHTS = {"kpi": 70, "competency": 30, "self_share": 0}
DEFAULT_BANDS = [{"min": 4.5, "label": "Outstanding", "increment": 15}, {"min": 3.75, "label": "Exceeds expectations", "increment": 10},
                 {"min": 3.0, "label": "Meets expectations", "increment": 6}, {"min": 2.0, "label": "Needs improvement", "increment": 2},
                 {"min": 0, "label": "Unsatisfactory", "increment": 0}]
DEFAULT_COMPETENCIES = ["Communication", "Teamwork", "Ownership", "Problem solving"]


def validate_weights(weights: dict, bands: list) -> None:
    if weights.get("kpi", 0) < 0 or weights.get("competency", 0) < 0 or weights.get("kpi", 0) + weights.get("competency", 0) <= 0:
        raise AppError("KPI and competency weights must be positive and not both zero.", code="bad_weights")
    if not 0 <= weights.get("self_share", 0) <= 100:
        raise AppError("Self-assessment share must be 0-100%.", code="bad_weights")
    if not bands or min(b["min"] for b in bands) > 1:
        raise AppError("Rating bands must cover the lowest scores (add a band from 0).", code="bad_bands")


def rate(kpis: list[dict], self_scores: dict, manager_scores: dict, competency_scores: dict, weights: dict, bands: list) -> dict:
    """
    KPI part   = sum(kpi_score x kpi_weight) / sum(kpi_weight), where kpi_score blends manager and self:
                 manager x (1 - self_share) + self x self_share (self only if the manager left it blank).
    Competency = average of the manager's competency scores.
    Final      = (KPI part x w_kpi + competency x w_comp) / (w_kpi + w_comp); a part with no scores is left out.
    Band       = the highest band whose `min` <= final (bands are 1-5 scale).
    """
    w = {**DEFAULT_WEIGHTS, **(weights or {})}
    share = w["self_share"] / 100
    num = den = 0.0
    per_kpi = []
    for k in kpis:
        kid = str(k["id"])
        m, s = manager_scores.get(kid), self_scores.get(kid)
        if m is None and s is None:
            continue
        score = (m * (1 - share) + (s if s is not None else m) * share) if m is not None else s
        num += score * k["weight"]
        den += k["weight"]
        per_kpi.append({"id": k["id"], "name": k["name"], "weight": k["weight"], "score": round(score, 2)})
    kpi_part = num / den if den else None
    comp_vals = [v for v in competency_scores.values() if v is not None]
    comp_part = sum(comp_vals) / len(comp_vals) if comp_vals else None
    parts = [(kpi_part, w["kpi"]), (comp_part, w["competency"])]
    used = [(v, wt) for v, wt in parts if v is not None and wt > 0]
    if not used:
        return {"score": None, "rating": None, "increment": None, "kpi_score": None, "competency_score": None, "kpis": per_kpi}
    final = round(sum(v * wt for v, wt in used) / sum(wt for _, wt in used), 2)
    band = next(b for b in sorted(bands, key=lambda b: -b["min"]) if final >= b["min"])
    return {"score": final, "rating": band["label"], "increment": band.get("increment"),
            "kpi_score": round(kpi_part, 2) if kpi_part is not None else None,
            "competency_score": round(comp_part, 2) if comp_part is not None else None, "kpis": per_kpi}


# ---------------------------------------------------------------------------
# Increments (6.7)
# ---------------------------------------------------------------------------
def current_ctc(emp: Employee) -> int:
    s = emp.salary_structure or {}
    if s.get("ctc_annual"):
        return int(round(float(s["ctc_annual"])))
    monthly = sum(float(s.get(k) or 0) for k in ("basic", "hra", "special_allowance", "other_allowances"))
    return int(round(monthly * 12))


def scaled_structure(structure: dict, new_ctc: int) -> dict:
    """Scale every monthly component by new/old CTC; keep employer PF within the statutory 12% of basic (max 1,800)."""
    s = dict(structure or {})
    old = float(s.get("ctc_annual") or 0) or sum(float(s.get(k) or 0) for k in ("basic", "hra", "special_allowance", "other_allowances")) * 12
    factor = new_ctc / old if old else 1
    for k in ("basic", "hra", "special_allowance", "other_allowances"):
        if s.get(k) is not None:
            s[k] = round(float(s[k]) * factor)
    if not old or not any(s.get(k) for k in ("basic", "hra", "special_allowance", "other_allowances")):
        monthly = new_ctc / 12
        s.update({"basic": round(monthly * 0.4), "hra": round(monthly * 0.2), "special_allowance": round(monthly * 0.35),
                  "other_allowances": round(monthly * 0.05)})
    if "pf_employer" in s:
        s["pf_employer"] = min(1800, round(float(s["basic"]) * 0.12))
    s["ctc_annual"] = new_ctc
    s.setdefault("currency", "INR")
    return s


def propose_increment(db: Session, user, emp: Employee, data: dict, manager_user_id: int | None) -> IncrementProposal:
    if not emp.salary_structure:
        raise AppError("This employee has no salary structure yet.", code="no_salary")
    if db.scalar(select(IncrementProposal.id).where(IncrementProposal.employee_id == emp.id, IncrementProposal.status == "pending")):
        raise AppError("There is already a pending increment for this employee.", code="duplicate")
    pct = float(data["percent"])
    if not -50 <= pct <= 100:
        raise AppError("Increment must be between -50% and 100%.", code="bad_percent")
    cur = current_ctc(emp)
    prop = IncrementProposal(employee_id=emp.id, appraisal_id=data.get("appraisal_id"), current_ctc=cur, percent=pct,
                             proposed_ctc=int(round(cur * (1 + pct / 100))), effective_date=data["effective_date"],
                             reason=data.get("reason") or "", status="pending", created_by_id=user.id)
    db.add(prop)
    db.flush()
    req = approvals.submit(db, "increment_approval", requester=user, entity_type="increment", entity_id=prop.id,
                           title=f"Increment: {emp.full_name} +{pct:g}%",
                           payload={"employee": f"{emp.full_name} ({emp.employee_code})", "increment": f"{pct:g}%",
                                    "effective": data["effective_date"].isoformat(), "reason": prop.reason or "-"},
                           approver_context={"employee_manager": manager_user_id})
    prop.approval_request_id = req.id
    if req.status == "approved":
        apply_increment(db, prop)
    db.flush()
    return prop


def apply_increment(db: Session, prop: IncrementProposal) -> None:
    emp = prop.employee
    emp.salary_structure = scaled_structure(emp.salary_structure, prop.proposed_ctc)  # encrypted column; audit masks it
    prop.status, prop.applied_at = "approved", utcnow()
    db.flush()


@approvals.on_decision("increment_approval", "increment")
def _increment_decided(db: Session, request) -> None:
    prop = db.get(IncrementProposal, int(request.entity_id))
    if prop is None or prop.approval_request_id != request.id or prop.status != "pending":
        return
    if request.status == "approved":
        apply_increment(db, prop)
    else:
        prop.status = "rejected" if request.status == "rejected" else "cancelled"
    db.flush()
