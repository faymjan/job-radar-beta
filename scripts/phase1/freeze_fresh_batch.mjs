#!/usr/bin/env node

import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { basename, dirname, isAbsolute, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";


const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const DEFAULT_COVERAGE = "reports/overnight/fallback/fresh_coverage_secure_20260731.json";
const DEFAULT_NORMALIZATION = "reports/overnight/normalized/fresh_secure_20260731/normalization-report.json";
const DEFAULT_OUTPUT_DIR = "reports/overnight/frozen";
const EXPECTED_HEAD = "e3f2b74c5ebf5dcc3a08621f64c63471d4db7af2";


function sha256(value) {
  return createHash("sha256").update(value).digest("hex");
}


function canonicalJson(value) {
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(",")}]`;
  if (value && typeof value === "object") {
    return `{${Object.keys(value).sort().map((key) =>
      `${JSON.stringify(key)}:${canonicalJson(value[key])}`).join(",")}}`;
  }
  return JSON.stringify(value);
}


function workspacePath(path) {
  const absolute = isAbsolute(path) ? resolve(path) : resolve(ROOT, path);
  const local = relative(ROOT, absolute);
  if (local.startsWith("..") || isAbsolute(local)) {
    throw new Error(`path_outside_workspace:${path}`);
  }
  return { absolute, local };
}


async function loadJson(path) {
  return JSON.parse(await readFile(path, "utf8"));
}


async function fileSha256(path) {
  return sha256(await readFile(path));
}


async function verifiedCoverageItem(item) {
  const capture = item.capture || {};
  const snapshotPath = workspacePath(capture.snapshot_path);
  const receiptPath = workspacePath(capture.receipt_path);
  const [snapshotBytes, receiptBytes] = await Promise.all([
    readFile(snapshotPath.absolute),
    readFile(receiptPath.absolute),
  ]);
  const snapshotSha256 = sha256(snapshotBytes);
  const receiptSha256 = sha256(receiptBytes);
  if (snapshotSha256 !== capture.snapshot_sha256
      || receiptSha256 !== capture.receipt_sha256) {
    throw new Error(`frozen_file_hash_mismatch:${item.physical_identity}`);
  }
  const snapshot = JSON.parse(snapshotBytes.toString("utf8"));
  let payloadSha256;
  if (capture.status === "fresh_response_captured") {
    payloadSha256 = sha256(Buffer.from(JSON.stringify({
      responses: snapshot.responses,
      business_tables: snapshot.business_tables,
    })));
  } else if (item.provider === "wps" && capture.status === "fresh_business_snapshot") {
    const payload = { ...snapshot };
    delete payload.payload_hash;
    payloadSha256 = sha256(Buffer.from(JSON.stringify(payload)));
  } else {
    payloadSha256 = snapshotSha256;
  }
  if (payloadSha256 !== capture.payload_hash
      || capture.credential_data_persisted !== false
      || item.credential_data_persisted !== false
      || capture.all_chunks_loaded !== true
      || capture.lineage_complete !== true) {
    throw new Error(`frozen_capture_gate_failed:${item.physical_identity}`);
  }
  return {
    provider: item.provider,
    source_id: item.source_id,
    document_name: item.document_name,
    source_document_key: item.source_document_key,
    item_name: item.item_name,
    source_sheet_key: item.source_sheet_key,
    actual_source_sheet_key: item.actual_source_sheet_key,
    classification: item.classification,
    classification_reason: item.classification_reason,
    physical_identity: item.physical_identity,
    manifest_mapping: item.manifest_mapping,
    snapshot_path: snapshotPath.local,
    receipt_path: receiptPath.local,
    snapshot_sha256: snapshotSha256,
    receipt_sha256: receiptSha256,
    payload_sha256: payloadSha256,
    physical_rows: Number(capture.physical_rows || 0),
    captured_rows: Number(capture.captured_rows || 0),
    all_chunks_loaded: true,
    lineage_complete: true,
    lineage_count: Number(capture.lineage?.complete_records || 0),
    credential_data_persisted: false,
  };
}


async function normalizationEvidence(reportPath, report) {
  const outputs = [];
  for (const item of report.items || []) {
    const artifactPath = workspacePath(item.artifact);
    const artifactSha256 = await fileSha256(artifactPath.absolute);
    if (artifactSha256 !== item.artifact_sha256) {
      throw new Error(`normalization_artifact_hash_mismatch:${item.artifact}`);
    }
    outputs.push({
      artifact: artifactPath.local,
      artifact_sha256: artifactSha256,
      source_document_key: item.source_document_key,
      source_sheet_key: item.source_sheet_key,
      classification: item.classification,
      physical_rows: item.physical_rows,
      source_records: item.source_records,
      structured_jobs: item.structured_jobs,
      opening_candidates: item.opening_candidates,
      company_leads: item.company_leads,
      lineage_count: Number(item.source_records_with_complete_lineage || 0)
        + Number(item.company_leads_with_complete_lineage || 0),
    });
  }
  outputs.sort((left, right) => left.artifact.localeCompare(right.artifact));
  const reportSha256 = await fileSha256(reportPath.absolute);
  const aggregateMaterial = {
    report_sha256: reportSha256,
    outputs: outputs.map((item) => ({
      artifact: item.artifact,
      artifact_sha256: item.artifact_sha256,
    })),
  };
  return {
    report_path: reportPath.local,
    report_sha256: reportSha256,
    output_count: outputs.length,
    output_aggregate_algorithm: "sha256(canonical-json({report_sha256,outputs[path,sha256]}))",
    output_aggregate_sha256: sha256(Buffer.from(canonicalJson(aggregateMaterial))),
    outputs,
  };
}


function assertTotals(coverage, normalization) {
  const expectedCoverage = {
    dynamic_documents: 11,
    sheet_table_view_items: 51,
    unique_physical_items: 47,
    mapped_alias_items: 4,
    data_table_items: 29,
    non_data_items: 22,
    unresolved_items: 0,
    fresh_complete: 29,
    fresh_blocked: 0,
  };
  for (const [key, expected] of Object.entries(expectedCoverage)) {
    if (coverage[key] !== expected) {
      throw new Error(`coverage_total_mismatch:${key}:${coverage[key]}:${expected}`);
    }
  }
  if (normalization.items_expected !== 29 || normalization.items_normalized !== 29
      || normalization.items_failed !== 0
      || normalization.counts?.source_records !== 67135
      || normalization.counts?.structured_jobs !== 67135
      || normalization.counts?.opening_candidates !== 68232
      || normalization.counts?.company_leads !== 3823
      || normalization.counts?.source_records_with_complete_lineage !== 67135
      || normalization.counts?.company_leads_with_complete_lineage !== 3823
      || normalization.credential_data_persisted !== false
      || normalization.database_touched !== false) {
    throw new Error("normalization_total_mismatch");
  }
}


async function buildFrozenManifest({
  coveragePath,
  normalizationPath,
  generatedAt,
  frozenGitHead,
}) {
  const currentGitHead = execFileSync("git", ["rev-parse", "HEAD"], {
    cwd: ROOT,
    encoding: "utf8",
  }).trim();
  const gitHead = frozenGitHead || currentGitHead;
  if (!/^[0-9a-f]{40}$/.test(gitHead)) throw new Error(`invalid_git_head:${gitHead}`);
  if (!frozenGitHead && gitHead !== EXPECTED_HEAD) {
    throw new Error(`unexpected_git_head:${gitHead}`);
  }
  const coverageFile = workspacePath(coveragePath);
  const normalizationFile = workspacePath(normalizationPath);
  const [coverage, normalization] = await Promise.all([
    loadJson(coverageFile.absolute),
    loadJson(normalizationFile.absolute),
  ]);
  assertTotals(coverage, normalization);
  const items = [];
  for (const item of coverage.coverage_items || []) {
    items.push(await verifiedCoverageItem(item));
  }
  if (items.length !== 51) throw new Error(`coverage_item_count:${items.length}`);
  const normalizationOutput = await normalizationEvidence(normalizationFile, normalization);
  if (normalizationOutput.output_count !== 29) {
    throw new Error(`normalization_output_count:${normalizationOutput.output_count}`);
  }
  const documents = [...new Map(items.map((item) => [item.source_document_key, {
    provider: item.provider,
    source_id: item.source_id,
    document_name: item.document_name,
    source_document_key: item.source_document_key,
  }])).values()].sort((left, right) =>
    left.source_document_key.localeCompare(right.source_document_key));
  const coverageSha256 = await fileSha256(coverageFile.absolute);
  const batchInputs = {
    git_head: gitHead,
    coverage_sha256: coverageSha256,
    normalization_output_aggregate_sha256: normalizationOutput.output_aggregate_sha256,
    items: items.map((item) => ({
      physical_identity: item.physical_identity,
      snapshot_sha256: item.snapshot_sha256,
      receipt_sha256: item.receipt_sha256,
      payload_sha256: item.payload_sha256,
      classification: item.classification,
    })),
  };
  const batchInputSha256 = sha256(Buffer.from(canonicalJson(batchInputs)));
  const batchId = `full-refresh-20260731-${gitHead.slice(0, 12)}-${batchInputSha256.slice(0, 16)}`;
  return {
    schema_version: "jobradar.frozen-fresh-batch/v1",
    batch_id: batchId,
    generated_at: generatedAt,
    frozen: true,
    git_head: gitHead,
    batch_input_hash_algorithm: "sha256(canonical-json(batch-inputs))",
    batch_input_sha256: batchInputSha256,
    coverage: {
      path: coverageFile.local,
      sha256: coverageSha256,
      dynamic_documents: 11,
      sheet_table_view_items: 51,
      unique_physical_items: 47,
      mapped_alias_items: 4,
      data_table_items: 29,
      non_data_items: 22,
      credential_data_persisted: false,
    },
    normalization: normalizationOutput,
    counts: normalization.counts,
    documents,
    items,
    credential_data_persisted: false,
  };
}


async function writeFrozenManifest(manifest, outputDir) {
  const directory = workspacePath(outputDir);
  await mkdir(directory.absolute, { recursive: true });
  const manifestPath = resolve(directory.absolute, `${manifest.batch_id}.json`);
  const encoded = Buffer.from(`${JSON.stringify(manifest, null, 2)}\n`);
  await writeFile(manifestPath, encoded, { flag: "wx" });
  const manifestSha256 = sha256(encoded);
  const sidecarPath = `${manifestPath}.sha256`;
  await writeFile(sidecarPath, `${manifestSha256}  ${basename(manifestPath)}\n`, { flag: "wx" });
  return {
    manifest_path: relative(ROOT, manifestPath),
    manifest_sha256: manifestSha256,
    sidecar_path: relative(ROOT, sidecarPath),
  };
}


async function verifyFrozenManifest(path) {
  const manifestPath = workspacePath(path);
  const manifestBytes = await readFile(manifestPath.absolute);
  const manifest = JSON.parse(manifestBytes.toString("utf8"));
  const rebuilt = await buildFrozenManifest({
    coveragePath: manifest.coverage.path,
    normalizationPath: manifest.normalization.report_path,
    generatedAt: manifest.generated_at,
    frozenGitHead: manifest.git_head,
  });
  if (canonicalJson(rebuilt) !== canonicalJson(manifest)) {
    throw new Error("frozen_manifest_recalculation_mismatch");
  }
  const manifestSha256 = sha256(manifestBytes);
  const sidecar = (await readFile(`${manifestPath.absolute}.sha256`, "utf8")).trim();
  if (sidecar !== `${manifestSha256}  ${basename(manifestPath.absolute)}`) {
    throw new Error("frozen_manifest_sidecar_mismatch");
  }
  return {
    batch_id: manifest.batch_id,
    batch_input_sha256: manifest.batch_input_sha256,
    manifest_path: manifestPath.local,
    manifest_sha256: manifestSha256,
    independently_verified: true,
    credential_data_persisted: false,
  };
}


async function main() {
  const verifyIndex = process.argv.indexOf("--verify");
  if (verifyIndex >= 0) {
    console.log(JSON.stringify(
      await verifyFrozenManifest(process.argv[verifyIndex + 1]), null, 2));
    return;
  }
  const generatedAt = new Date().toISOString();
  const manifest = await buildFrozenManifest({
    coveragePath: DEFAULT_COVERAGE,
    normalizationPath: DEFAULT_NORMALIZATION,
    generatedAt,
  });
  const output = await writeFrozenManifest(manifest, DEFAULT_OUTPUT_DIR);
  const verification = await verifyFrozenManifest(output.manifest_path);
  console.log(JSON.stringify({ ...output, ...verification }, null, 2));
}


if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  await main();
}

export {
  buildFrozenManifest,
  canonicalJson,
  verifyFrozenManifest,
  writeFrozenManifest,
};
