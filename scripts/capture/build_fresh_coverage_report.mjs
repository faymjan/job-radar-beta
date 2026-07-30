#!/usr/bin/env node

import { readFile, readdir, writeFile } from "node:fs/promises";
import { basename, join } from "node:path";

const manifestPath = "reports/overnight/manifest/full_dynamic_manifest_20260730.json";
const outputPath = "reports/overnight/fallback/fresh_coverage_20260730.json";
const cdpRoots = [
  "reports/overnight/fallback/cdp_samples_20260730_parallel",
  "reports/overnight/fallback/tencent_jsonp_20260730",
  "reports/overnight/fallback/tencent_manifest_20260730",
  "reports/overnight/fallback/feishu_manifest_20260730",
];
const wpsRoot = "reports/overnight/fallback/wps_object_20260730";

async function existingJsonFiles(root, suffix) {
  try { return (await readdir(root)).filter((name) => name.endsWith(suffix)); } catch { return []; }
}

const cdpIndex = new Map();
for (const root of cdpRoots) {
  for (const file of await existingJsonFiles(root, ".receipt.json")) {
    const receipt = JSON.parse(await readFile(join(root, file), "utf8"));
    const snapshot = JSON.parse(await readFile(receipt.snapshot_path, "utf8"));
    const businessPayloadCount = snapshot.responses?.filter((item) => item.payload !== undefined).length || 0;
    if (!businessPayloadCount || snapshot.authentication_required) continue;
    const key = `${receipt.source_document_key}\0${receipt.source_sheet_key}`;
    const candidate = {
      provider: receipt.provider,
      source_document_key: receipt.source_document_key,
      source_sheet_key: receipt.source_sheet_key,
      captured_at: receipt.captured_at,
      snapshot_path: receipt.snapshot_path,
      payload_hash: receipt.payload_hash,
      business_payload_count: businessPayloadCount,
      physical_row_estimate: snapshot.physical_row_estimate,
      status: "fresh_business_snapshot",
    };
    const existing = cdpIndex.get(key);
    if (!existing || candidate.captured_at > existing.captured_at) cdpIndex.set(key, candidate);
  }
}

const wpsIndex = new Map();
for (const file of await existingJsonFiles(wpsRoot, ".receipt.json")) {
  const receipt = JSON.parse(await readFile(join(wpsRoot, file), "utf8"));
  if (receipt.status !== "fresh_business_snapshot" || receipt.completeness !== "complete") continue;
  wpsIndex.set(`${receipt.source_document_key}\0${receipt.sheet_name}`, {
    provider: "wps",
    source_document_key: receipt.source_document_key,
    source_sheet_key: receipt.source_sheet_key,
    sheet_name: receipt.sheet_name,
    captured_at: receipt.captured_at,
    snapshot_path: receipt.snapshot_path,
    payload_hash: receipt.payload_hash,
    physical_rows: receipt.physical_rows,
    captured_rows: receipt.captured_rows,
    link_count: receipt.link_count,
    status: receipt.status,
  });
}

const manifest = JSON.parse(await readFile(manifestPath, "utf8"));
const dataItems = [];
for (const document of manifest.documents || []) {
  for (const sheet of document.sheets || []) {
    if (!["job_table", "company_lead_table"].includes(sheet.classification)) continue;
    const provider = document.provider === "tencent_docs" ? "tencent" : document.provider;
    const capture = provider === "wps"
      ? wpsIndex.get(`${document.stable_id}\0${sheet.name}`)
      : cdpIndex.get(`${document.stable_id}\0${sheet.stable_id}`);
    dataItems.push({
      provider,
      document_name: document.name,
      source_document_key: document.stable_id,
      item_name: sheet.name,
      source_sheet_key: sheet.stable_id,
      classification: sheet.classification,
      fresh: Boolean(capture),
      capture: capture || null,
    });
  }
}

const manifestWpsKeys = new Set(dataItems.filter((item) => item.provider === "wps")
  .map((item) => `${item.source_document_key}\0${item.item_name}`));
const newlyDiscoveredWpsSheets = [...wpsIndex.entries()]
  .filter(([key]) => !manifestWpsKeys.has(key))
  .map(([, capture]) => capture)
  .sort((left, right) => `${left.source_document_key}\0${left.sheet_name}`
    .localeCompare(`${right.source_document_key}\0${right.sheet_name}`));

const report = {
  schema_version: "jobradar.fresh-coverage/v1",
  generated_at: new Date().toISOString(),
  manifest: basename(manifestPath),
  manifest_data_items: dataItems.length,
  manifest_fresh_complete: dataItems.filter((item) => item.fresh).length,
  manifest_fresh_blocked: dataItems.filter((item) => !item.fresh).length,
  by_provider: Object.fromEntries(["tencent", "feishu", "wps"].map((provider) => [provider, {
    data_items: dataItems.filter((item) => item.provider === provider).length,
    fresh_complete: dataItems.filter((item) => item.provider === provider && item.fresh).length,
  }])),
  newly_discovered_wps_sheets: newlyDiscoveredWpsSheets.length,
  credential_data_persisted: false,
  data_items: dataItems,
  extra_wps_sheets: newlyDiscoveredWpsSheets,
};
await writeFile(outputPath, `${JSON.stringify(report, null, 2)}\n`, "utf8");
console.log(JSON.stringify({
  output: outputPath,
  manifest_data_items: report.manifest_data_items,
  manifest_fresh_complete: report.manifest_fresh_complete,
  manifest_fresh_blocked: report.manifest_fresh_blocked,
  by_provider: report.by_provider,
  newly_discovered_wps_sheets: report.newly_discovered_wps_sheets,
}, null, 2));
