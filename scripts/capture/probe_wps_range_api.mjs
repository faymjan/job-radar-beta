#!/usr/bin/env node

import { chromium } from "../../frontend/node_modules/playwright/index.mjs";

const browser = await chromium.connectOverCDP(process.env.JOBRADAR_CAPTURE_CDP || "http://127.0.0.1:9224");
const pages = browser.contexts()[0].pages().filter((item) => new URL(item.url()).hostname === "www.kdocs.cn");
if (!pages.length) throw new Error("WPS page is not open");

const results = [];
for (const page of pages) {
  const sourceDocumentKey = new URL(page.url()).pathname.split("/").filter(Boolean).at(-1);
  const result = await page.evaluate(async () => {
  const app = window.WPSOpenApi.Application;
  const candidates = [app];
  if (window.WPSOpenApi.KSheetApplication) {
    try { candidates.unshift(new window.WPSOpenApi.KSheetApplication()); } catch {}
    try { candidates.unshift(await window.WPSOpenApi.KSheetApplication()); } catch {}
  }
  let range = null;
  let selectedProperties = [];
  for (const candidate of candidates) {
    let sheet = null;
    try { sheet = await (await (await candidate.ActiveWorkbook).Worksheets).Item(1); } catch {}
    for (const createRange of [
      () => sheet?.Range("A1:C5"),
      () => candidate.Range("A1:C5"),
      () => sheet?.UsedRange,
    ]) {
    try {
      range = await createRange();
      if (range) {
        selectedProperties = Object.getOwnPropertyNames(candidate || {}).slice(0, 300);
        break;
      }
    } catch {}
    }
    if (range) break;
  }
  if (!range) return { available: false, reason: "range_api_unavailable" };
  const describe = async (name) => {
    let value;
    try { value = await range[name]; } catch (error) { return { name, error: String(error?.message || error).slice(0, 160) }; }
    return {
      name,
      type: Array.isArray(value) ? "array" : typeof value,
      length: Array.isArray(value) || typeof value === "string" ? value.length : undefined,
      nestedArray: Array.isArray(value) && Array.isArray(value[0]),
      properties: value && typeof value === "object" ? Object.getOwnPropertyNames(value).slice(0, 120) : undefined,
    };
  };
  let hyperlink = { count: 0 };
  try {
    const hyperlinks = await range.Hyperlinks;
    const count = Number(await hyperlinks.Count || 0);
    hyperlink = { count };
    if (count > 0) {
      const first = await hyperlinks.Item(1);
      const firstRange = await first.Range;
      hyperlink.first = {
        properties: Object.getOwnPropertyNames(first || {}).slice(0, 120),
        address: String(await first.Address || ""),
        subAddress: String(await first.SubAddress || ""),
        text: String(await first.TextToDisplay || ""),
        row: Number(await firstRange?.Row || 0),
        column: Number(await firstRange?.Column || 0),
      };
    }
  } catch (error) {
    hyperlink = { count: 0, error: String(error?.message || error).slice(0, 160) };
  }
  return {
    available: true,
    selectedApplicationProperties: selectedProperties,
    properties: Object.getOwnPropertyNames(range || {}).slice(0, 300),
    values: await Promise.all(["Text", "Value", "Value2", "Formula", "Address", "Hyperlinks"].map(describe)),
    hyperlink,
  };
  });
  results.push({ source_document_key: sourceDocumentKey, ...result });
}

console.log(JSON.stringify(results, null, 2));
process.exit(0);
