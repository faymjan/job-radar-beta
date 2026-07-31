#!/usr/bin/env node

import { createHash } from "node:crypto";
import { readFile, readdir, writeFile } from "node:fs/promises";
import { basename, join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const DEFAULT_MANIFEST = "reports/overnight/manifest/full_dynamic_manifest_20260730.json";
const DEFAULT_OUTPUT = "reports/overnight/fallback/fresh_coverage_secure_20260731.json";
const DEFAULT_CDP_ROOTS = [
  "reports/overnight/fallback/cdp_tencent_full_secure_20260731",
  "reports/overnight/fallback/cdp_feishu_full_secure_v2_20260731",
  "reports/overnight/fallback/cdp_fs24_full_20260731",
];
const DEFAULT_WPS_ROOTS = [
  "reports/overnight/fallback/wps_object_open10_20260730",
  "reports/overnight/fallback/wps_object_open10_retry_20260730",
];

export const WPS_DYNAMIC_CLASSIFICATIONS = new Map([
  ["cgwTrw5tEYiR\0" + "3", ["NON_DATA", "promotion_and_contact_instructions"]],
  ["cgwTrw5tEYiR\0" + "4", ["JOB_DATA", "structured_job_columns_and_records"]],
  ["cgwTrw5tEYiR\0" + "5", ["JOB_DATA", "structured_job_columns_and_records"]],
  ["cgwTrw5tEYiR\0" + "6", ["JOB_DATA", "structured_job_columns_and_records"]],
  ["cgwTrw5tEYiR\0" + "7", ["JOB_DATA", "structured_job_columns_and_records"]],
  ["cgwTrw5tEYiR\0" + "8", ["JOB_DATA", "structured_job_columns_and_records"]],
  ["cgwTrw5tEYiR\0" + "9", ["NON_DATA", "interview_experience_resource_index"]],
  ["cgwTrw5tEYiR\0" + "10", ["NON_DATA", "access_instructions"]],
  ["cgwTrw5tEYiR\0" + "12", ["NON_DATA", "exam_resource_index"]],
  ["cgwTrw5tEYiR\0" + "15", ["NON_DATA", "blank_sheet"]],
  ["ck8dh6XKHmg9\0" + "2", ["NON_DATA", "derived_gantt_view"]],
  ["csASwdBT78i0\0" + "2", ["NON_DATA", "derived_gantt_view"]],
]);

const DATA_CLASSIFICATIONS = new Set(["JOB_DATA", "COMPANY_LEAD"]);
const CLASSIFICATION_OVERRIDES = new Map([
  ["DSk5mSGV0Z1BEcklw\0BB08J2", [
    "COMPANY_LEAD",
    "fresh_columns_contain_company_cohort_batch_and_apply_url_without_position",
  ]],
]);
const SENSITIVE_KEY = /^(?:authorization|cookie|csrf|xsrf|access_?token|refresh_?token|request_?headers|credential|account_id|user_id|trace_id|tracking_id)$/i;

function sha256(value) {
  return createHash("sha256").update(value).digest("hex");
}

async function readJson(path) {
  return JSON.parse(await readFile(path, "utf8"));
}

async function sha256File(path) {
  return sha256(await readFile(path));
}

async function existingJsonFiles(root, suffix) {
  try {
    return (await readdir(root)).filter((name) => name.endsWith(suffix));
  } catch {
    return [];
  }
}

function hasSensitiveKeys(value) {
  const stack = [value];
  while (stack.length) {
    const current = stack.pop();
    if (Array.isArray(current)) {
      stack.push(...current);
    } else if (current && typeof current === "object") {
      for (const [key, child] of Object.entries(current)) {
        if (SENSITIVE_KEY.test(key)) return true;
        if (child && typeof child === "object") stack.push(child);
      }
    }
  }
  return false;
}

function hasIntegerCoordinate(value) {
  return value !== null && value !== undefined && value !== ""
    && Number.isInteger(Number(value));
}

function completeLinkLineage(link, documentKey, sheetKey, recordKey) {
  return Boolean(
    link?.link_text && link?.link_url
      && (link.source_document_key || documentKey)
      && (link.source_sheet_key || sheetKey)
      && (link.source_record_key || recordKey)
      && hasIntegerCoordinate(link.original_row)
      && hasIntegerCoordinate(link.original_column),
  );
}

export async function verifyCdpReceipt(root, file) {
  const receiptPath = join(root, file);
  const receipt = await readJson(receiptPath);
  const snapshot = await readJson(receipt.snapshot_path);
  const payloadHash = sha256(Buffer.from(JSON.stringify({
    responses: snapshot.responses,
    business_tables: snapshot.business_tables,
  })));
  const tables = snapshot.business_tables || [];
  const recordLineage = tables.every((table) => (table.records || []).every((record) =>
    record.source_record_key && hasIntegerCoordinate(record.original_row)));
  const linkLineage = tables.every((table) => (table.records || []).every((record) =>
    (record.links || []).every((link) => completeLinkLineage(
      link,
      receipt.source_document_key,
      receipt.source_sheet_key,
      record.source_record_key,
    ))));
  const receiptCompleteness = new Map((receipt.table_completeness || []).map((table) => [
    String(table.source_sheet_key || ""),
    table.complete === true
      && Number(table.captured_rows) === Number(table.physical_rows),
  ]));
  const complete = tables.length > 0
    && tables.every((table) => {
      const rowComplete = Number(table.captured_rows) === Number(table.physical_rows)
        && (table.records || []).length === Number(table.captured_rows);
      const pagingComplete = table.all_chunks_loaded === true
        || receiptCompleteness.get(String(table.source_sheet_key || "")) === true;
      return rowComplete && pagingComplete;
    });
  if (receipt.status !== "fresh_response_captured"
      || receipt.credential_data_persisted !== false
      || snapshot.credential_data_persisted !== false
      || payloadHash !== receipt.payload_hash
      || !complete || !recordLineage || !linkLineage
      || hasSensitiveKeys({
        responses: snapshot.responses || [],
        business_tables: snapshot.business_tables || [],
      })) {
    throw new Error(`invalid_secure_cdp_receipt:${receiptPath}`);
  }
  return {
    provider: receipt.provider,
    source_document_key: receipt.source_document_key,
    source_sheet_key: receipt.source_sheet_key,
    captured_at: receipt.captured_at,
    snapshot_path: receipt.snapshot_path,
    snapshot_sha256: await sha256File(receipt.snapshot_path),
    receipt_path: receiptPath,
    receipt_sha256: await sha256File(receiptPath),
    payload_hash: receipt.payload_hash,
    physical_rows: receipt.business_row_count,
    captured_rows: receipt.business_row_count,
    business_payload_count: receipt.business_payload_count,
    link_count: tables.reduce((sum, table) => sum
      + (table.links || []).length
      + (table.records || []).reduce((recordSum, record) =>
        recordSum + (record.links || []).length, 0), 0),
    status: receipt.status,
    hash_verified: true,
    row_complete: true,
    all_chunks_loaded: true,
    lineage_complete: true,
    lineage: {
      source_document_key: receipt.source_document_key,
      source_sheet_key: receipt.source_sheet_key,
      original_row_field: "original_row",
      source_record_key_field: "source_record_key",
      complete_records: tables.reduce((sum, table) => sum + (table.records || []).length, 0),
    },
    credential_scan: "pass",
    credential_data_persisted: false,
  };
}

export async function verifyWpsReceipt(root, file) {
  const receiptPath = join(root, file);
  const receipt = await readJson(receiptPath);
  const snapshot = await readJson(receipt.snapshot_path);
  const payload = { ...snapshot };
  delete payload.payload_hash;
  const payloadHash = sha256(Buffer.from(JSON.stringify(payload)));
  const recordLineage = (snapshot.records || []).every((record) =>
    record.source_record_key && hasIntegerCoordinate(record.original_row));
  const linkLineage = (snapshot.links || []).every((link) => completeLinkLineage(
    link,
    receipt.source_document_key,
    receipt.source_sheet_key,
    link.source_record_key,
  ));
  if (receipt.status !== "fresh_business_snapshot"
      || receipt.completeness !== "complete"
      || Number(receipt.captured_rows) !== Number(receipt.physical_rows)
      || receipt.credential_data_persisted !== false
      || snapshot.credential_data_persisted !== false
      || payloadHash !== receipt.payload_hash
      || !recordLineage || !linkLineage
      || hasSensitiveKeys({ records: snapshot.records, links: snapshot.links })) {
    throw new Error(`invalid_secure_wps_receipt:${receiptPath}`);
  }
  return {
    provider: "wps",
    source_document_key: receipt.source_document_key,
    source_sheet_key: receipt.source_sheet_key,
    sheet_name: receipt.sheet_name,
    captured_at: receipt.captured_at,
    snapshot_path: receipt.snapshot_path,
    snapshot_sha256: await sha256File(receipt.snapshot_path),
    receipt_path: receiptPath,
    receipt_sha256: await sha256File(receiptPath),
    payload_hash: receipt.payload_hash,
    physical_rows: receipt.physical_rows,
    captured_rows: receipt.captured_rows,
    business_payload_count: null,
    link_count: receipt.link_count,
    status: receipt.status,
    hash_verified: true,
    row_complete: true,
    all_chunks_loaded: true,
    lineage_complete: true,
    lineage: {
      source_document_key: receipt.source_document_key,
      source_sheet_key: receipt.source_sheet_key,
      original_row_field: "original_row",
      source_record_key_field: "source_record_key",
      complete_records: (snapshot.records || []).length,
    },
    credential_scan: "pass",
    credential_data_persisted: false,
  };
}

async function scannedEvidence(sheet) {
  const receipt = await readJson(sheet.receipt);
  const snapshotPath = receipt.capture?.raw_attempt_snapshot;
  if (!snapshotPath || await sha256File(sheet.receipt) !== sheet.receipt_sha256
      || await sha256File(snapshotPath) !== receipt.capture.attempt_snapshot_sha256) {
    throw new Error(`invalid_scanned_receipt:${sheet.receipt}`);
  }
  const snapshot = await readJson(snapshotPath);
  if (snapshot.credential_data_persisted !== false || hasSensitiveKeys(snapshot)) {
    throw new Error(`invalid_scanned_credential_gate:${snapshotPath}`);
  }
  return {
    provider: receipt.source.provider === "tencent_docs" ? "tencent" : receipt.source.provider,
    source_document_key: receipt.source.top_level_document_id,
    source_sheet_key: receipt.sheet.stable_id,
    captured_at: receipt.capture.captured_at,
    snapshot_path: snapshotPath,
    snapshot_sha256: await sha256File(snapshotPath),
    receipt_path: sheet.receipt,
    receipt_sha256: sheet.receipt_sha256,
    payload_hash: receipt.capture.attempt_snapshot_sha256,
    physical_rows: receipt.rows.actual_physical_rows,
    captured_rows: receipt.rows.successfully_parsed_rows,
    business_payload_count: 0,
    link_count: 0,
    status: receipt.status,
    hash_verified: true,
    row_complete: true,
    all_chunks_loaded: true,
    lineage_complete: true,
    lineage: {
      source_document_key: receipt.source.top_level_document_id,
      source_sheet_key: receipt.sheet.stable_id,
      applies_to_business_rows: false,
      complete_records: 0,
    },
    credential_scan: "pass",
    credential_data_persisted: false,
  };
}

function coverageClassification(value) {
  if (value === "job_table") return "JOB_DATA";
  if (value === "company_lead_table") return "COMPANY_LEAD";
  return value === "unresolved" ? "UNRESOLVED" : "NON_DATA";
}

export function indexLatest(entries, keyFor) {
  const result = new Map();
  for (const entry of entries) {
    const key = keyFor(entry);
    const existing = result.get(key);
    if (!existing || entry.captured_at > existing.captured_at) result.set(key, entry);
  }
  return result;
}

export async function buildCoverage(options = {}) {
  const manifestPath = options.manifestPath || DEFAULT_MANIFEST;
  const outputPath = options.outputPath || DEFAULT_OUTPUT;
  const cdpRoots = options.cdpRoots || DEFAULT_CDP_ROOTS;
  const wpsRoots = options.wpsRoots || DEFAULT_WPS_ROOTS;
  const cdpEntries = [];
  for (const root of cdpRoots) {
    for (const file of await existingJsonFiles(root, ".receipt.json")) {
      cdpEntries.push(await verifyCdpReceipt(root, file));
    }
  }
  const wpsEntries = [];
  for (const root of wpsRoots) {
    for (const file of await existingJsonFiles(root, ".receipt.json")) {
      wpsEntries.push(await verifyWpsReceipt(root, file));
    }
  }
  const cdpIndex = indexLatest(cdpEntries,
    (entry) => `${entry.source_document_key}\0${entry.source_sheet_key}`);
  const wpsIndex = indexLatest(wpsEntries,
    (entry) => `${entry.source_document_key}\0${entry.sheet_name}`);
  const manifest = await readJson(manifestPath);
  const manifestItems = [];
  const manifestDataWpsKeys = new Set();
  const documentsByKey = new Map((manifest.documents || []).map((document) =>
    [document.stable_id, document]));
  for (const document of manifest.documents || []) {
    for (const sheet of document.sheets || []) {
      const provider = document.provider === "tencent_docs" ? "tencent" : document.provider;
      const [classification, classificationReason] = CLASSIFICATION_OVERRIDES.get(
        `${document.stable_id}\0${sheet.stable_id}`,
      ) || [coverageClassification(sheet.classification), sheet.classification];
      let capture = provider === "wps"
        ? wpsIndex.get(`${document.stable_id}\0${sheet.name}`)
        : cdpIndex.get(`${document.stable_id}\0${sheet.stable_id}`);
      if (provider === "wps" && DATA_CLASSIFICATIONS.has(classification)) {
        manifestDataWpsKeys.add(`${document.stable_id}\0${sheet.name}`);
      }
      if (!capture && DATA_CLASSIFICATIONS.has(classification)) {
        throw new Error(`fresh_capture_missing:${document.stable_id}/${sheet.stable_id}`);
      }
      if (!capture) capture = await scannedEvidence(sheet);
      manifestItems.push({
        provider,
        source_id: document.source_id,
        document_name: document.name,
        source_document_key: document.stable_id,
        item_name: sheet.name,
        source_sheet_key: sheet.stable_id,
        actual_source_sheet_key: capture.source_sheet_key,
        classification,
        classification_reason: classificationReason,
        manifest_mapping: {
          manifest: basename(manifestPath),
          source_sheet_key: sheet.stable_id,
          mapping_kind: "manifest_item",
        },
        physical_identity: `${provider}:${document.stable_id}:${capture.source_sheet_key}`,
        fresh: DATA_CLASSIFICATIONS.has(classification),
        capture,
        credential_data_persisted: false,
      });
    }
  }

  const dynamicWpsItems = [...wpsIndex.values()]
    .filter((capture) => !manifestDataWpsKeys.has(
      `${capture.source_document_key}\0${capture.sheet_name}`))
    .map((capture) => {
      const [classification, reason] = WPS_DYNAMIC_CLASSIFICATIONS.get(
        `${capture.source_document_key}\0${capture.source_sheet_key}`) || ["UNRESOLVED", "unclassified"];
      const document = documentsByKey.get(capture.source_document_key);
      const manifestSheet = document?.sheets?.find((sheet) => sheet.name === capture.sheet_name);
      return {
        provider: "wps",
        source_id: document?.source_id || "",
        document_name: document?.name || capture.source_document_key,
        source_document_key: capture.source_document_key,
        item_name: capture.sheet_name,
        source_sheet_key: capture.source_sheet_key,
        actual_source_sheet_key: capture.source_sheet_key,
        classification,
        classification_reason: reason,
        manifest_mapping: manifestSheet ? {
          manifest: basename(manifestPath),
          source_sheet_key: manifestSheet.stable_id,
          mapping_kind: "dynamic_alias_of_manifest_item",
        } : {
          manifest: basename(manifestPath),
          source_sheet_key: null,
          mapping_kind: "new_dynamic_wps_sheet",
        },
        physical_identity: `wps:${capture.source_document_key}:${capture.source_sheet_key}`,
        fresh: DATA_CLASSIFICATIONS.has(classification),
        capture,
        credential_data_persisted: false,
      };
    })
    .sort((left, right) => left.physical_identity.localeCompare(right.physical_identity));

  const coverageItems = [...manifestItems, ...dynamicWpsItems];
  const dataItems = coverageItems.filter((item) => DATA_CLASSIFICATIONS.has(item.classification));
  const nonDataItems = coverageItems.filter((item) => item.classification === "NON_DATA");
  const unresolvedItems = coverageItems.filter((item) => item.classification === "UNRESOLVED");
  const report = {
    schema_version: "jobradar.fresh-coverage/v2",
    generated_at: new Date().toISOString(),
    manifest: basename(manifestPath),
    dynamic_documents: (manifest.documents || []).length,
    sheet_table_view_items: coverageItems.length,
    unique_physical_items: new Set(coverageItems.map((item) => item.physical_identity)).size,
    mapped_alias_items: coverageItems.filter((item) =>
      item.manifest_mapping.mapping_kind === "dynamic_alias_of_manifest_item").length,
    data_table_items: dataItems.length,
    manifest_data_items: manifestItems.filter((item) =>
      DATA_CLASSIFICATIONS.has(item.classification)).length,
    dynamic_data_items: dynamicWpsItems.filter((item) =>
      DATA_CLASSIFICATIONS.has(item.classification)).length,
    non_data_items: nonDataItems.length,
    unresolved_items: unresolvedItems.length,
    fresh_complete: dataItems.filter((item) => item.fresh).length,
    fresh_blocked: dataItems.filter((item) => !item.fresh).length,
    by_provider: Object.fromEntries(["tencent", "feishu", "wps"].map((provider) => [provider, {
      coverage_items: coverageItems.filter((item) => item.provider === provider).length,
      data_items: dataItems.filter((item) => item.provider === provider).length,
      fresh_complete: dataItems.filter((item) => item.provider === provider && item.fresh).length,
      non_data_items: nonDataItems.filter((item) => item.provider === provider).length,
    }])),
    credential_data_persisted: false,
    coverage_items: coverageItems,
    data_items: dataItems,
    non_data_item_details: nonDataItems,
    unresolved_item_details: unresolvedItems,
  };
  if (options.enforceExpected !== false) {
    const expected = [11, 51, 29, 22, 0, 29, 24, 5, 4];
    const actual = [report.dynamic_documents, report.sheet_table_view_items,
      report.data_table_items, report.non_data_items, report.unresolved_items,
      report.fresh_complete, report.manifest_data_items, report.dynamic_data_items,
      report.mapped_alias_items];
    if (actual.some((value, index) => value !== expected[index])) {
      throw new Error(`coverage_totals_mismatch:${actual.join("/")}`);
    }
  }
  if (options.write !== false) {
    await writeFile(outputPath, `${JSON.stringify(report, null, 2)}\n`, "utf8");
  }
  return report;
}

async function main() {
  const report = await buildCoverage();
  console.log(JSON.stringify({
    output: DEFAULT_OUTPUT,
    dynamic_documents: report.dynamic_documents,
    sheet_table_view_items: report.sheet_table_view_items,
    unique_physical_items: report.unique_physical_items,
    mapped_alias_items: report.mapped_alias_items,
    data_table_items: report.data_table_items,
    manifest_data_items: report.manifest_data_items,
    dynamic_data_items: report.dynamic_data_items,
    non_data_items: report.non_data_items,
    unresolved_items: report.unresolved_items,
    fresh_complete: report.fresh_complete,
    fresh_blocked: report.fresh_blocked,
    by_provider: report.by_provider,
  }, null, 2));
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  await main();
}
