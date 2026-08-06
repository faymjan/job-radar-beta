"""Deterministic, read-only structuring for manual company verification notes.

The module treats the user's note as the only authority for new company facts.
It can look up exact existing entity names and source lineage, but it never
infers facts from domains, job titles, or the currently polluted company name.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import html
import json
import re
import zipfile
from collections import defaultdict
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
import xml.etree.ElementTree as ET


SCHEMA_VERSION = "jobradar.company-manual-verification-dry-run/v2"
RULE_VERSION = "manual-note-explicit-facts-and-org-hierarchy/v2"
REQUIRED_COLUMNS = (
    "review_id",
    "current_error_name",
    "employer_entity_id",
    "source_id",
    "source_row_numbers",
    "raw_record_ids",
    "job_titles",
    "verification_url",
    "user_verification_note",
)
LEGACY_COMPAT_COLUMNS = (
    "review_id",
    "current_error_name",
    "source_row_numbers",
    "job_titles",
    "verification_url",
    "user_verification_note",
)

COLUMN_ALIASES = {
    "核查编号": "review_id",
    "当前错误分类名": "current_error_name",
    "原 employer entity": "employer_entity_id",
    "来源": "source_id",
    "来源行号": "source_row_numbers",
    "原始记录 ID": "raw_record_ids",
    "关联岗位标题": "job_titles",
    "可点击链接": "verification_url",
    "用户核实备注": "user_verification_note",
}

ACTION_VALUES = {
    "REUSE_EXISTING_ENTITY",
    "CREATE_NEW_ENTITY",
    "SPLIT_POLLUTED_ENTITY",
    "KEEP_NAME_PENDING",
    "NO_ACTION_LINK_INVALID",
    "MANUAL_REVIEW_REQUIRED",
}

NATURE_ALIASES = (
    ("其他外资企业", "其他外资企业"),
    ("其他国有企业", "其他国有企业"),
    ("地方国企", "地方国企"),
    ("外商独资企业", "外商独资"),
    ("外商独资", "外商独资"),
    ("中外合资企业", "中外合资企业"),
    ("中外合资", "中外合资企业"),
    ("国有企业", "国有企业"),
    ("央企", "中央企业"),
    ("国企", "国有企业"),
    ("民营企业", "民营企业"),
    ("民企", "民营企业"),
    ("私企", "民营企业"),
    ("外资企业", "外资企业"),
    ("外企", "外资企业"),
    ("合资企业", "合资企业"),
    ("股份制企业", "股份制企业"),
    ("事业单位", "事业单位"),
    ("上市公司", "上市公司"),
)

LEGAL_SUFFIX_RE = re.compile(
    r"[\u4e00-\u9fffA-Za-z0-9（）()·&.\-]{1,80}?"
    r"(?:有限责任公司|股份有限公司|有限公司|集团公司|集团|公司|大学|学院|医院|研究院|事务所)"
)
QUOTED_RE = r"[“\"']([^”\"'\n]{1,120})[”\"']"
LEGAL_LABEL_RE = re.compile(
    rf"(?:法律主体|法定主体|工商主体|公司全称|企业全称)\s*(?:(?:为|是|：|:)\s*)?{QUOTED_RE}"
)
DISPLAY_COMPANY_RE = re.compile(
    rf"(?:正文|标题|页面|文章)?\s*(?:明确)?(?:显示|写明|注明|披露)?\s*"
    rf"(?:公司|企业|用人单位)(?:名称)?\s*(?:为|是|：|:)\s*{QUOTED_RE}"
)
COMPANY_NAME_FIELD_RE = re.compile(
    r"(?:^|[；;。\n])\s*(?:公司名|招聘主体|招聘组织)\s*[：:]\s*([^；;。\n]*)"
)
PAGE_COMPANY_COUNT_RE = re.compile(r"页面涉及几家公司\s*[：:]\s*(\d+)")
CONFIRMATION_BASIS_RE = re.compile(r"确认依据\s*[：:]\s*([^；;。\n]*)")
EXPLICIT_PARENT_RE = re.compile(
    r"(?:母公司|集团主体|上级公司|所属集团|父公司)\s*[：:]\s*([^；;。\n]{1,120})"
)
BRAND_RE = re.compile(
    rf"(?:品牌名称|品牌名|品牌|简称)\s*(?:(?:为|是|叫|：|:)\s*)?{QUOTED_RE}"
)
PAGE_CONTAINS_RE = re.compile(
    r"(?:这个|该)?(?:页面|文章|链接)(?:中)?(?:包含|涉及|有|提到)\s*([^。；;\n]+)"
)
ASSIGNMENT_RE = re.compile(
    r"(?:^|[，,；;。\n])\s*[“\"']?([^，,；;。\n]{1,100}?)[”\"']?\s*"
    r"(?:属于|归属(?:于)?|由)\s*[“\"']?([^，,；;。\n]{1,100})[”\"']?"
)
SENSITIVE_QUERY_RE = re.compile(
    r"(?:authorization|access[_-]?token|refresh[_-]?token|id[_-]?token|csrf|xsrf|"
    r"session(?:id)?|cookie|passwd|password|secret|signature|sig|jwt|bearer|nonce|"
    r"ticket|code)$",
    re.I,
)
SENSITIVE_VALUE_RE = re.compile(
    r"(?:bearer\s+|eyJ[A-Za-z0-9_-]{20,}\.?|[A-F0-9]{32,})", re.I
)

RECRUITING_UNIT_SUFFIXES = (
    "事业部", "业务中心", "运营中心", "营销中心", "供应链中心", "研发中心",
    "研究中心", "技术中心", "分公司", "总行", "分行", "总部", "频道", "智行学院",
)
RESEARCH_ORG_SUFFIXES = (
    "研究院", "研究所", "设计院", "实验室", "学院", "院", "所",
)
GROUP_SUFFIXES = ("集团公司", "集团")


def _utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _clean(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _unique(values):
    result = []
    seen = set()
    for value in values:
        value = _clean(value)
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _norm_name(value) -> str:
    return re.sub(r"[\s（）()\[\]【】\-_.·]", "", _clean(value)).casefold()


def _safe_url(value) -> dict:
    raw = _clean(value)
    if not re.match(r"^https?://", raw, re.I):
        return {"url": "", "redacted": False, "redacted_keys": []}
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return {"url": "", "redacted": False, "redacted_keys": []}
    kept = []
    redacted = []
    for key, item in parse_qsl(parsed.query, keep_blank_values=True):
        if SENSITIVE_QUERY_RE.search(key) or SENSITIVE_VALUE_RE.search(item):
            redacted.append(key)
        else:
            kept.append((key, item))
    return {
        "url": urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(kept), "")),
        "redacted": bool(redacted),
        "redacted_keys": _unique(redacted),
    }


def _parse_multi(value) -> list[str]:
    """Parse generated multi-value cells without treating commas as structure."""
    raw = str(value or "")
    if not raw.strip():
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        parsed = None
    if isinstance(parsed, list):
        return _unique(parsed)
    return _unique(re.split(r"(?:\r?\n|\s*\|\s*|\s*；\s*|\s*;\s*)", raw))


def _column_index(cell_ref: str) -> int:
    letters = re.match(r"[A-Z]+", str(cell_ref or "").upper())
    value = 0
    for char in letters.group(0) if letters else "A":
        value = value * 26 + ord(char) - 64
    return value - 1


def _read_xlsx_rows(path: Path) -> list[dict]:
    """Read the first non-empty worksheet using only the Python standard library."""
    with zipfile.ZipFile(path) as archive:
        main_ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        rel_ns = {"p": "http://schemas.openxmlformats.org/package/2006/relationships"}
        office_rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        shared = []
        if "xl/sharedStrings.xml" in archive.namelist():
            root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            for item in root.findall("m:si", main_ns):
                shared.append("".join(node.text or "" for node in item.iter() if node.tag.endswith("}t")))
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        targets = {
            rel.attrib.get("Id"): rel.attrib.get("Target", "")
            for rel in rels.findall("p:Relationship", rel_ns)
        }
        for sheet in workbook.findall("m:sheets/m:sheet", main_ns):
            rel_id = sheet.attrib.get(f"{{{office_rel}}}id")
            target = targets.get(rel_id, "").lstrip("/")
            if target and not target.startswith("xl/"):
                target = "xl/" + target
            if target not in archive.namelist():
                continue
            root = ET.fromstring(archive.read(target))
            rel_path = target.rsplit("/", 1)[0] + "/_rels/" + target.rsplit("/", 1)[1] + ".rels"
            hyperlink_targets = {}
            if rel_path in archive.namelist():
                sheet_rels = ET.fromstring(archive.read(rel_path))
                rel_targets = {
                    rel.attrib.get("Id"): rel.attrib.get("Target", "")
                    for rel in sheet_rels.findall("p:Relationship", rel_ns)
                }
                for link in root.findall(".//m:hyperlink", main_ns):
                    ref = link.attrib.get("ref", "")
                    link_id = link.attrib.get(f"{{{office_rel}}}id")
                    if ref and rel_targets.get(link_id, "").lower().startswith(("http://", "https://")):
                        hyperlink_targets[ref] = rel_targets[link_id]
            matrix = []
            for row in root.findall(".//m:sheetData/m:row", main_ns):
                values = {}
                for cell in row.findall("m:c", main_ns):
                    col = _column_index(cell.attrib.get("r", ""))
                    cell_type = cell.attrib.get("t")
                    inline = cell.find("m:is", main_ns)
                    node = cell.find("m:v", main_ns)
                    formula = cell.find("m:f", main_ns)
                    value = ""
                    if inline is not None:
                        value = "".join(
                            child.text or "" for child in inline.iter()
                            if child.tag.endswith("}t")
                        )
                    elif node is not None:
                        value = node.text or ""
                        if cell_type == "s":
                            try:
                                value = shared[int(value)]
                            except (ValueError, IndexError):
                                pass
                        elif cell_type == "b":
                            value = "TRUE" if value == "1" else "FALSE"
                    formula_match = re.search(
                        r'HYPERLINK\s*\(\s*"(https?://[^\"]+)"',
                        formula.text or "" if formula is not None else "",
                        re.I,
                    )
                    if formula_match:
                        value = formula_match.group(1).replace('""', '"')
                    elif hyperlink_targets.get(cell.attrib.get("r", "")):
                        value = hyperlink_targets[cell.attrib.get("r", "")]
                    values[col] = value
                if values:
                    matrix.append([values.get(index, "") for index in range(max(values) + 1)])
            if matrix:
                return _matrix_to_dicts(matrix)
    raise ValueError("XLSX contains no readable worksheet rows")


def _matrix_to_dicts(matrix: list[list[str]]) -> list[dict]:
    headers = [COLUMN_ALIASES.get(_clean(value), _clean(value)) for value in matrix[0]]
    rows = []
    for values in matrix[1:]:
        row = {headers[index]: values[index] if index < len(values) else "" for index in range(len(headers))}
        if any(str(value or "").strip() for value in row.values()):
            rows.append(row)
    return rows


def read_input(path: Path) -> list[dict]:
    suffix = path.suffix.casefold()
    if suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            rows = []
            for source in reader:
                row = {COLUMN_ALIASES.get(_clean(key), _clean(key)): value for key, value in source.items()}
                if any(str(value or "").strip() for value in row.values()):
                    rows.append(row)
    elif suffix == ".xlsx":
        rows = _read_xlsx_rows(path)
    else:
        raise ValueError("input must be .csv or .xlsx")
    missing = [column for column in LEGACY_COMPAT_COLUMNS if any(column not in row for row in rows) or not rows]
    if missing:
        raise ValueError("missing required columns: " + ", ".join(missing))
    for row in rows:
        for column in REQUIRED_COLUMNS:
            row.setdefault(column, "")
    review_ids = [_clean(row.get("review_id")) for row in rows]
    if not all(review_ids):
        raise ValueError("review_id must not be blank")
    duplicates = sorted({value for value in review_ids if review_ids.count(value) > 1})
    if duplicates:
        raise ValueError("duplicate review_id values: " + ", ".join(duplicates))
    urls = [_safe_url(row.get("verification_url"))["url"] for row in rows]
    duplicate_urls = sorted({value for value in urls if value and urls.count(value) > 1})
    if duplicate_urls:
        raise ValueError("verification_url must be unique per row")
    return rows


class NullResolver:
    """Resolver used when no database/catalog is supplied."""

    database_kind = "none"

    def find_entities(self, name: str) -> list[dict]:
        return []

    def resolve_lineage(self, source_id: str, source_rows: list[str], raw_ids: list[str]) -> list[dict]:
        return []

    def close(self):
        return None


class CatalogResolver(NullResolver):
    database_kind = "catalog"

    def __init__(self, items, lineage=None):
        self.items = [dict(item) for item in items]
        self.lineage = [dict(item) for item in (lineage or [])]

    def find_entities(self, name: str) -> list[dict]:
        target = _norm_name(name)
        result = []
        for item in self.items:
            names = [item.get("canonical_name"), *(item.get("aliases") or [])]
            if target and target in {_norm_name(value) for value in names}:
                result.append({
                    "employer_id": _clean(item.get("employer_id")),
                    "canonical_name": _clean(item.get("canonical_name")),
                    "match_basis": "EXACT_CATALOG_NAME",
                })
        return result

    def resolve_lineage(self, source_id: str, source_rows: list[str], raw_ids: list[str]) -> list[dict]:
        row_values = {
            match.group(1) if (match := re.search(r"(?:^|#)(\d+)$", str(value))) else str(value)
            for value in source_rows
        }
        return [
            dict(item) for item in self.lineage
            if (_clean(item.get("raw_record_id")) in set(raw_ids))
            or (
                _clean(item.get("source_id")) == source_id
                and str(item.get("row_number") or "") in row_values
            )
        ]


class PostgresReadOnlyResolver(NullResolver):
    """Exact-name and lineage lookups in a transaction forced read-only."""

    database_kind = "postgresql_read_only"

    def __init__(self, database_url: str):
        import psycopg
        from psycopg.rows import dict_row

        self.connection = psycopg.connect(database_url, row_factory=dict_row)
        self.connection.execute("BEGIN TRANSACTION READ ONLY")
        self.entity_cache = {}

    def find_entities(self, name: str) -> list[dict]:
        target = _clean(name)
        if not target:
            return []
        cache_key = target.casefold()
        if cache_key in self.entity_cache:
            return [dict(row) for row in self.entity_cache[cache_key]]
        rows = self.connection.execute(
            """SELECT DISTINCT e.employer_id,e.canonical_name,
                      CASE WHEN LOWER(TRIM(e.canonical_name))=LOWER(TRIM(%s))
                           THEN 'EXACT_CANONICAL_NAME' ELSE 'EXACT_ALIAS' END AS match_basis
                 FROM employer_entities e
            LEFT JOIN employer_aliases a ON a.employer_id=e.employer_id
                WHERE LOWER(TRIM(e.canonical_name))=LOWER(TRIM(%s))
                   OR LOWER(TRIM(a.alias_name))=LOWER(TRIM(%s))
             ORDER BY e.employer_id""",
            (target, target, target),
        ).fetchall()
        result = [dict(row) for row in rows]
        self.entity_cache[cache_key] = result
        return [dict(row) for row in result]

    def resolve_lineage(self, source_id: str, source_rows: list[str], raw_ids: list[str]) -> list[dict]:
        found = []
        for raw_id in raw_ids:
            rows = self.connection.execute(
                """SELECT raw.raw_record_id,raw.source_id,raw.row_number,
                          source_job.canonical_job_id fusion_canonical_job_id,
                          fusion.production_job_id canonical_job_id
                     FROM raw_job_source_record raw
                LEFT JOIN fusion_source_job_record source_job ON source_job.raw_record_id=raw.raw_record_id
                LEFT JOIN fusion_canonical_jobs fusion
                       ON fusion.canonical_job_id=source_job.canonical_job_id
                    WHERE raw.raw_record_id=%s""",
                (raw_id,),
            ).fetchall()
            found.extend(dict(row) for row in rows)
        for row_number in source_rows if not raw_ids else []:
            row_match = re.search(r"(?:^|#)(\d+)$", str(row_number))
            if not row_match:
                continue
            rows = self.connection.execute(
                """SELECT raw.raw_record_id,jsr.source_id,jsr.source_row_number row_number,
                          NULL::text fusion_canonical_job_id,jsr.job_id canonical_job_id
                     FROM job_source_records jsr
                LEFT JOIN raw_job_source_record raw
                       ON raw.source_id=jsr.source_id
                      AND COALESCE(raw.batch_id,'')=COALESCE(jsr.import_batch_id,'')
                      AND raw.row_number=jsr.source_row_number
                    WHERE jsr.source_id=%s AND jsr.source_row_number=%s""",
                (source_id, int(row_match.group(1))),
            ).fetchall()
            found.extend(dict(row) for row in rows)
        dedup = {}
        for row in found:
            canonical_id = _clean(row.get("canonical_job_id"))
            root_id = ""
            if canonical_id:
                opening = self.connection.execute(
                    "SELECT parent_job_id FROM job_openings WHERE opening_id=%s",
                    (canonical_id,),
                ).fetchone()
                if opening:
                    root_id = _clean(opening["parent_job_id"])
                elif self.connection.execute(
                    "SELECT 1 FROM jobs WHERE job_id=%s", (canonical_id,)
                ).fetchone():
                    root_id = canonical_id
            row["canonical_job_id"] = canonical_id
            row["root_job_id"] = root_id
            row["fusion_canonical_job_id"] = _clean(row.get("fusion_canonical_job_id"))
            key = (
                _clean(row.get("raw_record_id")), _clean(row.get("source_id")),
                str(row.get("row_number") or ""), canonical_id,
                row["fusion_canonical_job_id"],
            )
            dedup[key] = row
        return list(dedup.values())

    def close(self):
        try:
            self.connection.rollback()
        finally:
            self.connection.close()


def load_catalog(path: Path) -> CatalogResolver:
    if path.suffix.casefold() == ".json":
        payload = json.loads(path.read_text(encoding="utf-8"))
        items = payload.get("entities", payload) if isinstance(payload, dict) else payload
        lineage = payload.get("lineage", []) if isinstance(payload, dict) else []
    elif path.suffix.casefold() == ".csv":
        lineage = []
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            items = []
            for row in csv.DictReader(handle):
                item = dict(row)
                item["aliases"] = _parse_multi(row.get("aliases"))
                items.append(item)
    else:
        raise ValueError("entity catalog must be .json or .csv")
    if not isinstance(items, list):
        raise ValueError("entity catalog must contain a list")
    return CatalogResolver(items, lineage=lineage)


def _sentences(note: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[。！？!?；;])|\n+", note) if part.strip()]


def _evidence_location(note: str) -> str:
    locations = []
    for key, label in (
        ("标题", "PAGE_TITLE"),
        ("正文第一段", "BODY_FIRST_PARAGRAPH"),
        ("正文", "PAGE_BODY"),
        ("公司介绍", "COMPANY_INTRODUCTION"),
        ("Logo", "LOGO_AREA"),
        ("工商", "LEGAL_REGISTRY_SECTION"),
    ):
        if key in note:
            locations.append(label)
    return "+".join(_unique(locations)) or "USER_NOTE"


def _quote_for(note: str, value: str) -> str:
    for sentence in _sentences(note):
        if value and value in sentence:
            return sentence
    return note


def _nature_values(text: str) -> list[str]:
    values = []
    matched_phrases = []
    for source, canonical in NATURE_ALIASES:
        if source in text and not any(source in phrase for phrase in matched_phrases):
            matched_phrases.append(source)
            values.append(canonical)
    return _unique(values)


def _reported_company_names(note: str, page_company_count: int | None) -> list[str]:
    names = []
    for match in COMPANY_NAME_FIELD_RE.finditer(note):
        value = _clean(match.group(1)).strip("“\"'”")
        if not value:
            continue
        if page_company_count and page_company_count > 1:
            names.extend(part.strip() for part in re.split(r"[、|]", value))
        else:
            names.append(value)
    return _unique(names)


def _organization_profile(name: str, explicitly_legal: bool = False) -> dict:
    """Classify display organizations without asserting an entity hierarchy."""
    clean_name = _clean(name)
    parenthetical = re.fullmatch(r"(.+?)[（(]([^）)]+集团)[）)]", clean_name)
    if parenthetical:
        return {
            "organization_kind": "RECRUITING_UNIT",
            "recruiting_unit_name": _clean(parenthetical.group(1)),
            "suggested_parent_company_name": _clean(parenthetical.group(2)),
            "parent_mapping_status": "CONFIRMATION_REQUIRED",
            "parent_mapping_evidence_type": "PARENTHETICAL_NAME_CANDIDATE",
        }
    if clean_name.endswith(RECRUITING_UNIT_SUFFIXES):
        return {
            "organization_kind": "RECRUITING_UNIT",
            "recruiting_unit_name": clean_name,
            "suggested_parent_company_name": "",
            "parent_mapping_status": "CONFIRMATION_REQUIRED",
            "parent_mapping_evidence_type": "",
        }
    if clean_name.endswith(RESEARCH_ORG_SUFFIXES):
        return {
            "organization_kind": "RESEARCH_ORGANIZATION_CANDIDATE",
            "recruiting_unit_name": clean_name,
            "suggested_parent_company_name": "",
            "parent_mapping_status": "LEGAL_STATUS_AND_PARENT_CONFIRMATION_REQUIRED",
            "parent_mapping_evidence_type": "",
        }
    if clean_name.endswith(GROUP_SUFFIXES):
        return {
            "organization_kind": "GROUP_PARENT_CANDIDATE",
            "recruiting_unit_name": "",
            "suggested_parent_company_name": "",
            "parent_mapping_status": "GROUP_LEGAL_ENTITY_CONFIRMATION_REQUIRED",
            "parent_mapping_evidence_type": "USER_REPORTED_GROUP_NAME",
        }
    if explicitly_legal:
        return {
            "organization_kind": "LEGAL_ENTITY",
            "recruiting_unit_name": "",
            "suggested_parent_company_name": "",
            "parent_mapping_status": "NOT_APPLICABLE",
            "parent_mapping_evidence_type": "",
        }
    return {
        "organization_kind": "UNVERIFIED_RECRUITING_SUBJECT",
        "recruiting_unit_name": clean_name,
        "suggested_parent_company_name": "",
        "parent_mapping_status": "LEGAL_ENTITY_CONFIRMATION_REQUIRED",
        "parent_mapping_evidence_type": "",
    }


def _company_names_from_contains(fragment: str) -> list[str]:
    pieces = re.split(r"(?:和|与|及|、|，|,)", fragment)
    names = []
    for piece in pieces:
        value = piece.strip(" “\"'”")
        value = re.sub(r"^(?:这个|该)?(?:页面|文章|链接)(?:中)?(?:包含|涉及|有|提到)", "", value)
        if LEGAL_SUFFIX_RE.fullmatch(value):
            names.append(value)
    return _unique(names)


def _extract_assignments(note: str) -> list[dict]:
    assignments = []
    for match in ASSIGNMENT_RE.finditer(note):
        title = _clean(match.group(1)).strip("“\"'”")
        company = _clean(match.group(2)).strip("“\"'”")
        title = re.sub(r"^(?:岗位|职位)\s*", "", title)
        if title and company:
            assignments.append({"job_title": title, "company_name": company, "quote": _clean(match.group(0)).lstrip("，,；;。")})
    return assignments


def _candidate_id(review_id: str, ordinal: int, name: str) -> str:
    digest = hashlib.sha256(f"{review_id}\0{ordinal}\0{name}".encode("utf-8")).hexdigest()[:16]
    return f"mvc-{digest}"


def _proposed_entity_id(name: str) -> str:
    digest = hashlib.sha256(_norm_name(name).encode("utf-8")).hexdigest()[:16]
    return f"proposed-employer-{digest}"


def _source_id_from_row(row: dict) -> tuple[str, bool]:
    explicit = _clean(row.get("source_id"))
    if explicit:
        return explicit, False
    prefixes = _unique(
        match.group(1)
        for value in _parse_multi(row.get("source_row_numbers"))
        if (match := re.match(r"^([^#\s]+)#\d+$", value))
    )
    return (prefixes[0], False) if len(prefixes) == 1 else ("", len(prefixes) > 1)


def _build_base_references(row: dict, lineage: list[dict]) -> list[dict]:
    raw_ids = _parse_multi(row.get("raw_record_ids"))
    source_rows = _parse_multi(row.get("source_row_numbers"))
    titles = _parse_multi(row.get("job_titles"))
    source_id, _ = _source_id_from_row(row)
    size = max(len(raw_ids), len(source_rows), len(titles), 1)

    def value_at(values, index):
        if len(values) == 1:
            return values[0]
        return values[index] if index < len(values) else ""

    references = []
    for index in range(size):
        raw_id = value_at(raw_ids, index)
        source_row_raw = value_at(source_rows, index)
        source_row_match = re.search(r"(?:^|#)(\d+)$", source_row_raw)
        source_row = source_row_match.group(1) if source_row_match else source_row_raw
        title = value_at(titles, index)
        matches = [
            item for item in lineage
            if (raw_id and _clean(item.get("raw_record_id")) == raw_id)
            or (source_row and str(item.get("row_number") or "") == source_row and _clean(item.get("source_id")) == source_id)
        ]
        normalized_matches = _unique(
            f"{_clean(item.get('raw_record_id'))}\0"
            f"{_clean(item.get('fusion_canonical_job_id'))}\0"
            f"{_clean(item.get('canonical_job_id'))}\0{_clean(item.get('root_job_id'))}"
            for item in matches
        ) or [f"{raw_id}\0\0\0"]
        for match_key in normalized_matches:
            resolved_raw_id, fusion_id, canonical_id, root_id = match_key.split("\0", 3)
            source_record_id = resolved_raw_id or (
                f"{source_id}#{source_row}" if source_id and source_row else ""
            )
            references.append({
                "source_id": source_id,
                "source_row_number": source_row,
                "raw_record_id": resolved_raw_id,
                "source_record_id": source_record_id,
                "job_title": title,
                "fusion_canonical_job_id": fusion_id,
                "canonical_job_id": canonical_id,
                "root_job_id": root_id,
            })
    return references


def structure_row(row: dict, resolver=None) -> dict:
    resolver = resolver or NullResolver()
    review_id = _clean(row.get("review_id"))
    note_raw = str(row.get("user_verification_note") or "")
    note = note_raw.strip()
    safe_link = _safe_url(row.get("verification_url"))
    current_entities = _parse_multi(row.get("employer_entity_id"))
    current_entity_flags = []
    if not current_entities:
        unresolved_current_names = []
        for current_name in _parse_multi(row.get("current_error_name")):
            current_matches = resolver.find_entities(current_name)
            if len(current_matches) == 1:
                current_entities.append(current_matches[0]["employer_id"])
            elif len(current_matches) > 1:
                current_entity_flags.append("AMBIGUOUS_CURRENT_EMPLOYER_ENTITY")
            else:
                unresolved_current_names.append(current_name)
        if unresolved_current_names or not current_entities:
            current_entity_flags.append("CURRENT_EMPLOYER_ENTITY_NOT_RESOLVED")
    current_entities = _unique(current_entities)
    if len(current_entities) > 1:
        current_entity_flags.append("MULTIPLE_CURRENT_EMPLOYER_ENTITIES")
    current_entity = current_entities[0] if len(current_entities) == 1 else ""
    source_id, ambiguous_source_id = _source_id_from_row(row)
    if ambiguous_source_id:
        current_entity_flags.append("AMBIGUOUS_SOURCE_ID")
    source_rows = _parse_multi(row.get("source_row_numbers"))
    raw_ids = _parse_multi(row.get("raw_record_ids"))
    lineage = resolver.resolve_lineage(source_id, source_rows, raw_ids)
    references = _build_base_references(row, lineage)

    page_count_match = PAGE_COMPANY_COUNT_RE.search(note)
    page_company_count = int(page_count_match.group(1)) if page_count_match else None
    link_invalid = bool(re.search(r"(?:链接|页面).{0,8}(?:失效|无效|打不开|不存在|已删除|404)", note, re.I))
    unable = bool(re.search(r"(?:无法|不能|未能|暂时无法).{0,8}(?:确认|核实|判断)", note))
    explicit_multiple = bool(
        (page_company_count is not None and page_company_count > 1)
        or re.search(r"(?:包含|涉及|提到|有).{0,80}(?:多家|两家|[A-Za-z\u4e00-\u9fff]+公司.{0,20}(?:和|与|及|、).{0,20}[A-Za-z\u4e00-\u9fff]+公司)", note)
    )
    explicit_single = bool(
        page_company_count == 1
        or re.search(r"(?:只|仅)(?:包含|涉及|提到|有).{0,12}(?:这一家|一家公司|该公司|这家公司)", note)
    )

    legal_names = _unique(match.group(1) for match in LEGAL_LABEL_RE.finditer(note))
    display_names = _unique(match.group(1) for match in DISPLAY_COMPANY_RE.finditer(note))
    reported_names = _reported_company_names(note, page_company_count)
    brand_names = _unique(match.group(1) for match in BRAND_RE.finditer(note))
    contains_names = []
    for match in PAGE_CONTAINS_RE.finditer(note):
        contains_names.extend(_company_names_from_contains(match.group(1)))
    assignment_facts = _extract_assignments(note)
    assignment_names = _unique(item["company_name"] for item in assignment_facts)
    all_names = _unique([*legal_names, *display_names, *reported_names, *contains_names, *assignment_names])
    if not all_names and brand_names:
        all_names = brand_names[:]

    nature_values = _nature_values(note)
    explicit_parent_match = EXPLICIT_PARENT_RE.search(note)
    explicit_parent_name = _clean(explicit_parent_match.group(1)) if explicit_parent_match else ""
    confirmation_basis_match = CONFIRMATION_BASIS_RE.search(note)
    confirmation_basis = (
        _clean(confirmation_basis_match.group(1)).strip("。；; ")
        if confirmation_basis_match else ""
    )
    note_without_template_count = re.sub(
        r"页面涉及几家公司\s*[：:]\s*[^；;。\n]*", "", note
    )

    evidence_type = (
        "LEGAL_REGISTRY" if "工商" in note
        else "PAGE_TEXT" if (
            any(term in confirmation_basis for term in ("正文", "标题", "页面", "文章", "Logo", "招聘主体"))
            or any(term in note_without_template_count for term in ("正文", "标题", "页面显示", "文章显示"))
            or (("页面" in note_without_template_count or "文章" in note_without_template_count) and any(
                term in note_without_template_count
                for term in ("显示", "写明", "注明", "明确", "包含", "涉及", "提到")
            ))
        )
        else "USER_VERIFICATION_NOTE"
    )
    location = _evidence_location(confirmation_basis or ("" if reported_names else note))
    candidates = []
    for ordinal, name in enumerate(all_names, 1):
        company_fact_names = {*legal_names, *display_names, *contains_names, *assignment_names}
        legal = name if (
            name in legal_names
            or (name in company_fact_names and name not in brand_names and LEGAL_SUFFIX_RE.fullmatch(name))
        ) else ""
        brand = ""
        if name in brand_names:
            brand = name
        elif len(all_names) == 1 and len(brand_names) == 1:
            brand = brand_names[0]
        if not legal and len(legal_names) == 1 and len(all_names) == 1:
            legal = legal_names[0]
        confirmed = legal or name
        exact = resolver.find_entities(legal or confirmed)
        organization = _organization_profile(confirmed, explicitly_legal=bool(legal))
        if explicit_parent_name:
            if organization["organization_kind"] == "LEGAL_ENTITY":
                organization["organization_kind"] = "SUBSIDIARY_CANDIDATE"
            organization["suggested_parent_company_name"] = explicit_parent_name
            organization["parent_mapping_status"] = "EXPLICIT_NOTE_PENDING_APPROVAL"
            organization["parent_mapping_evidence_type"] = "USER_NOTE_EXPLICIT"
        conflicts = []
        if len(exact) > 1:
            conflicts.append("AMBIGUOUS_EXISTING_ENTITY_MATCH")
        if brand and not legal:
            conflicts.append("BRAND_WITHOUT_LEGAL_ENTITY")
        if organization["organization_kind"] == "RECRUITING_UNIT":
            conflicts.extend(("RECRUITING_UNIT_NOT_INDEPENDENT_ENTITY", "PARENT_COMPANY_CONFIRMATION_REQUIRED"))
        elif organization["organization_kind"] == "RESEARCH_ORGANIZATION_CANDIDATE":
            conflicts.append("RESEARCH_ORGANIZATION_LEGAL_STATUS_CONFIRMATION_REQUIRED")
        elif organization["organization_kind"] == "GROUP_PARENT_CANDIDATE":
            conflicts.append("GROUP_LEGAL_ENTITY_CONFIRMATION_REQUIRED")
        elif organization["organization_kind"] == "UNVERIFIED_RECRUITING_SUBJECT":
            conflicts.append("LEGAL_ENTITY_NAME_NOT_CONFIRMED")
        if explicit_parent_name:
            conflicts.append("PARENT_COMPANY_MAPPING_REQUIRES_APPROVAL")
        candidate_clauses = [
            clause for clause in re.split(r"[，,；;。\n]+", note)
            if name in clause
        ]
        candidate_natures = _nature_values("；".join(candidate_clauses))
        if not candidate_natures and len(nature_values) == 1:
            candidate_natures = nature_values
        if len(candidate_natures) > 1 or (not candidate_natures and len(nature_values) > 1):
            conflicts.append("CONFLICTING_ENTERPRISE_NATURE")
        confidence = 0.96 if legal else (
            (0.82 if confirmation_basis else 0.68) if name in reported_names else 0.88
        )
        if brand and not legal:
            confidence = 0.62
        if evidence_type == "USER_VERIFICATION_NOTE":
            confidence = min(confidence, 0.84)
        independent_entity = organization["organization_kind"] in {"LEGAL_ENTITY", "SUBSIDIARY_CANDIDATE"}
        may_reuse_existing = (
            organization["organization_kind"] in {
                "LEGAL_ENTITY", "SUBSIDIARY_CANDIDATE", "GROUP_PARENT_CANDIDATE",
                "UNVERIFIED_RECRUITING_SUBJECT"
            }
            and len(exact) == 1
        )
        suggested_id = exact[0]["employer_id"] if may_reuse_existing else (
            _proposed_entity_id(confirmed) if independent_entity and confirmed else ""
        )
        resolution = (
            "REUSE_EXISTING_ENTITY" if may_reuse_existing
            else "CREATE_NEW_ENTITY" if independent_entity
            else "MANUAL_REVIEW_REQUIRED"
        )
        candidates.append({
            "candidate_id": _candidate_id(review_id, ordinal, confirmed),
            "candidate_ordinal": ordinal,
            "confirmed_company_name": confirmed,
            "legal_entity_name": legal,
            "brand_name": brand,
            "reported_company_name": name if name in reported_names else "",
            "job_display_name": organization["recruiting_unit_name"] or confirmed,
            "organization_kind": organization["organization_kind"],
            "recruiting_unit_name": organization["recruiting_unit_name"],
            "suggested_parent_company_name": organization["suggested_parent_company_name"],
            "parent_mapping_status": organization["parent_mapping_status"],
            "parent_mapping_evidence_type": organization["parent_mapping_evidence_type"],
            "parent_mapping_evidence_quote": (
                _quote_for(note, explicit_parent_name) if explicit_parent_name else ""
            ),
            "confirmation_basis": confirmation_basis,
            "enterprise_nature": candidate_natures[0] if len(candidate_natures) == 1 else "",
            "evidence_type": evidence_type,
            "evidence_quote": _quote_for(note, confirmed),
            "evidence_location": location,
            "confidence": confidence,
            "conflict_flags": conflicts,
            "suggested_employer_entity_id": suggested_id,
            "entity_resolution_action": resolution,
            "existing_entity_matches": exact,
        })

    multiple = (explicit_multiple and not (explicit_single and len(candidates) == 1)) or len(candidates) > 1
    conflict_flags = current_entity_flags[:]
    if link_invalid and candidates:
        conflict_flags.append("LINK_INVALID_WITH_ADDITIONAL_FACTS")
    if unable and candidates:
        conflict_flags.append("UNABLE_TO_CONFIRM_WITH_COMPANY_FACTS")
    if len(nature_values) > 1 and any(
        not candidate["enterprise_nature"] for candidate in candidates
    ):
        conflict_flags.append("CONFLICTING_ENTERPRISE_NATURE")
    if len(candidates) > 1 and not explicit_multiple and not assignment_facts:
        conflict_flags.append("CONFLICTING_COMPANY_NAMES")
    if candidates and any(
        ref["source_record_id"] and not ref["canonical_job_id"] and not ref["root_job_id"]
        for ref in references
    ):
        conflict_flags.append("LINEAGE_NOT_RESOLVED")

    candidate_by_name = {}
    for candidate in candidates:
        for value in (
            candidate["confirmed_company_name"], candidate["legal_entity_name"], candidate["brand_name"]
        ):
            if value:
                candidate_by_name[_norm_name(value)] = candidate

    assignments = []
    assigned_reference_keys = set()
    for fact in assignment_facts:
        company_target = _norm_name(fact["company_name"])
        candidate = candidate_by_name.get(company_target)
        if candidate is None:
            candidate = next((item for key, item in candidate_by_name.items() if key and (key in company_target or company_target in key)), None)
        matching_refs = [
            ref for ref in references
            if ref["job_title"] and (
                _norm_name(fact["job_title"]) in _norm_name(ref["job_title"])
                or _norm_name(ref["job_title"]) in _norm_name(fact["job_title"])
            )
        ]
        if not matching_refs and len(references) == 1:
            matching_refs = references
        if not candidate:
            conflict_flags.append("ASSIGNMENT_COMPANY_NOT_RESOLVED")
        if not matching_refs:
            conflict_flags.append("ASSIGNMENT_JOB_NOT_RESOLVED")
        for ref in matching_refs:
            assigned_reference_keys.add((ref["source_record_id"], ref["job_title"]))
            assignments.append({
                **ref,
                "job_title": ref["job_title"] or fact["job_title"],
                "candidate_id": candidate["candidate_id"] if candidate else "",
                "confirmed_company_name": candidate["confirmed_company_name"] if candidate else fact["company_name"],
                "assignment_basis": "USER_NOTE_EXPLICIT",
                "evidence_quote": fact["quote"],
                "confidence": 0.96 if candidate else 0.45,
                "needs_manual_review": not bool(candidate),
            })

    if len(candidates) == 1 and not assignments and not link_invalid and not unable:
        for ref in references:
            assignments.append({
                **ref,
                "candidate_id": candidates[0]["candidate_id"],
                "confirmed_company_name": candidates[0]["confirmed_company_name"],
                "assignment_basis": "SINGLE_COMPANY_PAGE_EXPLICIT",
                "evidence_quote": _quote_for(note, candidates[0]["confirmed_company_name"]),
                "confidence": min(candidates[0]["confidence"], 0.9),
                "needs_manual_review": False,
            })
    elif multiple:
        for ref in references:
            key = (ref["source_record_id"], ref["job_title"])
            if key not in assigned_reference_keys:
                assignments.append({
                    **ref,
                    "candidate_id": "",
                    "confirmed_company_name": "",
                    "assignment_basis": "UNRESOLVED_MULTI_COMPANY_PAGE",
                    "evidence_quote": "",
                    "confidence": 0.0,
                    "needs_manual_review": True,
                })
                conflict_flags.append("MISSING_JOB_COMPANY_ASSIGNMENT")

    unique_assignments = {}
    for assignment in assignments:
        key = (
            assignment.get("source_record_id", ""),
            assignment.get("fusion_canonical_job_id", ""),
            assignment.get("canonical_job_id", ""),
            assignment.get("root_job_id", ""),
            assignment.get("candidate_id", ""),
            assignment.get("job_title", ""),
        )
        unique_assignments[key] = assignment
    assignments = list(unique_assignments.values())

    candidate_conflicts = _unique(
        flag for candidate in candidates for flag in candidate["conflict_flags"]
    )
    conflict_flags = _unique([*conflict_flags, *candidate_conflicts])
    unresolved_assignments = any(item["needs_manual_review"] for item in assignments)
    brand_only = bool(candidates) and all(item["brand_name"] and not item["legal_entity_name"] for item in candidates)
    needs_manual = bool(conflict_flags or unresolved_assignments or brand_only)
    if candidates and min(candidate["confidence"] for candidate in candidates) < 0.85:
        needs_manual = True
    if unable and not link_invalid:
        needs_manual = True

    if not note:
        status = "PENDING_USER_NOTE"
        action = "KEEP_NAME_PENDING"
        needs_manual = True
    elif link_invalid:
        status = "LINK_INVALID"
        action = "NO_ACTION_LINK_INVALID" if not conflict_flags else "MANUAL_REVIEW_REQUIRED"
    elif unable:
        status = "UNABLE_TO_CONFIRM"
        action = "KEEP_NAME_PENDING" if not conflict_flags else "MANUAL_REVIEW_REQUIRED"
    elif not candidates:
        status = "MANUAL_REVIEW_REQUIRED"
        action = "MANUAL_REVIEW_REQUIRED"
        conflict_flags = _unique([*conflict_flags, "NO_EXPLICIT_COMPANY_FACT"])
        needs_manual = True
    elif needs_manual:
        status = "MANUAL_REVIEW_REQUIRED"
        action = "MANUAL_REVIEW_REQUIRED"
    elif multiple:
        status = "STRUCTURED_MULTIPLE_COMPANIES"
        action = "SPLIT_POLLUTED_ENTITY"
    else:
        status = "STRUCTURED_SINGLE_COMPANY"
        action = candidates[0]["entity_resolution_action"]

    confidence = 0.0
    if candidates:
        confidence = min(item["confidence"] for item in candidates)
    if assignments:
        confidence = min(confidence or 1.0, min(item["confidence"] for item in assignments))
    if needs_manual:
        confidence = min(confidence, 0.79)

    single = candidates[0] if len(candidates) == 1 else {}
    source_record_ids = _unique(item["source_record_id"] for item in references)
    canonical_ids = _unique(item["canonical_job_id"] for item in references)
    root_ids = _unique(item["root_job_id"] for item in references)
    result = {
        "review_id": review_id,
        "verification_url": safe_link["url"],
        "verification_url_redacted": safe_link["redacted"],
        "current_error_name": _clean(row.get("current_error_name")),
        "user_note_raw": note_raw,
        "review_status": status,
        "confirmed_company_name": single.get("confirmed_company_name", ""),
        "legal_entity_name": single.get("legal_entity_name", ""),
        "brand_name": single.get("brand_name", ""),
        "reported_company_name": single.get("reported_company_name", ""),
        "job_display_name": single.get("job_display_name", ""),
        "organization_kind": single.get("organization_kind", ""),
        "recruiting_unit_name": single.get("recruiting_unit_name", ""),
        "suggested_parent_company_name": single.get("suggested_parent_company_name", ""),
        "parent_mapping_status": single.get("parent_mapping_status", ""),
        "confirmation_basis": single.get("confirmation_basis", ""),
        "enterprise_nature": single.get("enterprise_nature", ""),
        "evidence_type": single.get("evidence_type", evidence_type if note else ""),
        "evidence_quote": single.get("evidence_quote", note if note else ""),
        "evidence_location": single.get("evidence_location", location if note else ""),
        "multiple_companies_on_page": multiple,
        "confidence": round(confidence, 4),
        "conflict_flags": conflict_flags,
        "needs_manual_review": needs_manual,
        "current_employer_entity_id": current_entity,
        "current_employer_entity_ids": current_entities,
        "suggested_employer_entity_id": single.get("suggested_employer_entity_id", ""),
        "suggested_entity_action": action,
        "source_record_ids": source_record_ids,
        "canonical_job_ids": canonical_ids,
        "root_job_ids": root_ids,
        "company_candidates": candidates,
        "job_assignment_candidates": assignments,
        "write_eligible": bool(
            not needs_manual and confidence >= 0.85 and action in {
                "REUSE_EXISTING_ENTITY", "CREATE_NEW_ENTITY", "SPLIT_POLLUTED_ENTITY"
            }
        ),
    }
    assert result["suggested_entity_action"] in ACTION_VALUES
    return result


def _hierarchy_question(candidate: dict) -> str:
    name = candidate.get("job_display_name") or candidate.get("confirmed_company_name") or "该招聘组织"
    parent = candidate.get("suggested_parent_company_name")
    kind = candidate.get("organization_kind")
    if kind == "GROUP_PARENT_CANDIDATE":
        return f"请确认“{name}”是集团展示名还是法律主体；如有工商全称，请同时提供。"
    if kind == "SUBSIDIARY_CANDIDATE":
        return f"请确认法律主体“{name}”与“{parent}”的母子公司关系。"
    if parent:
        return (
            f"请确认招聘组织“{name}”是否隶属于“{parent}”，并确认岗位库应展示的招聘主体全称。"
        )
    if kind == "RESEARCH_ORGANIZATION_CANDIDATE":
        return (
            f"请确认“{name}”是独立法律主体还是集团/公司的招聘组织；如有上级集团，请提供集团全称。"
        )
    if kind == "RECRUITING_UNIT":
        return f"请确认招聘组织“{name}”所属的集团或法律主体全称。"
    return ""


def _apply_org_hierarchy_candidates(results: list[dict]) -> None:
    """Suggest reviewable hierarchy candidates without asserting relationships."""
    all_candidates = [
        candidate
        for result in results
        for candidate in result["company_candidates"]
        if candidate.get("confirmed_company_name")
    ]
    for candidate in all_candidates:
        kind = candidate.get("organization_kind")
        if kind not in {
            "RECRUITING_UNIT", "RESEARCH_ORGANIZATION_CANDIDATE", "GROUP_PARENT_CANDIDATE",
            "SUBSIDIARY_CANDIDATE",
        }:
            candidate["parent_mapping_confidence"] = 0.0
            candidate["hierarchy_confirmation_question"] = ""
            continue
        current_name = _norm_name(candidate.get("job_display_name") or candidate["confirmed_company_name"])
        parent_name = candidate.get("suggested_parent_company_name", "")
        if not parent_name and kind not in {"GROUP_PARENT_CANDIDATE", "SUBSIDIARY_CANDIDATE"}:
            prefix_candidates = []
            for other in all_candidates:
                other_name = _norm_name(other.get("confirmed_company_name"))
                if (
                    other is not candidate
                    and len(other_name) >= 3
                    and current_name.startswith(other_name)
                    and current_name != other_name
                ):
                    prefix_candidates.append(other)
            if prefix_candidates:
                selected = max(prefix_candidates, key=lambda item: len(_norm_name(item["confirmed_company_name"])))
                parent_name = selected["confirmed_company_name"]
                candidate["suggested_parent_company_name"] = parent_name
                candidate["parent_mapping_status"] = "CONFIRMATION_REQUIRED"
                candidate["parent_mapping_evidence_type"] = "CROSS_REVIEW_NAME_PREFIX_CANDIDATE"
                candidate["parent_mapping_evidence_quote"] = ""
                candidate["conflict_flags"] = _unique([
                    *candidate["conflict_flags"], "PARENT_COMPANY_CONFIRMATION_REQUIRED"
                ])
        evidence_type = candidate.get("parent_mapping_evidence_type")
        candidate["parent_mapping_confidence"] = (
            0.78 if evidence_type == "USER_NOTE_EXPLICIT"
            else 0.55 if evidence_type == "PARENTHETICAL_NAME_CANDIDATE"
            else 0.45 if evidence_type == "CROSS_REVIEW_NAME_PREFIX_CANDIDATE"
            else 0.0
        )
        candidate["hierarchy_confirmation_question"] = _hierarchy_question(candidate)

    for result in results:
        questions = _unique(
            candidate.get("hierarchy_confirmation_question")
            for candidate in result["company_candidates"]
        )
        hierarchy_flags = _unique(
            flag
            for candidate in result["company_candidates"]
            for flag in candidate.get("conflict_flags", [])
            if flag in {
                "RECRUITING_UNIT_NOT_INDEPENDENT_ENTITY",
                "PARENT_COMPANY_CONFIRMATION_REQUIRED",
                "PARENT_COMPANY_MAPPING_REQUIRES_APPROVAL",
                "RESEARCH_ORGANIZATION_LEGAL_STATUS_CONFIRMATION_REQUIRED",
                "GROUP_LEGAL_ENTITY_CONFIRMATION_REQUIRED",
            }
        )
        result["organization_hierarchy_questions"] = questions
        result["organization_hierarchy_needs_confirmation"] = bool(questions)
        if hierarchy_flags:
            result["conflict_flags"] = _unique([*result["conflict_flags"], *hierarchy_flags])
            result["needs_manual_review"] = True
            result["write_eligible"] = False
            result["review_status"] = "MANUAL_REVIEW_REQUIRED"
            result["suggested_entity_action"] = "MANUAL_REVIEW_REQUIRED"
            result["confidence"] = min(float(result["confidence"]), 0.79)
        if len(result["company_candidates"]) == 1:
            candidate = result["company_candidates"][0]
            result["suggested_parent_company_name"] = candidate.get("suggested_parent_company_name", "")
            result["parent_mapping_status"] = candidate.get("parent_mapping_status", "")


def _apply_cross_review_conflicts(results: list[dict]) -> None:
    assignment_targets = defaultdict(set)
    assignment_results = defaultdict(set)
    nature_by_company = defaultdict(set)
    nature_results = defaultdict(set)
    for result in results:
        for candidate in result["company_candidates"]:
            key = _norm_name(candidate["legal_entity_name"] or candidate["confirmed_company_name"])
            nature = candidate.get("enterprise_nature")
            if key and nature:
                nature_by_company[key].add(nature)
                nature_results[key].add(result["review_id"])
        for assignment in result["job_assignment_candidates"]:
            target = _norm_name(assignment.get("confirmed_company_name"))
            for ref in _unique([
                assignment.get("source_record_id"),
                assignment.get("fusion_canonical_job_id"),
                assignment.get("canonical_job_id"),
                assignment.get("root_job_id"),
            ]):
                if ref and target:
                    assignment_targets[ref].add(target)
                    assignment_results[ref].add(result["review_id"])
    affected = defaultdict(set)
    for ref, targets in assignment_targets.items():
        if len(targets) > 1:
            for review_id in assignment_results[ref]:
                affected[review_id].add("CROSS_REVIEW_SOURCE_ASSIGNMENT_CONFLICT")
    for key, values in nature_by_company.items():
        if len(values) > 1:
            for review_id in nature_results[key]:
                affected[review_id].add("CROSS_REVIEW_ENTERPRISE_NATURE_CONFLICT")
    for result in results:
        flags = sorted(affected.get(result["review_id"], set()))
        if not flags:
            continue
        result["conflict_flags"] = _unique([*result["conflict_flags"], *flags])
        result["needs_manual_review"] = True
        result["write_eligible"] = False
        result["review_status"] = "MANUAL_REVIEW_REQUIRED"
        result["suggested_entity_action"] = "MANUAL_REVIEW_REQUIRED"
        result["confidence"] = min(float(result["confidence"]), 0.79)


def structure_rows(rows: list[dict], resolver=None) -> list[dict]:
    results = [structure_row(row, resolver=resolver) for row in rows]
    _apply_org_hierarchy_candidates(results)
    _apply_cross_review_conflicts(results)
    return results


def summarize(results: list[dict]) -> dict:
    actions = [result["suggested_entity_action"] for result in results]
    all_assignments = [item for result in results for item in result["job_assignment_candidates"]]
    hierarchy_candidates = [
        candidate
        for result in results
        for candidate in result["company_candidates"]
        if candidate.get("organization_kind") in {
            "RECRUITING_UNIT", "RESEARCH_ORGANIZATION_CANDIDATE", "GROUP_PARENT_CANDIDATE",
            "SUBSIDIARY_CANDIDATE",
        }
    ]
    return {
        "input_note_count": sum(bool(result["user_note_raw"].strip()) for result in results),
        "input_row_count": len(results),
        "structured_success_count": sum(bool(result["company_candidates"]) for result in results),
        "unable_to_confirm_count": sum(result["review_status"] == "UNABLE_TO_CONFIRM" for result in results),
        "invalid_link_count": sum(result["review_status"] == "LINK_INVALID" for result in results),
        "multiple_company_page_count": sum(result["multiple_companies_on_page"] for result in results),
        "reuse_existing_entity_count": sum(
            candidate["entity_resolution_action"] == "REUSE_EXISTING_ENTITY"
            for result in results for candidate in result["company_candidates"]
        ),
        "create_new_entity_count": sum(
            candidate["entity_resolution_action"] == "CREATE_NEW_ENTITY"
            for result in results for candidate in result["company_candidates"]
        ),
        "split_polluted_entity_count": actions.count("SPLIT_POLLUTED_ENTITY"),
        "manual_reconfirmation_count": sum(result["needs_manual_review"] for result in results),
        "organization_hierarchy_candidate_count": len(hierarchy_candidates),
        "organization_hierarchy_unique_name_count": len(_unique(
            candidate.get("job_display_name") or candidate.get("confirmed_company_name")
            for candidate in hierarchy_candidates
        )),
        "parent_company_candidate_count": sum(
            bool(candidate.get("suggested_parent_company_name"))
            for candidate in hierarchy_candidates
        ),
        "job_count": len(_unique(
            item.get("canonical_job_id") or item.get("job_title") or item.get("source_record_id")
            for item in all_assignments
        )),
        "source_record_count": len(_unique(
            item for result in results for item in result["source_record_ids"]
        )),
        "write_eligible_review_count_after_confirmation": sum(result["write_eligible"] for result in results),
        "database_modified_count": 0,
    }


def build_report(results: list[dict], input_path: Path, resolver_kind: str) -> dict:
    summary = summarize(results)
    return {
        "schemaVersion": SCHEMA_VERSION,
        "ruleVersion": RULE_VERSION,
        "generatedAt": _utc_now(),
        "mode": "DRY_RUN_ONLY",
        "readOnly": True,
        "databaseModified": False,
        "databaseModifiedCount": 0,
        "inputFile": input_path.name,
        "resolver": resolver_kind,
        "summary": summary,
        "estimatedWritesAfterExplicitApproval": {
            "manual_verification_reviews_insert": summary["input_row_count"],
            "company_candidates_insert": sum(len(result["company_candidates"]) for result in results),
            "job_assignments_insert": sum(len(result["job_assignment_candidates"]) for result in results),
            "employer_entities_create": sum(
                candidate["entity_resolution_action"] == "CREATE_NEW_ENTITY"
                and result["write_eligible"]
                for result in results for candidate in result["company_candidates"]
            ),
            "employer_entities_reuse": sum(
                candidate["entity_resolution_action"] == "REUSE_EXISTING_ENTITY"
                and result["write_eligible"]
                for result in results for candidate in result["company_candidates"]
            ),
            "production_updates_this_run": 0,
        },
        "results": results,
    }


def _json_cell(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _csv_safe(value):
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def write_json(report: dict, path: Path) -> None:
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_csv(report: dict, path: Path) -> None:
    fields = [
        "review_id", "verification_url", "current_error_name", "user_note_raw",
        "review_status", "candidate_id", "confirmed_company_name", "legal_entity_name",
        "brand_name", "reported_company_name", "job_display_name", "organization_kind",
        "recruiting_unit_name", "suggested_parent_company_name", "parent_mapping_status",
        "parent_mapping_evidence_type", "parent_mapping_confidence",
        "hierarchy_confirmation_question", "confirmation_basis", "enterprise_nature",
        "evidence_type", "evidence_quote",
        "evidence_location", "multiple_companies_on_page", "confidence", "conflict_flags_json",
        "needs_manual_review", "current_employer_entity_id", "current_employer_entity_ids_json",
        "suggested_employer_entity_id",
        "suggested_entity_action", "entity_resolution_action", "source_record_id",
        "fusion_canonical_job_id", "canonical_job_id", "root_job_id", "job_title", "assignment_basis",
        "assignment_confidence", "write_eligible",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for result in report["results"]:
            candidates = result["company_candidates"] or [{}]
            assignments_by_candidate = defaultdict(list)
            for assignment in result["job_assignment_candidates"]:
                assignments_by_candidate[assignment.get("candidate_id", "")].append(assignment)
            for candidate in candidates:
                assignments = assignments_by_candidate.get(candidate.get("candidate_id", "")) or (
                    result["job_assignment_candidates"] if not candidate else [{}]
                ) or [{}]
                for assignment in assignments:
                    output_row = {
                        "review_id": result["review_id"],
                        "verification_url": result["verification_url"],
                        "current_error_name": result["current_error_name"],
                        "user_note_raw": result["user_note_raw"],
                        "review_status": result["review_status"],
                        "candidate_id": candidate.get("candidate_id", ""),
                        "confirmed_company_name": candidate.get("confirmed_company_name", ""),
                        "legal_entity_name": candidate.get("legal_entity_name", ""),
                        "brand_name": candidate.get("brand_name", ""),
                        "reported_company_name": candidate.get("reported_company_name", ""),
                        "job_display_name": candidate.get("job_display_name", ""),
                        "organization_kind": candidate.get("organization_kind", ""),
                        "recruiting_unit_name": candidate.get("recruiting_unit_name", ""),
                        "suggested_parent_company_name": candidate.get("suggested_parent_company_name", ""),
                        "parent_mapping_status": candidate.get("parent_mapping_status", ""),
                        "parent_mapping_evidence_type": candidate.get("parent_mapping_evidence_type", ""),
                        "parent_mapping_confidence": candidate.get("parent_mapping_confidence", ""),
                        "hierarchy_confirmation_question": candidate.get("hierarchy_confirmation_question", ""),
                        "confirmation_basis": candidate.get("confirmation_basis", ""),
                        "enterprise_nature": candidate.get("enterprise_nature", ""),
                        "evidence_type": candidate.get("evidence_type", result["evidence_type"]),
                        "evidence_quote": candidate.get("evidence_quote", result["evidence_quote"]),
                        "evidence_location": candidate.get("evidence_location", result["evidence_location"]),
                        "multiple_companies_on_page": result["multiple_companies_on_page"],
                        "confidence": candidate.get("confidence", result["confidence"]),
                        "conflict_flags_json": _json_cell(result["conflict_flags"]),
                        "needs_manual_review": result["needs_manual_review"],
                        "current_employer_entity_id": result["current_employer_entity_id"],
                        "current_employer_entity_ids_json": _json_cell(result["current_employer_entity_ids"]),
                        "suggested_employer_entity_id": candidate.get("suggested_employer_entity_id", ""),
                        "suggested_entity_action": result["suggested_entity_action"],
                        "entity_resolution_action": candidate.get("entity_resolution_action", ""),
                        "source_record_id": assignment.get("source_record_id", ""),
                        "fusion_canonical_job_id": assignment.get("fusion_canonical_job_id", ""),
                        "canonical_job_id": assignment.get("canonical_job_id", ""),
                        "root_job_id": assignment.get("root_job_id", ""),
                        "job_title": assignment.get("job_title", ""),
                        "assignment_basis": assignment.get("assignment_basis", ""),
                        "assignment_confidence": assignment.get("confidence", ""),
                        "write_eligible": result["write_eligible"],
                    }
                    writer.writerow({key: _csv_safe(value) for key, value in output_row.items()})


def _pill(value: str, danger=False) -> str:
    css = "pill danger" if danger else "pill"
    return f'<span class="{css}">{html.escape(str(value))}</span>'


def write_html(report: dict, path: Path) -> None:
    summary = report["summary"]
    stat_labels = [
        ("输入备注", "input_note_count"), ("成功结构化", "structured_success_count"),
        ("无法确认", "unable_to_confirm_count"), ("链接失效", "invalid_link_count"),
        ("多公司页面", "multiple_company_page_count"), ("建议复用实体", "reuse_existing_entity_count"),
        ("建议新建实体", "create_new_entity_count"), ("建议拆分污染实体", "split_polluted_entity_count"),
        ("待人工二次确认", "manual_reconfirmation_count"), ("涉及岗位", "job_count"),
        ("涉及 source record", "source_record_count"), ("正式数据库修改", "database_modified_count"),
    ]
    stats = "".join(
        f"<div class='stat'><strong>{summary[key]}</strong><span>{html.escape(label)}</span></div>"
        for label, key in stat_labels
    )
    sections = []
    for result in report["results"]:
        candidates = []
        for candidate in result["company_candidates"]:
            candidates.append(
                "<tr>"
                f"<td>{html.escape(candidate['confirmed_company_name'])}</td>"
                f"<td>{html.escape(candidate['legal_entity_name'] or '未提供')}</td>"
                f"<td>{html.escape(candidate['brand_name'] or '未提供')}</td>"
                f"<td>{html.escape(candidate['enterprise_nature'] or '未提供')}</td>"
                f"<td>{html.escape(candidate['suggested_employer_entity_id'])}<br><small>{html.escape(candidate['entity_resolution_action'])}</small></td>"
                f"<td>{candidate['confidence']:.2f}</td></tr>"
            )
        if not candidates:
            candidates.append("<tr><td colspan='6'>未提取到明确公司事实</td></tr>")
        assignments = []
        for item in result["job_assignment_candidates"]:
            assignments.append(
                "<tr>"
                f"<td>{html.escape(item.get('job_title') or '未记录')}</td>"
                f"<td>{html.escape(item.get('source_record_id') or '未解析')}</td>"
                f"<td>{html.escape(item.get('canonical_job_id') or '未解析')}"
                f"<br><small>fusion: {html.escape(item.get('fusion_canonical_job_id') or '未解析')}</small></td>"
                f"<td>{html.escape(item.get('root_job_id') or '未解析')}</td>"
                f"<td>{html.escape(item.get('confirmed_company_name') or '待确认')}</td>"
                f"<td>{html.escape(item.get('assignment_basis') or '')}</td></tr>"
            )
        if not assignments:
            assignments.append("<tr><td colspan='6'>没有可映射的岗位/source record</td></tr>")
        conflicts = " ".join(_pill(flag, True) for flag in result["conflict_flags"]) or "无"
        note_html = html.escape(result["user_note_raw"]).replace("\n", "<br>") or "<em>未填写</em>"
        link = (
            f"<a href=\"{html.escape(result['verification_url'], quote=True)}\" target=\"_blank\" rel=\"noopener noreferrer\">"
            f"{html.escape(result['verification_url'])}</a>" if result["verification_url"] else "无有效链接"
        )
        sections.append(
            "<section>"
            f"<header><div><h2>{html.escape(result['review_id'])}</h2><p>{html.escape(result['current_error_name'])} · {link}</p></div>"
            f"<div>{_pill(result['review_status'], result['needs_manual_review'])} {_pill(result['suggested_entity_action'], result['needs_manual_review'])}</div></header>"
            "<div class='facts'>"
            f"<div><span>原 employer entity</span><b>{html.escape(' / '.join(result['current_employer_entity_ids']) or '未解析')}</b></div>"
            f"<div><span>多公司页面</span><b>{'是' if result['multiple_companies_on_page'] else '否'}</b></div>"
            f"<div><span>置信度</span><b>{result['confidence']:.2f}</b></div>"
            f"<div><span>待人工确认</span><b>{'是' if result['needs_manual_review'] else '否'}</b></div></div>"
            f"<h3>用户原始备注</h3><blockquote>{note_html}</blockquote>"
            f"<p><b>证据：</b>{html.escape(result['evidence_quote'] or '无')}<br><small>{html.escape(result['evidence_type'])} · {html.escape(result['evidence_location'])}</small></p>"
            f"<p><b>冲突及待确认项：</b>{conflicts}</p>"
            "<h3>公司候选</h3><div class='table-wrap'><table><thead><tr><th>真实公司名</th><th>法律主体</th><th>品牌名</th><th>企业性质</th><th>建议实体</th><th>置信度</th></tr></thead>"
            f"<tbody>{''.join(candidates)}</tbody></table></div>"
            "<h3>岗位与来源重新归属候选</h3><div class='table-wrap'><table><thead><tr><th>岗位</th><th>source record</th><th>canonical job</th><th>root job</th><th>公司候选</th><th>依据</th></tr></thead>"
            f"<tbody>{''.join(assignments)}</tbody></table></div></section>"
        )
    body = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>JobRadar 人工核实 dry-run</title><style>
:root{{--ink:#17201d;--muted:#65716b;--line:#d8dfdb;--paper:#fff;--wash:#f3f6f4;--accent:#176a4a;--danger:#a2322b}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--wash);color:var(--ink);font:14px/1.55 system-ui,sans-serif}}
main{{max-width:1280px;margin:auto;padding:28px 20px 60px}}h1{{font-size:28px;margin:0 0 4px}}h2{{font-size:18px;margin:0}}h3{{font-size:14px;margin:20px 0 8px}}p{{margin:4px 0 12px}}.lead{{color:var(--muted)}}
.stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(135px,1fr));gap:1px;background:var(--line);border:1px solid var(--line);margin:22px 0}}
.stat{{background:var(--paper);padding:13px}}.stat strong{{display:block;font-size:23px}}.stat span,.facts span,small{{color:var(--muted)}}
section{{background:var(--paper);border:1px solid var(--line);margin:18px 0;padding:20px;border-radius:6px}}header{{display:flex;justify-content:space-between;gap:18px;align-items:flex-start;flex-wrap:wrap}}
.facts{{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:10px;margin:14px 0}}.facts div{{border-top:1px solid var(--line);padding-top:8px}}.facts b{{display:block;overflow-wrap:anywhere}}
.pill{{display:inline-block;border:1px solid #8db5a4;color:var(--accent);padding:3px 7px;border-radius:4px;font:11px ui-monospace,monospace;margin:2px}}.pill.danger{{border-color:#d6a09c;color:var(--danger)}}
blockquote{{margin:8px 0;padding:12px;border-left:3px solid var(--accent);background:#f7faf8;white-space:normal}}a{{color:var(--accent);overflow-wrap:anywhere}}.table-wrap{{overflow-x:auto}}
table{{width:100%;border-collapse:collapse;font-size:12px}}th,td{{border:1px solid var(--line);padding:8px;vertical-align:top;text-align:left}}th{{background:#eef3f0;white-space:nowrap}}
@media(max-width:600px){{main{{padding:18px 10px}}section{{padding:14px}}h1{{font-size:23px}}}}
</style></head><body><main><h1>人工核实结构化 dry-run</h1>
<p class="lead">只读审核包 · {html.escape(report['generatedAt'])} · 正式数据库修改 0</p>
<div class="stats">{stats}</div>{''.join(sections)}</main></body></html>"""
    path.write_text(body + "\n", encoding="utf-8")


def build_hierarchy_review(report: dict) -> dict:
    records = []
    for result in report["results"]:
        assignments_by_candidate = defaultdict(list)
        for assignment in result["job_assignment_candidates"]:
            assignments_by_candidate[assignment.get("candidate_id", "")].append(assignment)
        for candidate in result["company_candidates"]:
            if candidate.get("organization_kind") not in {
                "RECRUITING_UNIT", "RESEARCH_ORGANIZATION_CANDIDATE", "GROUP_PARENT_CANDIDATE",
                "SUBSIDIARY_CANDIDATE",
            }:
                continue
            assignments = assignments_by_candidate.get(candidate["candidate_id"], [])
            records.append({
                "review_id": result["review_id"],
                "verification_url": result["verification_url"],
                "current_error_name": result["current_error_name"],
                "user_note_raw": result["user_note_raw"],
                "candidate_id": candidate["candidate_id"],
                "reported_company_name": candidate.get("reported_company_name", ""),
                "job_display_name": candidate.get("job_display_name", ""),
                "organization_kind": candidate.get("organization_kind", ""),
                "recruiting_unit_name": candidate.get("recruiting_unit_name", ""),
                "suggested_parent_company_name": candidate.get("suggested_parent_company_name", ""),
                "parent_mapping_status": candidate.get("parent_mapping_status", ""),
                "parent_mapping_evidence_type": candidate.get("parent_mapping_evidence_type", ""),
                "parent_mapping_evidence_quote": candidate.get("parent_mapping_evidence_quote", ""),
                "parent_mapping_confidence": candidate.get("parent_mapping_confidence", 0.0),
                "company_name_confidence": candidate.get("confidence", 0.0),
                "enterprise_nature": candidate.get("enterprise_nature", ""),
                "confirmation_basis": candidate.get("confirmation_basis", ""),
                "evidence_type": candidate.get("evidence_type", ""),
                "evidence_quote": candidate.get("evidence_quote", ""),
                "hierarchy_confirmation_question": candidate.get("hierarchy_confirmation_question", ""),
                "conflict_flags": candidate.get("conflict_flags", []),
                "existing_entity_matches": candidate.get("existing_entity_matches", []),
                "current_employer_entity_ids": result["current_employer_entity_ids"],
                "source_record_ids": _unique(
                    assignment.get("source_record_id") for assignment in assignments
                ) or result["source_record_ids"],
                "canonical_job_ids": _unique(
                    assignment.get("canonical_job_id") for assignment in assignments
                ) or result["canonical_job_ids"],
                "root_job_ids": _unique(
                    assignment.get("root_job_id") for assignment in assignments
                ) or result["root_job_ids"],
                "job_titles": _unique(assignment.get("job_title") for assignment in assignments),
                "write_eligible": False,
            })

    grouped_questions = {}
    for record in records:
        key = (
            _norm_name(record["job_display_name"]),
            _norm_name(record["suggested_parent_company_name"]),
            record["organization_kind"],
        )
        if key not in grouped_questions:
            grouped_questions[key] = {
                "question_id": "",
                "job_display_name": record["job_display_name"],
                "organization_kind": record["organization_kind"],
                "suggested_parent_company_name": record["suggested_parent_company_name"],
                "parent_mapping_confidence": record["parent_mapping_confidence"],
                "question": record["hierarchy_confirmation_question"],
                "review_ids": [],
                "verification_urls": [],
                "job_titles": [],
                "source_record_ids": [],
            }
        item = grouped_questions[key]
        item["review_ids"] = _unique([*item["review_ids"], record["review_id"]])
        item["verification_urls"] = _unique([*item["verification_urls"], record["verification_url"]])
        item["job_titles"] = _unique([*item["job_titles"], *record["job_titles"]])
        item["source_record_ids"] = _unique([*item["source_record_ids"], *record["source_record_ids"]])
    questions = sorted(
        grouped_questions.values(),
        key=lambda item: (item["organization_kind"], item["job_display_name"]),
    )
    for index, item in enumerate(questions, 1):
        item["question_id"] = f"ORG-{index:03d}"
    return {
        "schemaVersion": "jobradar.company-organization-hierarchy-review/v1",
        "generatedAt": report["generatedAt"],
        "mode": "READ_ONLY_CANDIDATE_REVIEW",
        "databaseModified": False,
        "databaseModifiedCount": 0,
        "summary": {
            "candidate_record_count": len(records),
            "unique_organization_count": len(questions),
            "parent_name_suggested_count": sum(bool(item["suggested_parent_company_name"]) for item in questions),
            "confirmation_question_count": len(questions),
            "write_eligible_count": 0,
        },
        "records": records,
        "questions": questions,
    }


def write_hierarchy_csv(review: dict, path: Path) -> None:
    fields = [
        "review_id", "candidate_id", "current_error_name", "reported_company_name",
        "job_display_name", "organization_kind", "recruiting_unit_name",
        "suggested_parent_company_name", "parent_mapping_status",
        "parent_mapping_evidence_type", "parent_mapping_confidence",
        "company_name_confidence", "enterprise_nature", "confirmation_basis",
        "evidence_type", "evidence_quote",
        "hierarchy_confirmation_question", "conflict_flags_json",
        "current_employer_entity_ids_json", "source_record_ids_json",
        "canonical_job_ids_json", "root_job_ids_json", "job_titles_json",
        "verification_url", "user_note_raw", "write_eligible",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for record in review["records"]:
            row = {key: record.get(key, "") for key in fields}
            for source, target in (
                ("conflict_flags", "conflict_flags_json"),
                ("current_employer_entity_ids", "current_employer_entity_ids_json"),
                ("source_record_ids", "source_record_ids_json"),
                ("canonical_job_ids", "canonical_job_ids_json"),
                ("root_job_ids", "root_job_ids_json"),
                ("job_titles", "job_titles_json"),
            ):
                row[target] = _json_cell(record.get(source, []))
            writer.writerow({key: _csv_safe(value) for key, value in row.items()})


def write_hierarchy_html(review: dict, path: Path) -> None:
    rows = []
    for item in review["questions"]:
        links = "<br>".join(
            f'<a href="{html.escape(url, quote=True)}" target="_blank" rel="noopener noreferrer">链接 {index}</a>'
            for index, url in enumerate(item["verification_urls"], 1)
        ) or "无有效链接"
        rows.append(
            "<tr>"
            f"<td>{html.escape(item['question_id'])}</td>"
            f"<td><b>{html.escape(item['job_display_name'])}</b><br><small>{html.escape(item['organization_kind'])}</small></td>"
            f"<td>{html.escape(item['suggested_parent_company_name'] or '待确认')}</td>"
            f"<td>{item['parent_mapping_confidence']:.2f}</td>"
            f"<td>{html.escape(item['question'])}</td>"
            f"<td>{html.escape(' / '.join(item['review_ids']))}<br>{links}</td>"
            f"<td>{html.escape('；'.join(item['job_titles']) or '未解析')}</td>"
            "</tr>"
        )
    summary = review["summary"]
    body = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>招聘组织层级候选核对</title>
<style>body{{font:14px/1.55 system-ui,sans-serif;margin:0;background:#f4f6f5;color:#18201d}}main{{max-width:1500px;margin:auto;padding:24px}}h1{{margin:0}}p{{color:#5f6d66}}table{{width:100%;border-collapse:collapse;background:#fff}}th,td{{border:1px solid #d7dfdb;padding:8px;vertical-align:top;text-align:left}}th{{background:#edf2ef;position:sticky;top:0}}a{{color:#176a4a}}small{{color:#66736d}}.summary{{display:flex;gap:18px;flex-wrap:wrap;margin:16px 0}}.summary b{{font-size:20px;display:block}}</style>
</head><body><main><h1>集团主体 / 招聘组织候选映射</h1>
<p>只读候选报告。前缀和括号仅用于提出问题，不构成实体关系证据；正式数据库修改 0。</p>
<div class="summary"><span><b>{summary['unique_organization_count']}</b>待确认组织</span><span><b>{summary['parent_name_suggested_count']}</b>带父公司候选</span><span><b>0</b>可写关系</span></div>
<table><thead><tr><th>问题</th><th>招聘展示名</th><th>父公司候选</th><th>关系置信度</th><th>需确认</th><th>记录与链接</th><th>岗位</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
</main></body></html>"""
    path.write_text(body + "\n", encoding="utf-8")


def write_hierarchy_questions(review: dict, path: Path) -> None:
    lines = [
        "# 集团主体 / 招聘组织人工确认问题",
        "",
        "以下均为只读候选。名称前缀、括号或组织后缀不构成已确认的实体关系。",
        "",
    ]
    for item in review["questions"]:
        lines.extend([
            f"## {item['question_id']} · {item['job_display_name']}",
            "",
            f"- 组织类型候选：`{item['organization_kind']}`",
            f"- 父公司候选：{item['suggested_parent_company_name'] or '无'}",
            f"- 关系置信度：{item['parent_mapping_confidence']:.2f}",
            f"- 需确认：{item['question']}",
            f"- review_id：{'、'.join(item['review_ids'])}",
            "",
        ])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_dry_run_sql(report: dict, path: Path) -> None:
    eligible = [result for result in report["results"] if result["write_eligible"]]
    blocked = [result for result in report["results"] if not result["write_eligible"]]
    lines = [
        "-- JobRadar manual company verification dry-run plan.",
        "-- This file intentionally contains no INSERT, UPDATE, DELETE, or DDL.",
        "-- Apply docs/sql/company_manual_verification_schema_draft.sql only after separate approval.",
        "BEGIN TRANSACTION READ ONLY;",
        "",
        "SELECT 'manual_verification_schema_present' AS check_name,",
        "       to_regclass('public.manual_company_verification_reviews') IS NOT NULL AS passed;",
        "",
        f"-- Reviews structurally eligible after a separate user confirmation: {len(eligible)}",
        f"-- Reviews blocked from writes: {len(blocked)}",
    ]
    for result in report["results"]:
        state = "ELIGIBLE_AFTER_CONFIRMATION" if result["write_eligible"] else "BLOCKED"
        flags = "|".join(result["conflict_flags"]) or "none"
        lines.append(
            f"-- {result['review_id']}: {state}; action={result['suggested_entity_action']}; conflicts={flags}"
        )
    lines.extend(["", "ROLLBACK;", ""])
    path.write_text("\n".join(lines), encoding="utf-8")


def write_rollback_plan(report: dict, path: Path) -> None:
    content = f"""# Company manual verification rollback plan

Generated: {report['generatedAt']}

This dry-run changed **0** production rows. No rollback is required for this run.

For a future approved write:

1. Create a PostgreSQL restore point and a verified logical backup before opening the transaction.
2. Insert the immutable raw note and its input hash first.
3. Insert normalized evidence, company candidates, and job assignments.
4. Create/reuse employer entities, then change source/job/company mappings.
5. Preserve the polluted employer and append before/after evidence; never delete source history.
6. Rebuild public company/job projections inside the same controlled operation.
7. Run `scripts/validate_company_manual_verification_write.py` before commit.
8. On any failed invariant, `ROLLBACK`; after commit, restore the saved mappings from the audit batch and rebuild projections.

Expected future eligible reviews after explicit confirmation: {report['summary']['write_eligible_review_count_after_confirmation']}.
Current formal database modifications: 0.
"""
    path.write_text(content, encoding="utf-8")


def write_outputs(report: dict, output_dir: Path) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    hierarchy_review = build_hierarchy_review(report)
    paths = {
        "json": output_dir / "company-manual-verification-dry-run.json",
        "csv": output_dir / "company-manual-verification-dry-run.csv",
        "html": output_dir / "company-manual-verification-dry-run.html",
        "hierarchy_json": output_dir / "company-organization-hierarchy-review.json",
        "hierarchy_csv": output_dir / "company-organization-hierarchy-review.csv",
        "hierarchy_html": output_dir / "company-organization-hierarchy-review.html",
        "hierarchy_questions": output_dir / "company-organization-hierarchy-confirmation-questions.md",
    }
    write_json(report, paths["json"])
    write_csv(report, paths["csv"])
    write_html(report, paths["html"])
    write_json(hierarchy_review, paths["hierarchy_json"])
    write_hierarchy_csv(hierarchy_review, paths["hierarchy_csv"])
    write_hierarchy_html(hierarchy_review, paths["hierarchy_html"])
    write_hierarchy_questions(hierarchy_review, paths["hierarchy_questions"])
    return paths
