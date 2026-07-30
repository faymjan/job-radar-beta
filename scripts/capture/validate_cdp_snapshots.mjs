#!/usr/bin/env node

import { readFile, readdir, writeFile } from "node:fs/promises";
import { join } from "node:path";
import vm from "node:vm";

const inputRoot = process.env.JOBRADAR_CAPTURE_OUTPUT
  || "reports/overnight/fallback/cdp_samples_20260730_parallel";
const outputPath = process.env.JOBRADAR_CAPTURE_VALIDATION
  || join(inputRoot, "validated-report.json");
const coreContext = vm.createContext({ URL });
coreContext.globalThis = coreContext;
vm.runInContext(await readFile("tools/jobradar-capture-extension/capture-core.js", "utf8"), coreContext);
const core = coreContext.JobRadarCaptureCore;

const files = (await readdir(inputRoot)).filter((name) => name.endsWith(".json")
  && !name.endsWith(".receipt.json")
  && !name.startsWith("sample-report")
  && name !== "validated-report.json");
const tables = [];
for (const file of files) {
  const snapshot = JSON.parse(await readFile(join(inputRoot, file), "utf8"));
  const links = new Map();
  for (const response of snapshot.responses || []) {
    if (!response.payload) continue;
    const extracted = core.extractLinks(response.payload, {
      source_document_key: snapshot.source_document_key,
      source_sheet_key: snapshot.source_sheet_key,
    });
    for (const link of extracted.links) links.set(link.link_record_key, link);
  }
  const linkList = [...links.values()];
  const completeLineage = linkList.filter((link) => link.link_text && link.link_url
    && link.source_document_key && link.source_sheet_key && link.source_record_key
    && link.original_row !== null && link.original_column !== null);
  const responseBodyCaptured = Number(snapshot.response_body_count || 0) > 0;
  const businessPayloadCount = snapshot.responses?.filter((item) => item.payload !== undefined).length || 0;
  const freshPass = businessPayloadCount > 0 && snapshot.authentication_required === false;
  tables.push({
    provider: snapshot.provider,
    source_document_key: snapshot.source_document_key,
    source_sheet_key: snapshot.source_sheet_key,
    captured_at: snapshot.captured_at,
    snapshot_file: file,
    payload_hash: snapshot.payload_hash,
    response_body_count: snapshot.response_body_count || 0,
    business_payload_count: businessPayloadCount,
    physical_row_estimate: snapshot.physical_row_estimate,
    authentication_required: Boolean(snapshot.authentication_required),
    fresh_pass: freshPass,
    websocket_frames: (snapshot.websocket || []).reduce((sum, socket) => sum + Number(socket.frames || 0), 0),
    links: linkList,
    link_count: linkList.length,
    complete_lineage_links: completeLineage.length,
    status: freshPass ? "fresh_validated" : "fresh_blocked",
  });
}

const report = {
  schema_version: "jobradar.cdp-validated-report/v1",
  generated_at: new Date().toISOString(),
  source: "independent_user_data_dir_cdp",
  endpoint: "127.0.0.1:9224",
  table_count: tables.length,
  fresh_validated: tables.filter((item) => item.fresh_pass).length,
  fresh_blocked: tables.filter((item) => !item.fresh_pass).length,
  total_response_bodies: tables.reduce((sum, item) => sum + item.response_body_count, 0),
  total_links: tables.reduce((sum, item) => sum + item.link_count, 0),
  total_complete_lineage_links: tables.reduce((sum, item) => sum + item.complete_lineage_links, 0),
  credential_data_persisted: false,
  tables,
};
await writeFile(outputPath, `${JSON.stringify(report, null, 2)}\n`, "utf8");
console.log(JSON.stringify({
  output: outputPath,
  table_count: report.table_count,
  fresh_validated: report.fresh_validated,
  fresh_blocked: report.fresh_blocked,
  total_response_bodies: report.total_response_bodies,
  total_links: report.total_links,
  total_complete_lineage_links: report.total_complete_lineage_links,
}, null, 2));
