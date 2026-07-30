#!/usr/bin/env node

import { createHash } from "node:crypto";
import { mkdir, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { chromium } from "../../frontend/node_modules/playwright/index.mjs";

const endpoint = process.env.JOBRADAR_CAPTURE_CDP || "http://127.0.0.1:9224";
const outputRoot = process.env.JOBRADAR_CAPTURE_OUTPUT
  || "reports/overnight/fallback/wps_object_20260730";
const argumentValue = (name) => {
  const index = process.argv.indexOf(name);
  return index >= 0 ? process.argv[index + 1] || "" : "";
};
const documentFilter = argumentValue("--document") || process.env.JOBRADAR_CAPTURE_DOCUMENT || "";
const sheetFilter = Number(argumentValue("--sheet") || process.env.JOBRADAR_CAPTURE_SHEET || 0);
const SENSITIVE_QUERY = /(?:auth|token|csrf|xsrf|session|ticket|signature|secret|credential|passport|trace|track|device|account|user|campaign|utm_|share|source|channel|scene|spm|click|from_|referrer|referer|poc|uin|biz|mid|idx|sn)/i;
const URL_PATTERN = /https?:\/\/[^\s<>"'`\\]+/gi;

function sha256(value) {
  return createHash("sha256").update(value).digest("hex");
}

function safeName(value) {
  return String(value || "sheet").replace(/[^A-Za-z0-9_-]+/g, "_").slice(0, 120) || "sheet";
}

function sanitizeUrl(rawUrl) {
  try {
    const parsed = new URL(rawUrl);
    if (!/^https?:$/.test(parsed.protocol)) return null;
    for (const redirectKey of ["target_url", "targetUrl", "redirect_url", "redirectUrl", "url", "state", "next"]) {
      const redirect = parsed.searchParams.get(redirectKey);
      if (/^https?:\/\//i.test(redirect || "")) return sanitizeUrl(redirect);
    }
    parsed.username = "";
    parsed.password = "";
    for (const key of [...parsed.searchParams.keys()]) {
      if (SENSITIVE_QUERY.test(key)) parsed.searchParams.delete(key);
    }
    if (parsed.hash.includes("?")) {
      const [fragmentPath, fragmentQuery] = parsed.hash.slice(1).split(/\?(.*)/s, 2);
      const params = new URLSearchParams(fragmentQuery || "");
      for (const key of [...params.keys()]) {
        if (SENSITIVE_QUERY.test(key)) params.delete(key);
      }
      const query = params.toString();
      parsed.hash = `#${fragmentPath}${query ? `?${query}` : ""}`;
    } else if (/(?:auth|token|session|account|user|trace|track|credential)/i.test(parsed.hash)) {
      parsed.hash = "";
    }
    return parsed.toString();
  } catch {
    return null;
  }
}

function sanitizeCell(value) {
  if (value === null || value === undefined) return null;
  if (["number", "boolean"].includes(typeof value)) return value;
  const text = String(value);
  return text.replace(URL_PATTERN, (candidate) => sanitizeUrl(candidate) || "").slice(0, 20000);
}

async function withTimeout(promise, milliseconds, code) {
  let timer;
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error(code)), milliseconds);
  });
  try {
    return await Promise.race([promise, timeout]);
  } finally {
    clearTimeout(timer);
  }
}

const browser = await chromium.connectOverCDP(endpoint);
const contexts = browser.contexts();
if (contexts.length !== 1) throw new Error(`expected_one_context:${contexts.length}`);
const pages = contexts[0].pages().filter((page) => {
  try {
    const parsed = new URL(page.url());
    const documentKey = parsed.pathname.split("/").filter(Boolean).at(-1);
    return parsed.hostname === "www.kdocs.cn" && (!documentFilter || documentKey === documentFilter);
  } catch { return false; }
});
await mkdir(outputRoot, { recursive: true });
const runStartedAt = new Date().toISOString();
const results = [];

for (const page of pages) {
  const sourceDocumentKey = new URL(page.url()).pathname.split("/").filter(Boolean).at(-1);
  let metadata;
  try {
    metadata = await withTimeout(page.evaluate(async () => {
      const app = window.WPSOpenApi?.Application;
      if (!app) throw new Error("wps_application_unavailable");
      const workbook = await app.ActiveWorkbook;
      const worksheets = await (workbook?.Worksheets || app.Worksheets);
      const count = Number(await worksheets?.Count || 0);
      const sheets = [];
      for (let index = 1; index <= count; index += 1) {
        const sheet = await worksheets.Item(index);
        const range = await sheet.UsedRange;
        sheets.push({
          index,
          name: String(await sheet.Name || `Sheet${index}`),
          rows: Number(await (await range.Rows).Count || 0),
          columns: Number(await (await range.Columns).Count || 0),
          first_row: Number(await range.Row || 1),
          first_column: Number(await range.Column || 1),
        });
      }
      return sheets;
    }), 180000, "wps_metadata_timeout");
  } catch (error) {
    results.push({
      provider: "wps",
      source_document_key: sourceDocumentKey,
      status: "fresh_capture_failed",
      error: String(error?.message || error).slice(0, 240),
    });
    continue;
  }

  for (const sheetMeta of metadata.filter((item) => !sheetFilter || item.index === sheetFilter)) {
    const capturedAt = new Date().toISOString();
    try {
      const businessData = await withTimeout(page.evaluate(async (sheetIndex) => {
        const app = window.WPSOpenApi.Application;
        const workbook = await app.ActiveWorkbook;
        const worksheets = await (workbook?.Worksheets || app.Worksheets);
        const sheet = await worksheets.Item(sheetIndex);
        const range = await sheet.UsedRange;
        const rowCount = Number(await (await range.Rows).Count || 0);
        const columnCount = Number(await (await range.Columns).Count || 0);
        const firstRow = Number(await range.Row || 1);
        const firstColumn = Number(await range.Column || 1);
        let values;
        let readMode = "used_range_value2";
        try {
          values = await range.Value2;
          if (!Array.isArray(values)) values = await range.Value;
        } catch {
          const columnName = (column) => {
            let current = column;
            let result = "";
            while (current > 0) {
              current -= 1;
              result = String.fromCharCode(65 + (current % 26)) + result;
              current = Math.floor(current / 26);
            }
            return result;
          };
          const lastColumn = firstColumn + Math.max(columnCount, 1) - 1;
          const chunkRows = 250;
          values = [];
          readMode = "row_chunked_range_value2";
          for (let offset = 0; offset < rowCount; offset += chunkRows) {
            const startRow = firstRow + offset;
            const endRow = Math.min(firstRow + rowCount - 1, startRow + chunkRows - 1);
            const chunk = await sheet.Range(
              `${columnName(firstColumn)}${startRow}:${columnName(lastColumn)}${endRow}`,
            );
            let chunkValues = await chunk.Value2;
            if (!Array.isArray(chunkValues)) chunkValues = await chunk.Value;
            if (!Array.isArray(chunkValues)) chunkValues = [[chunkValues]];
            else if (chunkValues.length && !Array.isArray(chunkValues[0])) chunkValues = [chunkValues];
            values.push(...chunkValues);
          }
        }
        if (!Array.isArray(values)) values = [[values]];
        const links = [];
        try {
          const hyperlinks = await range.Hyperlinks;
          const count = Math.min(Number(await hyperlinks.Count || 0), 100000);
          for (let index = 1; index <= count; index += 1) {
            const link = await hyperlinks.Item(index);
            const linkRange = await link.Range;
            links.push({
              link_text: String(await link.TextToDisplay || ""),
              link_url: String(await link.Address || await link.SubAddress || ""),
              original_row: Number(await linkRange?.Row || 0) || null,
              original_column: Number(await linkRange?.Column || 0) || null,
            });
          }
        } catch {}
        return { values, links, read_mode: readMode };
      }, sheetMeta.index), 180000, "wps_sheet_read_timeout");

      const records = businessData.values.map((row, rowOffset) => {
        const cells = (Array.isArray(row) ? row : [row]).map((value, columnOffset) => ({
          column: sheetMeta.first_column + columnOffset,
          value: sanitizeCell(value),
        }));
        const originalRow = sheetMeta.first_row + rowOffset;
        return {
          original_row: originalRow,
          source_record_key: `${sourceDocumentKey}:${sheetMeta.index}:r${originalRow}`,
          cells,
        };
      });
      const links = businessData.links.map((link) => ({
        link_text: sanitizeCell(link.link_text),
        link_url: sanitizeUrl(link.link_url),
        original_row: link.original_row,
        original_column: link.original_column,
        source_record_key: `${sourceDocumentKey}:${sheetMeta.index}:r${link.original_row || "?"}`,
      })).filter((link) => link.link_url);
      const snapshot = {
        schema_version: "jobradar.wps-business-snapshot/v1",
        captured_at: capturedAt,
        provider: "wps",
        capture_path: "main_world_wps_open_api_used_range",
        read_mode: businessData.read_mode,
        source_document_key: sourceDocumentKey,
        source_sheet_key: String(sheetMeta.index),
        sheet_name: sheetMeta.name,
        physical_rows: sheetMeta.rows,
        physical_columns: sheetMeta.columns,
        first_row: sheetMeta.first_row,
        first_column: sheetMeta.first_column,
        records,
        links,
        completeness: records.length === sheetMeta.rows ? "complete" : "partial",
        credential_data_persisted: false,
      };
      const serialized = Buffer.from(JSON.stringify(snapshot));
      const payloadHash = sha256(serialized);
      const identity = `${sourceDocumentKey}__${sheetMeta.index}__${safeName(sheetMeta.name)}`;
      const snapshotPath = join(outputRoot, `${identity}.json`);
      const receiptPath = join(outputRoot, `${identity}.receipt.json`);
      await writeFile(snapshotPath, `${JSON.stringify({ ...snapshot, payload_hash: payloadHash }, null, 2)}\n`, "utf8");
      const receipt = {
        schema_version: "jobradar.wps-capture-receipt/v1",
        provider: "wps",
        source_document_key: sourceDocumentKey,
        source_sheet_key: String(sheetMeta.index),
        sheet_name: sheetMeta.name,
        captured_at: capturedAt,
        snapshot_path: snapshotPath,
        payload_hash: payloadHash,
        physical_rows: sheetMeta.rows,
        captured_rows: records.length,
        link_count: links.length,
        read_mode: businessData.read_mode,
        completeness: snapshot.completeness,
        status: snapshot.completeness === "complete" ? "fresh_business_snapshot" : "fresh_capture_partial",
        credential_data_persisted: false,
      };
      await writeFile(receiptPath, `${JSON.stringify(receipt, null, 2)}\n`, "utf8");
      results.push(receipt);
    } catch (error) {
      results.push({
        provider: "wps",
        source_document_key: sourceDocumentKey,
        source_sheet_key: String(sheetMeta.index),
        sheet_name: sheetMeta.name,
        status: "fresh_capture_failed",
        error: String(error?.message || error).slice(0, 240),
      });
    }
  }
}

const report = {
  schema_version: "jobradar.wps-capture-checkpoint/v1",
  captured_at: runStartedAt,
  endpoint: "127.0.0.1:9224",
  complete: results.filter((item) => item.status === "fresh_business_snapshot").length,
  failed: results.filter((item) => item.status !== "fresh_business_snapshot").length,
  credential_data_persisted: false,
  results,
};
const checkpointSuffix = [documentFilter, sheetFilter || "all"].filter(Boolean).map(safeName).join("__") || "all";
await writeFile(join(outputRoot, `checkpoint__${checkpointSuffix}.json`), `${JSON.stringify(report, null, 2)}\n`, "utf8");
console.log(JSON.stringify(report, null, 2));
process.exit(0);
