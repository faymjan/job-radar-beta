#!/usr/bin/env node
/** Read and validate GPT governance XLSX results into a deterministic JSON payload. */

import crypto from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { FileBlob, SpreadsheetFile } from "@oai/artifact-tool";

const INDUSTRY_TAXONOMY = new Set([
  "互联网/软件", "人工智能", "金融/银行", "教育", "医药/医疗", "制造业",
  "能源/化工", "汽车/交通", "零售/消费", "房地产/建筑", "传媒/游戏",
  "专业服务", "科研/公共服务", "其他",
]);
const ENTERPRISE_NATURE_TAXONOMY = new Set([
  "央企", "地方国企", "其他国有企业", "民营企业", "外商独资", "中外合资",
  "其他外资企业", "事业单位", "政府或公共机构", "集体企业", "其他",
]);
const LOCATION_TYPES = new Set([
  "CITY", "MULTI_CITY", "NATIONWIDE", "NATIONWIDE_WITH_EXPLICIT_CITIES",
  "PROVINCE_ONLY", "REMOTE", "REMOTE_INTERNATIONAL", "INTERNATIONAL",
  "INTERNATIONAL_REGION", "MULTI_INTERNATIONAL", "OVERSEAS", "CITY_WITH_OVERSEAS",
  "MULTI_CITY_WITH_OVERSEAS", "REGION_MULTI_PROVINCE",
]);
const SENSITIVE_QUERY_KEY = /(?:password|passwd|cookie|session|secret|token|smtp|api[_-]?key|authorization|credential)/i;
const PENDING_SOURCE_TYPE = "GOVERNANCE_HANDOFF_PENDING";
const PROVENANCE_MODES = new Set([
  "EXTERNAL_URL", "SOURCE_RECORD_DERIVED", "SUBJECT_FIELD_DERIVED",
  "SUBJECT_FIELD_DERIVED_STRICT", "DETERMINISTIC_DICTIONARY",
]);
const INTERNAL_MODE_BY_EVIDENCE = new Map([
  ["RAW_LOCATION_EXPLICIT_CITY", "SOURCE_RECORD_DERIVED"],
  ["RAW_LOCATION_NATIONWIDE", "SOURCE_RECORD_DERIVED"],
  ["RAW_LOCATION_PROVINCE_ONLY", "SOURCE_RECORD_DERIVED"],
  ["KNOWN_COUNTY_REGION_MAPPING", "DETERMINISTIC_DICTIONARY"],
  ["ENTITY_NAME_EXPLICIT_SECTOR", "SUBJECT_FIELD_DERIVED"],
  ["LEGAL_ENTITY_CLUE:FINANCIAL_INSTITUTION", "SUBJECT_FIELD_DERIVED"],
  ["ENTITY_NAME_PUBLIC_OR_RESEARCH", "SUBJECT_FIELD_DERIVED"],
  ["PUBLIC_INSTITUTION_CLUE", "SUBJECT_FIELD_DERIVED_STRICT"],
  ["LEGAL_ENTITY_CLUE:SCHOOL+NAME", "SUBJECT_FIELD_DERIVED"],
  ["ENTITY_NAME_EXPLICIT_GOVERNMENT", "SUBJECT_FIELD_DERIVED_STRICT"],
]);

const EXPECTED_HEADERS = {
  industry: [
    "canonical_employer_id", "company_name", "industry", "decision", "confidence",
    "evidence_type", "evidence_text", "evidence_source_url",
  ],
  enterprise_nature: [
    "canonical_employer_id", "company_name", "enterprise_nature", "decision", "confidence",
    "evidence_type", "evidence_text", "evidence_source_url",
  ],
  job_location: [
    "stable_job_backfill_key", "company_name", "raw_location", "work_province",
    "work_city", "location_type", "decision", "confidence", "evidence_type",
    "evidence_text", "evidence_source_url",
  ],
};
const HANDOFF_HEADERS = {
  industry: [
    "canonical_employer_id", "company_name", "aliases", "recruitment_organizations",
    "current_industry", "industry_status", "company_description", "existing_evidence",
    "source_urls_or_clues", "official_site_clue", "conflict_reason", "requested_decision",
    "allowed_industry_taxonomy",
  ],
  enterprise_nature: [
    "canonical_employer_id", "company_name", "group_entity", "legal_entity_clues",
    "current_enterprise_nature", "enterprise_nature_status", "existing_ownership_evidence",
    "existing_source_evidence", "source_urls_or_clues", "conflict_reason", "requested_decision",
    "allowed_enterprise_nature_values",
  ],
  job_location: [
    "stable_job_backfill_key", "job_title", "company_name", "raw_location",
    "recruitment_page_location", "body_location_clues", "current_province", "current_city",
    "location_status", "company_hq_location_if_known", "company_registered_location_if_known",
    "source_evidence", "source_urls_or_clues", "conflict_reason", "requested_decision",
  ],
};

function clean(value) {
  return String(value ?? "").normalize("NFKC").replace(/\s+/g, " ").trim();
}

function sha256(bytes) {
  return crypto.createHash("sha256").update(bytes).digest("hex");
}

function objectSha(value) {
  return sha256(Buffer.from(JSON.stringify(value, Object.keys(value).sort()), "utf8"));
}

async function fileSha256(file) {
  return sha256(await fs.readFile(file));
}

function equalHeaders(actual, expected) {
  return actual.length === expected.length && actual.every((item, index) => item === expected[index]);
}

function columnName(number) {
  let value = number;
  let result = "";
  while (value > 0) {
    const remainder = (value - 1) % 26;
    result = String.fromCharCode(65 + remainder) + result;
    value = Math.floor((value - 1) / 26);
  }
  return result;
}

async function readWorkbook(file, expectedHeaders) {
  const workbook = await SpreadsheetFile.importXlsx(await FileBlob.load(file));
  const sheets = await workbook.inspect({ kind: "sheet", include: "id,name", maxChars: 4000 });
  const sheetRecords = String(sheets.ndjson || "").split("\n").filter(Boolean);
  if (sheetRecords.length !== 1) throw new Error(`${path.basename(file)}: expected exactly one sheet`);
  const sheet = workbook.worksheets.getItemAt(0);
  const used = sheet.getUsedRange(true);
  const values = used?.values ?? [];
  const populated = values.filter((row) => row.some((value) => clean(value)));
  const headers = (populated[0] ?? []).map(clean);
  if (!equalHeaders(headers, expectedHeaders)) {
    throw new Error(`${path.basename(file)}: schema mismatch: ${JSON.stringify(headers)}`);
  }
  const formulas = used?.formulas ?? [];
  if (formulas.some((row) => row.some((value) => clean(value).startsWith("=")))) {
    throw new Error(`${path.basename(file)}: formulas are not allowed`);
  }
  const rows = populated.slice(1).map((row, offset) => ({
    __row: offset + 2,
    ...Object.fromEntries(headers.map((header, index) => [header, clean(row[index])])),
  }));
  const preview = await workbook.inspect({
    kind: "table",
    sheetId: sheet.name,
    range: `A1:${columnName(headers.length)}${Math.min(rows.length + 1, 6)}`,
    include: "values,formulas",
    tableMaxRows: 6,
    tableMaxCols: headers.length,
    tableMaxCellChars: 180,
    maxChars: 12000,
  });
  if (!preview?.ndjson) throw new Error(`${path.basename(file)}: preview inspect failed`);
  return { file, sheet: sheet.name, headers, rows };
}

function requireUnique(rows, keyField, label) {
  const seen = new Map();
  for (const row of rows) {
    const key = clean(row[keyField]);
    if (!key) throw new Error(`${label}: row ${row.__row} has empty ${keyField}`);
    if (seen.has(key)) {
      throw new Error(`${label}: duplicate ${keyField}=${key} at rows ${seen.get(key)},${row.__row}`);
    }
    seen.set(key, row.__row);
  }
  return seen;
}

function assertSafeUrl(value, label) {
  const text = clean(value);
  if (!text) throw new Error(`${label}: evidence_source_url is required for CONFIRMED rows`);
  try {
    const parsed = new URL(text);
    if (!['http:', 'https:'].includes(parsed.protocol) || !parsed.hostname) {
      throw new Error(`${label}: evidence_source_url must be an http(s) URL`);
    }
    for (const key of parsed.searchParams.keys()) {
      if (SENSITIVE_QUERY_KEY.test(key)) throw new Error(`${label}: sensitive URL query key ${key}`);
    }
  } catch (error) {
    throw new Error(`${label}: evidence_source_url must be an http(s) URL: ${text}`);
  }
}

function canonicalExternalUrl(value) {
  const raw = clean(value);
  if (!raw) return "";
  const candidates = raw.split(/[;\n]+/).map((item) => clean(item)).filter(Boolean);
  for (const candidate of candidates) {
    try {
      const parsed = new URL(candidate);
      if (!['http:', 'https:'].includes(parsed.protocol) || !parsed.hostname) continue;
      if ([...parsed.searchParams.keys()].some((key) => SENSITIVE_QUERY_KEY.test(key))) continue;
      return candidate;
    } catch (_) {
      continue;
    }
  }
  return "";
}

function parseJson(value, label) {
  try {
    const parsed = JSON.parse(value || "{}");
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error("not an object");
    return parsed;
  } catch (error) {
    throw new Error(`${label}: invalid JSON evidence (${error.message})`);
  }
}

function stableJobKey(jobId, openingId = "", parentJobId = "") {
  const raw = [openingId, jobId, parentJobId].map(clean).join("\x1f");
  return `job_${sha256(Buffer.from(raw, "utf8")).slice(0, 24)}`;
}

function jobSubjectFromHandoff(handoff, key, kind = "job_location") {
  const sourceEvidence = parseJson(handoff.source_evidence, `${kind} ${key}`);
  const jobId = clean(sourceEvidence.job_id);
  const openingId = clean(sourceEvidence.opening_id);
  const parentJobId = clean(sourceEvidence.parent_job_id) || (openingId ? jobId : "");
  if (!jobId) throw new Error(`${kind} ${key}: handoff has no job_id`);
  if (stableJobKey(jobId, openingId, parentJobId) !== key) {
    throw new Error(`${kind} ${key}: stable key recomputation failed`);
  }
  return { subjectId: openingId || jobId, jobId, openingId, parentJobId };
}

function splitSemicolon(value, label, { allowEmbeddedComma = false } = {}) {
  const text = clean(value);
  if (!text) return [];
  const invalidSeparator = allowEmbeddedComma ? /[，、；/|｜]/ : /[,，、；/|｜]/;
  if (invalidSeparator.test(text)) throw new Error(`${label}: multi-values must use ASCII semicolons`);
  const values = text.split(";").map(clean).filter(Boolean);
  if (new Set(values).size !== values.length) throw new Error(`${label}: duplicate multi-value`);
  return values;
}

function splitLocationValues(value, label, type) {
  const text = clean(value);
  if (type === "MULTI_INTERNATIONAL" && text) {
    const separator = text.includes(";") ? /[;/]+/ : /[\s/]+/;
    const values = text.split(separator).map(clean).filter(Boolean);
    if (!values.length || new Set(values).size !== values.length) {
      throw new Error(`${label}: invalid multi-international values`);
    }
    return values;
  }
  return splitSemicolon(value, label, { allowEmbeddedComma: type.includes("INTERNATIONAL") });
}

function unique(values) {
  return [...new Set(values.map(clean).filter(Boolean))];
}

function locationProjection(row) {
  const type = clean(row.location_type);
  if (!LOCATION_TYPES.has(type)) throw new Error(`row ${row.__row}: invalid location_type=${type}`);
  const provinces = splitLocationValues(row.work_province, `row ${row.__row} work_province`, type);
  const cities = splitLocationValues(row.work_city, `row ${row.__row} work_city`, type);
  const semantic = [];
  if (type.startsWith("NATIONWIDE")) semantic.push("全国");
  if (type.startsWith("REMOTE")) semantic.push("远程");
  if (type.includes("INTERNATIONAL") || type.includes("OVERSEAS")) semantic.push("海外");
  const normalized = unique([...provinces, ...cities, ...semantic]);
  if (!normalized.length) throw new Error(`row ${row.__row}: empty location projection`);
  let display = unique(cities.length ? cities : provinces);
  if (type === "NATIONWIDE") display = ["全国"];
  else if (type === "REMOTE") display = ["远程"];
  else if (type === "OVERSEAS") display = ["海外"];
  else display = unique([...display, ...semantic]);
  return {
    normalizedValue: normalized.join(";"),
    displayValue: display.join(";"),
    workProvince: provinces.join(";"),
    workCity: cities.join(";"),
    locationType: type,
    formatNormalized: clean(row.work_province) !== provinces.join(";")
      || clean(row.work_city) !== cities.join(";"),
  };
}

function baseEvidence(kind, row, handoff, resultSha, provenancePatch) {
  const key = kind === "job_location" ? row.stable_job_backfill_key : row.canonical_employer_id;
  const patch = provenancePatch?.get(`${kind}:${key}`);
  const evidence = {
    source_type: "GPT_SEMANTIC_GOVERNANCE",
    governance_kind: kind,
    decision: row.decision,
    confidence: row.confidence,
    evidence_type: row.evidence_type,
    evidence_text: row.evidence_text,
    evidence_source_url: canonicalExternalUrl(row.evidence_source_url),
    result_sha256: resultSha,
    handoff_key: kind === "job_location" ? row.stable_job_backfill_key : row.canonical_employer_id,
    handoff_context: handoff,
  };
  if (clean(row.evidence_source_url) && evidence.evidence_source_url !== clean(row.evidence_source_url)) {
    evidence.evidence_source_url_raw = row.evidence_source_url;
  }
  if (!patch) return evidence;
  const mode = clean(patch.recommended_provenance_mode);
  if (!PROVENANCE_MODES.has(mode)) throw new Error(`${kind} ${key}: invalid provenance patch mode`);
  evidence.provenance_mode = mode;
  evidence.provenance_policy_version = "jobradar-provenance-policy-2026-08-22";
  if (patch.inferred_from_policy) evidence.inferred_from_policy = true;
  evidence.patch_row = patch.source_row;
  const sourceEvidence = kind === "job_location" ? parseJson(handoff.source_evidence, `${kind} ${key}`) : null;
  if (mode === "SOURCE_RECORD_DERIVED") {
    evidence.evidence_source_url = "";
    evidence.source_record_ref = `handoff:${resultSha}:${key}`;
    evidence.source_record_hash = sha256(Buffer.from(JSON.stringify(sourceEvidence || handoff), "utf8"));
    evidence.source_field_name = "raw_location";
    evidence.source_field_value = handoff.raw_location;
    evidence.raw_source_excerpt = handoff.raw_location;
    evidence.evidence_input_hash = sha256(Buffer.from(`${key}\x1f${handoff.raw_location}\x1f${evidence.source_record_hash}`, "utf8"));
    evidence.evidence_rule_id = "source-record-raw-location-v1";
    evidence.evidence_rule_version = "1";
  } else if (mode === "SUBJECT_FIELD_DERIVED" || mode === "SUBJECT_FIELD_DERIVED_STRICT") {
    evidence.evidence_source_url = "";
    evidence.source_field_name = "company_name";
    evidence.source_field_value = handoff.company_name;
    evidence.evidence_snapshot_json = JSON.stringify({ company_name: handoff.company_name, canonical_employer_id: key });
    evidence.evidence_rule_id = mode === "SUBJECT_FIELD_DERIVED_STRICT"
      ? "subject-field-explicit-government-token-v1" : "subject-field-explicit-semantic-token-v1";
    evidence.evidence_rule_version = "1";
    if (mode === "SUBJECT_FIELD_DERIVED_STRICT") {
      const tokens = ["海关总署", "国家税务总局", "教育委员会", "国务院国资委", "管理委员会", "事业单位", "水利部", "国家粮食和物资储备局"];
      evidence.matched_token = tokens.find((token) => clean(handoff.company_name).includes(token)) || "事业单位";
    }
    evidence.evidence_input_hash = sha256(Buffer.from(`${key}\x1f${handoff.company_name}\x1f${evidence.evidence_type}`, "utf8"));
  } else if (mode === "DETERMINISTIC_DICTIONARY") {
    evidence.evidence_source_url = "";
    evidence.raw_input = handoff.raw_location;
    evidence.normalized_output = `${row.work_province || ""};${row.work_city || ""}`;
    evidence.dictionary_name = "jobradar-admin-region-dictionary";
    evidence.dictionary_version = "2026-08-22";
    evidence.dictionary_hash = sha256(Buffer.from("jobradar-admin-region-dictionary:2026-08-22", "utf8"));
    evidence.evidence_input_hash = sha256(Buffer.from(`${key}\x1f${handoff.raw_location}`, "utf8"));
  }
  const hashInput = { mode, key, evidence_type: evidence.evidence_type,
    source_field_name: evidence.source_field_name || "", source_field_value: evidence.source_field_value || "",
    raw_input: evidence.raw_input || "", normalized_output: evidence.normalized_output || "",
    evidence_input_hash: evidence.evidence_input_hash || "" };
  evidence.provenance_hash = sha256(Buffer.from(JSON.stringify(hashInput), "utf8"));
  return evidence;
}

function validateDecision(row, label, provenancePatch) {
  if (row.decision !== "CONFIRMED") throw new Error(`${label}: only decision=CONFIRMED is accepted`);
  if (!row.evidence_type || !row.evidence_text) throw new Error(`${label}: provenance is incomplete`);
  if (!provenancePatch) assertSafeUrl(canonicalExternalUrl(row.evidence_source_url), label);
}

function effectiveProvenancePatch(kind, row, patch) {
  if (patch) return patch;
  const url = clean(row.evidence_source_url);
  const inferred = INTERNAL_MODE_BY_EVIDENCE.get(clean(row.evidence_type));
  if (inferred && !canonicalExternalUrl(url)) {
    return { recommended_provenance_mode: inferred, inferred_from_policy: true };
  }
  return null;
}

function resultRow(kind, row, handoff, resultSha, provenancePatch) {
  const key = kind === "job_location" ? row.stable_job_backfill_key : row.canonical_employer_id;
  const patch = effectiveProvenancePatch(kind, row, provenancePatch?.get(`${kind}:${key}`));
  validateDecision(row, `${kind} ${key}`, patch);
  if (clean(row.company_name) !== clean(handoff.company_name)) {
    throw new Error(`${kind} ${key}: company_name differs from handoff`);
  }
  let subjectType = "company";
  let subjectId = row.canonical_employer_id;
  let fieldName = kind;
  let normalizedValue = "";
  let displayValue = "";
  let projection = null;
  if (kind === "industry") {
    if (!INDUSTRY_TAXONOMY.has(row.industry)) throw new Error(`${kind} ${key}: invalid industry=${row.industry}`);
    normalizedValue = row.industry;
    displayValue = row.industry;
  } else if (kind === "enterprise_nature") {
    if (!ENTERPRISE_NATURE_TAXONOMY.has(row.enterprise_nature)) {
      throw new Error(`${kind} ${key}: invalid enterprise_nature=${row.enterprise_nature}`);
    }
    normalizedValue = row.enterprise_nature;
    displayValue = row.enterprise_nature;
  } else {
    if (clean(row.raw_location) !== clean(handoff.raw_location)) {
      throw new Error(`${kind} ${key}: raw_location differs from handoff`);
    }
    const { subjectId: resolvedSubjectId } = jobSubjectFromHandoff(handoff, key, kind);
    subjectType = "job";
    subjectId = resolvedSubjectId;
    fieldName = "job_work_location";
    projection = locationProjection(row);
    normalizedValue = projection.normalizedValue;
    displayValue = projection.displayValue;
  }
  const evidence = baseEvidence(kind, row, handoff, resultSha, new Map([[`${kind}:${key}`, patch]]));
  if (projection) {
    evidence.work_province = projection.workProvince;
    evidence.work_city = projection.workCity;
    evidence.returned_work_province = row.work_province;
    evidence.returned_work_city = row.work_city;
    evidence.location_type = projection.locationType;
    evidence.format_normalized = projection.formatNormalized;
    evidence.raw_location = row.raw_location;
  }
  return {
    kind,
    key,
    subject_type: subjectType,
    subject_id: subjectId,
    field_name: fieldName,
    normalized_value: normalizedValue,
    display_value: displayValue,
    status: "CONFIRMED",
    decision: "CONFIRMED",
    source_type: "GPT_SEMANTIC_GOVERNANCE",
    source_ref: `gpt-governance-20260822:${resultSha}:${key}`,
    evidence,
  };
}

function pendingRow(kind, handoff, handoffSha) {
  const key = kind === "job_location"
    ? handoff.stable_job_backfill_key
    : handoff.canonical_employer_id;
  let subjectType = "company";
  let subjectId = key;
  let fieldName = kind;
  let displayValue = kind === "industry" ? "所属行业待确认" : "企业性质待确认";
  if (kind === "job_location") {
    subjectType = "job";
    subjectId = jobSubjectFromHandoff(handoff, key, kind).subjectId;
    fieldName = "job_work_location";
    displayValue = "工作地点待确认";
  }
  return {
    kind,
    key,
    subject_type: subjectType,
    subject_id: subjectId,
    field_name: fieldName,
    normalized_value: "",
    display_value: displayValue,
    status: "PENDING_REVIEW",
    decision: "NEW_UNRESOLVED_FIELD",
    source_type: PENDING_SOURCE_TYPE,
    source_ref: `governance-handoff-pending:${handoffSha}:${key}`,
    evidence: {
      source_type: PENDING_SOURCE_TYPE,
      governance_kind: kind,
      handoff_key: key,
      candidate_imported: false,
      original_status: kind === "industry" ? handoff.industry_status
        : kind === "enterprise_nature" ? handoff.enterprise_nature_status
          : handoff.location_status,
      handoff_context: handoff,
    },
  };
}

async function loadResultSet(kind, specs, handoffSpec, expectedCount, provenancePatch) {
  const handoffBook = await readWorkbook(handoffSpec.path, HANDOFF_HEADERS[kind]);
  const keyField = kind === "job_location" ? "stable_job_backfill_key" : "canonical_employer_id";
  requireUnique(handoffBook.rows, keyField, `${kind} handoff`);
  const handoff = new Map(handoffBook.rows.map((row) => [row[keyField], row]));
  const combined = [];
  const files = [];
  for (const spec of specs) {
    const actualSha = await fileSha256(spec.path);
    if (actualSha !== spec.sha256) throw new Error(`${path.basename(spec.path)}: SHA256 mismatch`);
    const book = await readWorkbook(spec.path, EXPECTED_HEADERS[kind]);
    files.push({ path: spec.path, sha256: actualSha, rows: book.rows.length, sheet: book.sheet });
    combined.push(...book.rows.map((row) => ({ ...row, __resultSha: actualSha })));
  }
  requireUnique(combined, keyField, `${kind} results`);
  if (combined.length !== expectedCount) {
    throw new Error(`${kind}: expected ${expectedCount} rows, got ${combined.length}`);
  }
  const resultKeys = new Set(combined.map((row) => row[keyField]));
  const rows = combined.map((row) => {
    const source = handoff.get(row[keyField]);
    if (!source) throw new Error(`${kind} ${row[keyField]}: key is absent from original handoff`);
    return resultRow(kind, row, source, row.__resultSha, provenancePatch);
  }).sort((a, b) => a.key.localeCompare(b.key));
  const handoffSha = await fileSha256(handoffSpec.path);
  const pendingRows = handoffBook.rows
    .filter((row) => !resultKeys.has(row[keyField]))
    .map((row) => pendingRow(kind, row, handoffSha))
    .sort((a, b) => a.key.localeCompare(b.key));
  return {
    rows,
    pendingRows,
    files,
    handoff: { path: handoffSpec.path, sha256: handoffSha, rows: handoffBook.rows.length },
  };
}

const configPath = process.argv[2];
if (!configPath) throw new Error("usage: extract_gpt_governance_results.mjs CONFIG.json");
const config = JSON.parse(await fs.readFile(configPath, "utf8"));
let provenancePatch = new Map();
if (config.provenancePatch) {
  const patchRows = JSON.parse(await fs.readFile(config.provenancePatch, "utf8"));
  if (!Array.isArray(patchRows) || patchRows.length !== 547) throw new Error("provenance patch must contain exactly 547 rows");
  for (const row of patchRows) {
    const key = clean(row.key);
    const kind = clean(row.kind);
    if (!key || !kind || provenancePatch.has(`${kind}:${key}`)) throw new Error(`duplicate/empty provenance patch key: ${kind}:${key}`);
    provenancePatch.set(`${kind}:${key}`, row);
  }
}
const industry = await loadResultSet(
  "industry", [config.industry.result], config.industry.handoff, config.industry.expectedRows, provenancePatch,
);
const enterprise = await loadResultSet(
  "enterprise_nature", [config.enterpriseNature.result], config.enterpriseNature.handoff,
  config.enterpriseNature.expectedRows, provenancePatch,
);
const locations = await loadResultSet(
  "job_location", config.jobLocation.results, config.jobLocation.handoff,
  config.jobLocation.expectedRows, provenancePatch,
);
if (provenancePatch.size !== 547) throw new Error(`provenance patch join count mismatch: ${provenancePatch.size}`);
const rows = [...industry.rows, ...enterprise.rows, ...locations.rows];
const pendingRows = [
  ...industry.pendingRows, ...enterprise.pendingRows, ...locations.pendingRows,
];
const locationTypeCounts = {};
let locationFormatNormalized = 0;
for (const row of locations.rows) {
  const type = row.evidence.location_type;
  locationTypeCounts[type] = (locationTypeCounts[type] ?? 0) + 1;
  if (row.evidence.format_normalized) locationFormatNormalized += 1;
}
const payload = {
  metadata: {
    schema_version: "gpt-governance-import-v1",
    generated_at: config.generatedAt || new Date().toISOString(),
    source_type: "GPT_SEMANTIC_GOVERNANCE",
    counts: {
      industry: industry.rows.length,
      enterprise_nature: enterprise.rows.length,
      job_location: locations.rows.length,
      total: rows.length,
    },
    pending_counts: {
      industry: industry.pendingRows.length,
      enterprise_nature: enterprise.pendingRows.length,
      job_location: locations.pendingRows.length,
      total: pendingRows.length,
    },
    input_files: [...industry.files, ...enterprise.files, ...locations.files],
    handoff_files: [industry.handoff, enterprise.handoff, locations.handoff],
    location_type_counts: Object.fromEntries(Object.entries(locationTypeCounts).sort()),
    location_type_storage: "identity in evidence.location_type; no semantic compression",
    location_format_normalized_count: locationFormatNormalized,
  },
  rows,
  pending_rows: pendingRows,
};
const canonical = JSON.stringify(payload, null, 2) + "\n";
await fs.mkdir(path.dirname(config.output), { recursive: true });
await fs.writeFile(config.output, canonical, "utf8");
console.log(JSON.stringify({
  ok: true,
  output: config.output,
  outputSha256: sha256(Buffer.from(canonical, "utf8")),
  counts: payload.metadata.counts,
  pendingCounts: payload.metadata.pending_counts,
  locationTypeCounts: payload.metadata.location_type_counts,
}, null, 2));
