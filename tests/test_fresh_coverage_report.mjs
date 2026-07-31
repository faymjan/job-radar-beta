import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import {
  WPS_DYNAMIC_CLASSIFICATIONS,
  buildCoverage,
  indexLatest,
  verifyCdpReceipt,
} from "../scripts/capture/build_fresh_coverage_report.mjs";

const sha256 = (value) => createHash("sha256").update(value).digest("hex");
const root = await mkdtemp(join(tmpdir(), "jobradar-coverage-"));

try {
  const snapshotPath = join(root, "sample.json");
  const receiptPath = join(root, "sample.receipt.json");
  const snapshot = {
    credential_data_persisted: false,
    responses: [{ url_path: "/business/records", payload: { rows: 1 } }],
    business_tables: [{
      source_sheet_key: "sheet-1",
      physical_rows: 1,
      captured_rows: 1,
      records: [{
        source_record_key: "doc-1:sheet-1:r2",
        original_row: 2,
        links: [{
          link_text: "投递",
          link_url: "https://careers.example.test/job/1",
          original_row: 2,
          original_column: 3,
        }],
      }],
    }],
  };
  const payloadHash = sha256(Buffer.from(JSON.stringify({
    responses: snapshot.responses,
    business_tables: snapshot.business_tables,
  })));
  const receipt = {
    status: "fresh_response_captured",
    provider: "feishu",
    source_document_key: "doc-1",
    source_sheet_key: "sheet-1",
    captured_at: "2026-07-31T00:00:00.000Z",
    snapshot_path: snapshotPath,
    credential_data_persisted: false,
    payload_hash: payloadHash,
    business_row_count: 1,
    business_payload_count: 1,
    table_completeness: [{
      source_sheet_key: "sheet-1",
      physical_rows: 1,
      captured_rows: 1,
      complete: true,
    }],
  };
  const save = async () => {
    await writeFile(snapshotPath, JSON.stringify(snapshot));
    await writeFile(receiptPath, JSON.stringify(receipt));
  };
  await save();
  const verified = await verifyCdpReceipt(root, "sample.receipt.json");
  assert.equal(verified.hash_verified, true);
  assert.equal(verified.row_complete, true);
  assert.equal(verified.lineage_complete, true);
  assert.equal(verified.all_chunks_loaded, true);
  assert.equal(verified.lineage.complete_records, 1);
  assert.equal(verified.link_count, 1);
  assert.equal(verified.credential_data_persisted, false);

  receipt.payload_hash = "0".repeat(64);
  await save();
  await assert.rejects(
    verifyCdpReceipt(root, "sample.receipt.json"),
    /invalid_secure_cdp_receipt/,
  );

  receipt.payload_hash = payloadHash;
  snapshot.business_tables[0].physical_rows = 2;
  receipt.payload_hash = sha256(Buffer.from(JSON.stringify({
    responses: snapshot.responses,
    business_tables: snapshot.business_tables,
  })));
  await save();
  await assert.rejects(
    verifyCdpReceipt(root, "sample.receipt.json"),
    /invalid_secure_cdp_receipt/,
  );

  snapshot.business_tables[0].physical_rows = 1;
  receipt.credential_data_persisted = true;
  receipt.payload_hash = sha256(Buffer.from(JSON.stringify({
    responses: snapshot.responses,
    business_tables: snapshot.business_tables,
  })));
  await save();
  await assert.rejects(
    verifyCdpReceipt(root, "sample.receipt.json"),
    /invalid_secure_cdp_receipt/,
  );

  receipt.credential_data_persisted = false;
  snapshot.responses[0].payload.Authorization = "must-not-persist";
  receipt.payload_hash = sha256(Buffer.from(JSON.stringify({
    responses: snapshot.responses,
    business_tables: snapshot.business_tables,
  })));
  await save();
  await assert.rejects(
    verifyCdpReceipt(root, "sample.receipt.json"),
    /invalid_secure_cdp_receipt/,
  );

  const indexed = indexLatest([
    { source_document_key: "doc", source_sheet_key: "sheet", captured_at: "2026-07-30T00:00:00Z", marker: "old" },
    { source_document_key: "doc", source_sheet_key: "sheet", captured_at: "2026-07-31T00:00:00Z", marker: "fresh" },
    { source_document_key: "doc", source_sheet_key: "other", captured_at: "2026-07-29T00:00:00Z", marker: "other" },
  ], (item) => `${item.source_document_key}\0${item.source_sheet_key}`);
  assert.equal(indexed.get("doc\0sheet").marker, "fresh");
  assert.equal(indexed.size, 2);

  const dynamicCounts = [...WPS_DYNAMIC_CLASSIFICATIONS.values()].reduce((counts, item) => {
    counts[item[0]] = (counts[item[0]] || 0) + 1;
    return counts;
  }, {});
  assert.deepEqual(dynamicCounts, { NON_DATA: 7, JOB_DATA: 5 });

  const missingManifest = join(root, "missing-manifest.json");
  await writeFile(missingManifest, JSON.stringify({
    documents: [{
      provider: "tencent_docs",
      stable_id: "missing-doc",
      source_id: "missing-source",
      name: "Missing",
      sheets: [{
        stable_id: "missing-sheet",
        name: "Missing",
        classification: "job_table",
      }],
    }],
  }));
  await assert.rejects(buildCoverage({
    manifestPath: missingManifest,
    cdpRoots: [join(root, "no-cdp")],
    wpsRoots: [join(root, "no-wps")],
    enforceExpected: false,
    write: false,
  }), /fresh_capture_missing:missing-doc\/missing-sheet/);

  const reportPath = "reports/overnight/fallback/fresh_coverage_secure_20260731.json";
  try {
    const report = JSON.parse(await readFile(reportPath, "utf8"));
    assert.equal(report.dynamic_documents, 11);
    assert.equal(report.sheet_table_view_items, 51);
    assert.equal(report.unique_physical_items, 47);
    assert.equal(report.mapped_alias_items, 4);
    assert.equal(report.data_table_items, 29);
    assert.equal(report.manifest_data_items, 24);
    assert.equal(report.dynamic_data_items, 5);
    assert.equal(report.non_data_items, 22);
    assert.equal(report.unresolved_items, 0);
    assert.equal(report.fresh_complete, 29);
    assert.equal(report.fresh_blocked, 0);
  } catch (error) {
    if (error?.code !== "ENOENT") throw error;
  }

  console.log("[OK] secure Fresh coverage receipt/hash/classification gates");
} finally {
  await rm(root, { recursive: true, force: true });
}
