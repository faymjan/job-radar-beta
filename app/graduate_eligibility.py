# -*- coding: utf-8 -*-
"""Explainable fresh/previous graduate eligibility classification.

Results are written to a side table and never change job visibility or status.
"""
import hashlib
import json
import re
import datetime

import store
import public_contracts


CLASSIFIER_VERSION = public_contracts.GRADUATE_ELIGIBILITY_VERSION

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
    "不限届别", "无届别限制", "各届均可",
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
    # A bare year is commonly a posting/deadline date and is not graduation
    # evidence. Require an explicit cohort phrase unless the source supplied a
    # structured graduation-year field.
    years = set()
    range_patterns = (
        r"(?<!\d)(20[1-4]\d)\s*(?:届\s*)?(?:-|–|—|~|至|到)\s*(20[1-4]\d)\s*届",
        r"(?:class(?:es)?\s+of)\s*(20[1-4]\d)\s*(?:-|–|—|~|to)\s*(20[1-4]\d)",
    )
    for pattern in range_patterns:
        for first, last in re.findall(pattern, text):
            start, end = int(first), int(last)
            if start <= end and end - start <= 10:
                years.update(range(start, end + 1))
    # Lists may abbreviate all but the final cohort year: 2026/2027届、26/27届、2026、2027届。
    for match in re.finditer(
            r"(?<!\d)((?:20)?\d{2}(?:\s*[/、,，]\s*(?:20)?\d{2})+)\s*届", text):
        for value in re.findall(r"(?:20)?\d{2}", match.group(1)):
            year = int(value)
            if year < 100:
                year += 2000
            if 2010 <= year <= 2049:
                years.add(year)
    years.update(int(value) for value in re.findall(
        r"(?<!\d)(20[1-4]\d)\s*届", text))
    years.update(2000 + int(value) for value in re.findall(
        r"(?<!\d)([1-4]\d)\s*届", text))
    years.update(int(value) for value in re.findall(
        r"(?<!\d)(20[1-4]\d)\s*年\s*及以后\s*毕业", text))
    for first, last in re.findall(
            r"(?<!\d)(20[1-4]\d)年\d{1,2}月\s*(?:至|到|-|—)\s*(20[1-4]\d)年\d{1,2}月\s*毕业", text):
        start, end = int(first), int(last)
        if start <= end and end - start <= 10:
            years.update(range(start, end + 1))
    years.update(int(value) for value in re.findall(
        r"(?:class\s+of|graduat(?:e|ing)\s+in)\s*(20[1-4]\d)", text))
    for value in explicit or []:
        try:
            year = int(value)
        except (TypeError, ValueError):
            continue
        if 2010 <= year <= 2049:
            years.add(year)
    return sorted(years)


def _graduation_window(text):
    match = re.search(
        r"(?<!\d)(20[1-4]\d)年(\d{1,2})月(?:\d{1,2}日)?\s*"
        r"(?:至|到|-|—)\s*(20[1-4]\d)年(\d{1,2})月(?:\d{1,2}日)?\s*毕业", text)
    if not match:
        return None, None
    first_year, first_month, last_year, last_month = map(int, match.groups())
    try:
        start = datetime.date(first_year, first_month, 1)
        if last_month == 12:
            end = datetime.date(last_year, 12, 31)
        else:
            end = datetime.date(last_year, last_month + 1, 1) - datetime.timedelta(days=1)
    except ValueError:
        return None, None
    return (start, end) if start <= end else (None, None)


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


def _parse_date(value):
    """Parse explicit ISO/Chinese dates without guessing from job locations."""
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.date() if isinstance(value, datetime.datetime) else value
    text = str(value or "").strip()
    if not text:
        return None
    text = text.replace("年", "-").replace("月", "-").replace("日", "")
    text = re.sub(r"[/.]", "-", text)
    match = re.match(r"^(20\d{2})-(\d{1,2})(?:-(\d{1,2}))?", text)
    if not match:
        return None
    try:
        return datetime.date(int(match.group(1)), int(match.group(2)), int(match.group(3) or 1))
    except ValueError:
        return None


def _date_from_text(text, patterns):
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            value = _parse_date(match.group(1))
            if value:
                return value
    return None


def _months_between(start, end):
    months = (end.year - start.year) * 12 + end.month - start.month
    if end.day < start.day:
        months -= 1
    return max(0, months)


def _date_text(value):
    return value.isoformat() if value else None


def _graduation_v2(payload, text, years, fresh, previous, student,
                   work_min, work_max, positive, negative, max_years):
    """Derive date/cohort facts independently from work-experience facts."""
    reference = (_parse_date(payload.get("as_of_date")) or
                 _parse_date(payload.get("reference_date")) or datetime.date.today())
    actual = _parse_date(payload.get("actual_graduation_date"))
    expected = _parse_date(payload.get("expected_graduation_date"))
    source = str(payload.get("graduation_date_source") or "").strip()
    date_confidence = payload.get("graduation_date_confidence")
    try:
        date_confidence = max(0.0, min(1.0, float(date_confidence)))
    except (TypeError, ValueError):
        date_confidence = 0.0
    if not actual:
        actual = _date_from_text(text, (
            r"(?:毕业于|已毕业于|实际毕业日期?[:：]?)\s*(20\d{2}[-/年]\d{1,2}(?:[-/月]\d{1,2})?)",
        ))
        if actual and not source:
            source, date_confidence = "requirement_text", 0.70
    if not expected:
        expected = _date_from_text(text, (
            r"(?:预计|将于|拟于|预期毕业日期?[:：]?)\s*(20\d{2}[-/年]\d{1,2}(?:[-/月]\d{1,2})?)",
        ))
        if expected and not source:
            source, date_confidence = "requirement_text", 0.70
    if (actual or expected) and not source:
        source, date_confidence = "payload", 0.95
    explicit_status = str(payload.get("graduation_status") or "").strip().upper()
    if actual:
        graduation_status = "GRADUATED" if actual <= reference else "EXPECTED"
    elif expected:
        graduation_status = (
            "CURRENT_STUDENT"
            if explicit_status == "CURRENT_STUDENT" or student
            else "EXPECTED"
        )
    elif explicit_status in {"CURRENT_STUDENT", "EXPECTED", "GRADUATED"}:
        graduation_status = explicit_status
    elif student:
        graduation_status = "CURRENT_STUDENT"
    else:
        graduation_status = "UNKNOWN"
    cohort_year = (actual or expected).year if (actual or expected) else (
        min(years) if years else None)
    months_since = _months_between(actual, reference) if actual and actual <= reference else None

    accepted_from, accepted_to = _graduation_window(text)
    if accepted_from and accepted_to:
        pass
    elif years:
        accepted_from = datetime.date(min(years), 1, 1)
        accepted_to = datetime.date(max(years), 12, 31)
    elif max_years is not None:
        accepted_from = reference.replace(year=max(1900, reference.year - max_years))
        accepted_to = reference
    elif previous:
        accepted_from = reference.replace(year=max(1900, reference.year - 5))
        accepted_to = reference

    labels = []
    if student:
        labels.append("CURRENT_STUDENT")
    if fresh:
        labels.append("FRESH_GRADUATE")
    if previous:
        labels.append("PAST_GRADUATE")
    labels.extend(f"{year}_COHORT" for year in years)
    if months_since is not None:
        labels.append("GRADUATED_0_5_YEARS" if months_since <= 60 else "GRADUATED_OVER_5_YEARS")
    labels = list(dict.fromkeys(labels))

    date_bound = max_years * 12 if max_years is not None else 60
    previous_date_ok = previous and (months_since is None or months_since <= date_bound)
    status_map = public_contracts.classify_eligibility_statuses(
        "FRESH_AND_PREVIOUS" if fresh and previous else
        "FRESH_GRADUATE_ONLY" if fresh else
        "PREVIOUS_GRADUATE_ONLY" if previous else
        "CURRENT_STUDENT_ONLY" if student else "UNCERTAIN")
    if previous and not previous_date_ok and months_since is not None:
        status_map["previous_graduate_status"] = "NOT_ELIGIBLE"
    overall = ("ELIGIBLE" if any(value == "ELIGIBLE" for value in status_map.values())
               else "UNKNOWN" if all(value == "UNKNOWN" for value in status_map.values())
               else "NOT_ELIGIBLE")
    evidence = {
        "positive": positive,
        "negative": negative,
        "graduation": {
            "actual": _date_text(actual), "expected": _date_text(expected),
            "status": graduation_status, "source": source,
        },
        "cohort_years": years,
        "experience_months": {"min": work_min, "max": work_max},
    }
    if overall == "UNKNOWN":
        reason = "NO_DECISIVE_GRADUATION_EVIDENCE"
    elif months_since is not None and months_since > date_bound and previous:
        reason = "GRADUATION_OUTSIDE_ACCEPTED_WINDOW"
    elif years:
        reason = "GRADUATION_COHORT_MATCH"
    else:
        reason = "RULE_SIGNAL_MATCH"
    return {
        "actual_graduation_date": _date_text(actual),
        "expected_graduation_date": _date_text(expected),
        "graduation_status": graduation_status,
        "graduation_date_source": source,
        "graduation_date_confidence": round(date_confidence, 4),
        "graduation_cohort_year": cohort_year,
        "months_since_graduation": months_since,
        "accepted_graduation_date_from": _date_text(accepted_from),
        "accepted_graduation_date_to": _date_text(accepted_to),
        "recruitment_cohort_labels": labels,
        "min_experience_months": work_min,
        "max_experience_months": work_max,
        "accepts_current_students": status_map["current_student_status"] == "ELIGIBLE" if status_map["current_student_status"] != "UNKNOWN" else None,
        "accepts_fresh_graduates": status_map["fresh_graduate_status"] == "ELIGIBLE" if status_map["fresh_graduate_status"] != "UNKNOWN" else None,
        "accepts_past_graduates": status_map["previous_graduate_status"] == "ELIGIBLE" if status_map["previous_graduate_status"] != "UNKNOWN" else None,
        "eligibility_evidence": evidence,
        "eligibility_result": overall,
        "eligibility_reason": reason,
        **status_map,
    }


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

    max_year_match = re.search(r"毕业\s*([一二三四五六七八九十\d]+)\s*年内", text)
    if max_year_match:
        previous = True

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
    match = max_year_match
    if match:
        chinese = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5}
        max_years = chinese.get(match.group(1))
        if max_years is None and match.group(1).isdigit():
            max_years = int(match.group(1))
    v2 = _graduation_v2(
        payload, text, years, fresh, previous, student, work_min, work_max,
        positive, negative, max_years)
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
        "eligibility_status": v2["eligibility_result"],
        **v2,
        "eligibility_rule_version": public_contracts.GRADUATE_ELIGIBILITY_VERSION,
    }


def classify_job(job, connection=None):
    result = classify(job)
    source = {key: job.get(key) for key in (
        "job_id", "position", "requirements", "batch", "jiebie_years",
        "raw_requirement_text", "raw_eligibility_text", "raw_announcement_text",
        "actual_graduation_date", "expected_graduation_date", "graduation_status",
        "graduation_date_source", "graduation_date_confidence", "as_of_date")}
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
             eligibility_status,fresh_graduate_status,previous_graduate_status,
             current_student_status,eligibility_rule_version,
             actual_graduation_date,expected_graduation_date,graduation_status,
             graduation_date_source,graduation_date_confidence,graduation_cohort_year,
             months_since_graduation,accepted_graduation_date_from,accepted_graduation_date_to,
             recruitment_cohort_labels,min_experience_months,max_experience_months,
             accepts_current_students,accepts_fresh_graduates,accepts_past_graduates,
             eligibility_evidence,eligibility_result,eligibility_reason,
             raw_requirement_text,raw_eligibility_text,raw_announcement_text,
             classifier_version,input_hash,classified_at,updated_at)
             VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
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
             eligibility_status=excluded.eligibility_status,
             fresh_graduate_status=excluded.fresh_graduate_status,
             previous_graduate_status=excluded.previous_graduate_status,
             current_student_status=excluded.current_student_status,
             eligibility_rule_version=excluded.eligibility_rule_version,
             actual_graduation_date=excluded.actual_graduation_date,
             expected_graduation_date=excluded.expected_graduation_date,
             graduation_status=excluded.graduation_status,
             graduation_date_source=excluded.graduation_date_source,
             graduation_date_confidence=excluded.graduation_date_confidence,
             graduation_cohort_year=excluded.graduation_cohort_year,
             months_since_graduation=excluded.months_since_graduation,
             accepted_graduation_date_from=excluded.accepted_graduation_date_from,
             accepted_graduation_date_to=excluded.accepted_graduation_date_to,
             recruitment_cohort_labels=excluded.recruitment_cohort_labels,
             min_experience_months=excluded.min_experience_months,
             max_experience_months=excluded.max_experience_months,
             accepts_current_students=excluded.accepts_current_students,
             accepts_fresh_graduates=excluded.accepts_fresh_graduates,
             accepts_past_graduates=excluded.accepts_past_graduates,
             eligibility_evidence=excluded.eligibility_evidence,
             eligibility_result=excluded.eligibility_result,
             eligibility_reason=excluded.eligibility_reason,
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
         result["eligibility_status"], result["fresh_graduate_status"],
         result["previous_graduate_status"], result["current_student_status"],
         result["eligibility_rule_version"],
         result["actual_graduation_date"], result["expected_graduation_date"],
         result["graduation_status"], result["graduation_date_source"],
         result["graduation_date_confidence"], result["graduation_cohort_year"],
         result["months_since_graduation"], result["accepted_graduation_date_from"],
         result["accepted_graduation_date_to"],
         json.dumps(result["recruitment_cohort_labels"], ensure_ascii=False),
         result["min_experience_months"], result["max_experience_months"],
         result["accepts_current_students"], result["accepts_fresh_graduates"],
         result["accepts_past_graduates"],
         json.dumps(result["eligibility_evidence"], ensure_ascii=False),
         result["eligibility_result"], result["eligibility_reason"],
         str(job.get("raw_requirement_text") or job.get("requirements") or ""),
         str(job.get("raw_eligibility_text") or ""),
         str(job.get("raw_announcement_text") or job.get("announcement_text") or ""),
         CLASSIFIER_VERSION, input_hash, ts, ts),
    )
    store.refresh_job_user_display_status(c, job["job_id"], ts)
    if connection is None:
        c.commit()
        c.close()
    return result


def classify_all(limit=0):
    c = store.conn()
    sql = ("SELECT jobs.job_id, jobs.position,jobs.requirements,jobs.batch,jobs.jiebie_years,"
           "raw_requirement_text,raw_eligibility_text,raw_announcement_text,"
           "g.actual_graduation_date,g.expected_graduation_date,g.graduation_status,"
           "g.graduation_date_source,g.graduation_date_confidence "
           "FROM jobs LEFT JOIN job_graduate_eligibility g ON g.job_id=jobs.job_id "
           "ORDER BY jobs.job_id")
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
