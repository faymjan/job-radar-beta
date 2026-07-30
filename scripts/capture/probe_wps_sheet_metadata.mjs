#!/usr/bin/env node

import { chromium } from "../../frontend/node_modules/playwright/index.mjs";

const browser = await chromium.connectOverCDP(
  process.env.JOBRADAR_CAPTURE_CDP || "http://127.0.0.1:9224",
);
const pages = browser.contexts()[0].pages().filter((item) => new URL(item.url()).hostname === "www.kdocs.cn");
if (!pages.length) throw new Error("WPS page is not open");

const results = [];
for (const page of pages) {
  const sourceDocumentKey = new URL(page.url()).pathname.split("/").filter(Boolean).at(-1);
  const result = await page.evaluate(async () => {
  const app = window.WPSOpenApi?.Application;
  if (!app) return { available: false };
  const workbook = await app.ActiveWorkbook;
  const worksheets = await (workbook?.Worksheets || app.Worksheets);
  const count = Number(await worksheets?.Count || 0);
  const sheets = [];
  for (let index = 1; index <= count; index += 1) {
    const sheet = await worksheets.Item(index);
    const name = String(await sheet.Name || "");
    const usedRange = await sheet.UsedRange;
    const rows = await usedRange.Rows;
    const columns = await usedRange.Columns;
    sheets.push({
      index,
      name,
      rows: Number(await rows.Count || 0),
      columns: Number(await columns.Count || 0),
      row: Number(await usedRange.Row || 0),
      column: Number(await usedRange.Column || 0),
    });
  }
  return { available: true, count, sheets };
  });
  results.push({ source_document_key: sourceDocumentKey, ...result });
}

console.log(JSON.stringify(results, null, 2));
process.exit(0);
