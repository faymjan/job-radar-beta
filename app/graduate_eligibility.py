# -*- coding: utf-8 -*-
"""Explainable fresh/previous graduate eligibility classification.

Results are written to a side table and never change job visibility or status.
"""
import hashlib
import json
import re

import store


CLASSIFIER_VERSION = "graduate-eligibility-rules-v1"

FRESH_SIGNALS = (
    "应届毕业生", "当届毕业生", "应届", "校招", "校园招聘", "秋招", "春招", "补录",
    "new grad", "campus hire", "graduate program", "university graduate",
)
PREVIOUS_SIGNALS = (
    "往届毕业生", "往届生", "历届毕业生", "应往届不限", "应往届均可", "往届可报",
    "毕业生均可", "不限毕业年份", "离校未就业", "择业期内", "面向近几年毕业生",
    "early career", "recent graduate", "previous graduate",
)
BOTH_SIGNALS = (
    "应往届不限", "应往届均可", "应届往届均可", "毕业生均可", "不限毕业年份",
)
STUDENT_SIGNALS = ("在校生", "日常实习", "暑期实习", "毕业实习", "internship", "intern")
FRESH_ONLY_SIGNALS = ("仅限应届", "只限应届", "仅面向应届")
STUDENT_ONLY_SIGNALS = ("仅限在校生", "只限在校生")
PREVIOUS_NEGATIVE = ("不接受往届", "往届不可报")
MATURE_SIGNALS = (
    "高级经理", "总监", "资深专家", "principal", "director", "senior manager",
)


def _text(payload):
    values = (
        payload.get("title"), payload.get("position"), payload.get("description"),
        payload.get("requirements"), payload.get("announcement_text"),
        payload.get("campaign_name"), payload.get("batch"),
        payload.get("raw_eligibility_text"),
    )
    return "\n".join(str(value or "") for value in values).lower()


def _evidence(text, signals, kind):
    return [{"kind": kind, "text": signal} for signal in signals if signal in text]


def _years(text, explicit=None):
    years = {int(value) for value in re.findall(r"(?<!\d)(20[1-4]\d)\s*届?", text)}
    for value in explicit or []:
        try:
            year = int(value)
        except (TypeError, ValueError):
            continue
        if 2010 <= year <= 2049:
            years.add(year)
    return sorted(years)


def _experience(text):
    ranges = re.findall(r"(\d+)\s*(?:-|—|至|~)\s*(\d+)\s*年", text)
    if ranges:
        low, high = ranges[0]
        return int(low) * 12, int(high) * 12
    match = re.search(r"(?:(\d+)\s*年(?:以上|及以上)|至少\s*(\d+)\s*年)", text)
    if match:
        years = int(match.group(1) or match.group(2))
        return years * 12, None
    match = re.search(r"(\d+)\s*年(?:以内|以下)", text)
    return (0, int(match.group(1)) * 12) if match else (None, None)


def classify(payload):
    text = _text(payload)
    years = _years(text, payload.get("eligible_graduation_years")
                   or payload.get("jiebie_years") or [])
    positive = []
    negative = []
    positive += _evidence(text, FRESH_SIGNALS, "fresh_signal")
    positive += _evidence(text, PREVIOUS_SIGNALS, "previous_signal")
    positive += _evidence(text, STUDENT_SIGNALS, "student_signal")
    negative += _evidence(text, FRESH_ONLY_SIGNALS, "fresh_only")
    negative += _evidence(text, STUDENT_ONLY_SIGNALS, "student_only")
    negative += _evidence(text, PREVIOUS_NEGATIVE, "previous_excluded")
    negative += _evidence(text, MATURE_SIGNALS, "mature_role")

    year_range = len(years) > 1
    both = any(signal in text for signal in BOTH_SIGNALS)
    fresh = bool(_evidence(text, FRESH_SIGNALS, "fresh")) or bool(years)
    previous = bool(_evidence(text, PREVIOUS_SIGNALS, "previous")) or year_range
    student = bool(_evidence(text, STUDENT_SIGNALS, "student"))
    fresh_only = any(signal in text for signal in FRESH_ONLY_SIGNALS)
    student_only = any(signal in text for signal in STUDENT_ONLY_SIGNALS)
    if any(signal in text for signal in PREVIOUS_NEGATIVE):
        previous = False
    if fresh_only:
        fresh, previous = True, False
    if both:
        fresh, previous = True, True

    work_min, work_max = _experience(text)
    mature = bool(_evidence(text, MATURE_SIGNALS, "mature"))
    if work_min is not None and work_min >= 60 and not (fresh or previous or student):
        mature = True

    if student_only:
        audience = "CURRENT_STUDENT_ONLY"
        fresh = previous = False
    elif fresh and previous:
        audience = "GRADUATE_YEAR_RANGE" if year_range and not both else "FRESH_AND_PREVIOUS"
    elif fresh:
        audience = "FRESH_GRADUATE_ONLY"
    elif previous:
        audience = "PREVIOUS_GRADUATE_ONLY"
    elif student:
        audience = "CURRENT_STUDENT_ONLY"
    elif "early career" in text:
        audience = "EARLY_CAREER"
        previous = True
    elif mature:
        audience = "NON_TARGET_SOCIAL_RECRUITMENT"
    else:
        audience = "UNCERTAIN"

    decisive = audience not in ("UNCERTAIN",)
    confidence = min(0.98, 0.45 + len(positive) * 0.10 + len(negative) * 0.08)
    if not decisive:
        confidence = min(confidence, 0.49)
    statuses = []
    for signal in ("离校未就业", "择业期内"):
        if signal in text:
            statuses.append(signal)
    max_years = None
    match = re.search(r"毕业\s*([一二三四五六七八九十\d]+)\s*年内", text)
    if match:
        chinese = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5}
        max_years = chinese.get(match.group(1))
        if max_years is None and match.group(1).isdigit():
            max_years = int(match.group(1))
    return {
        "current_student_eligible": student,
        "fresh_graduate_eligible": fresh,
        "previous_graduate_eligible": previous,
        "audience_type": audience,
        "eligible_graduation_years": years,
        "graduation_year_start": min(years) if years else None,
        "graduation_year_end": max(years) if years else None,
        "maximum_years_since_graduation": max_years,
        "work_experience_min": work_min,
        "work_experience_max": work_max,
        "employment_status_requirements": statuses,
        "eligibility_confidence": round(confidence, 4),
        "positive_evidence": positive,
        "negative_evidence": negative,
        "review_required": not decisive or confidence < 0.70,
        "classifier_version": CLASSIFIER_VERSION,
    }


def classify_job(job, connection=None):
    result = classify(job)
    source = {key: job.get(key) for key in (
        "job_id", "position", "requirements", "batch", "jiebie_years",
        "raw_requirement_text", "raw_eligibility_text", "raw_announcement_text")}
    input_hash = hashlib.sha256(
        json.dumps(source, ensure_ascii=False, sort_keys=True, default=str).encode()
    ).hexdigest()
    c = connection or store.conn()
    ts = store.now_iso()
    c.execute(
        """INSERT INTO job_graduate_eligibility(
             job_id,current_student_eligible,fresh_graduate_eligible,
             previous_graduate_eligible,audience_type,eligible_graduation_years,
             graduation_year_start,graduation_year_end,maximum_years_since_graduation,
             work_experience_min,work_experience_max,employment_status_requirements,
             eligibility_confidence,eligibility_positive_evidence,
             eligibility_negative_evidence,eligibility_review_required,
             raw_requirement_text,raw_eligibility_text,raw_announcement_text,
             classifier_version,input_hash,classified_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(job_id) DO UPDATE SET
             current_student_eligible=excluded.current_student_eligible,
             fresh_graduate_eligible=excluded.fresh_graduate_eligible,
             previous_graduate_eligible=excluded.previous_graduate_eligible,
             audience_type=excluded.audience_type,
             eligible_graduation_years=excluded.eligible_graduation_years,
             graduation_year_start=excluded.graduation_year_start,
             graduation_year_end=excluded.graduation_year_end,
             maximum_years_since_graduation=excluded.maximum_years_since_graduation,
             work_experience_min=excluded.work_experience_min,
             work_experience_max=excluded.work_experience_max,
             employment_status_requirements=excluded.employment_status_requirements,
             eligibility_confidence=excluded.eligibility_confidence,
             eligibility_positive_evidence=excluded.eligibility_positive_evidence,
             eligibility_negative_evidence=excluded.eligibility_negative_evidence,
             eligibility_review_required=excluded.eligibility_review_required,
             raw_requirement_text=excluded.raw_requirement_text,
             raw_eligibility_text=excluded.raw_eligibility_text,
             raw_announcement_text=excluded.raw_announcement_text,
             classifier_version=excluded.classifier_version,input_hash=excluded.input_hash,
             classified_at=excluded.classified_at,updated_at=excluded.updated_at""",
        (job["job_id"], int(result["current_student_eligible"]),
         int(result["fresh_graduate_eligible"]), int(result["previous_graduate_eligible"]),
         result["audience_type"], json.dumps(result["eligible_graduation_years"]),
         result["graduation_year_start"], result["graduation_year_end"],
         result["maximum_years_since_graduation"], result["work_experience_min"],
         result["work_experience_max"],
         json.dumps(result["employment_status_requirements"], ensure_ascii=False),
         result["eligibility_confidence"],
         json.dumps(result["positive_evidence"], ensure_ascii=False),
         json.dumps(result["negative_evidence"], ensure_ascii=False),
         int(result["review_required"]),
         str(job.get("raw_requirement_text") or job.get("requirements") or ""),
         str(job.get("raw_eligibility_text") or ""),
         str(job.get("raw_announcement_text") or job.get("announcement_text") or ""),
         CLASSIFIER_VERSION, input_hash, ts, ts),
    )
    if connection is None:
        c.commit()
        c.close()
    return result


def classify_all(limit=0):
    c = store.conn()
    sql = "SELECT job_id,position,requirements,batch,jiebie_years FROM jobs ORDER BY job_id"
    params = ()
    if limit:
        sql += " LIMIT ?"
        params = (max(1, int(limit)),)
    rows = [dict(row) for row in c.execute(sql, params).fetchall()]
    c.close()
    write_connection = store.conn()
    counts = {}
    for row in rows:
        result = classify_job(row, connection=write_connection)
        audience = result["audience_type"]
        counts[audience] = counts.get(audience, 0) + 1
    write_connection.commit()
    write_connection.close()
    return {"classified": len(rows), "byAudience": counts, "productionVisibilityChanged": 0}
