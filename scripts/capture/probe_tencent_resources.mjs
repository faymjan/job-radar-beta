#!/usr/bin/env node

import { chromium } from "../../frontend/node_modules/playwright/index.mjs";

const endpoint = process.env.JOBRADAR_CAPTURE_CDP || "http://127.0.0.1:9224";
const documentKey = process.argv[process.argv.indexOf("--document") + 1] || "";
const browser = await chromium.connectOverCDP(endpoint);
const page = browser.contexts()[0].pages().find((candidate) => {
  try {
    const parsed = new URL(candidate.url());
    return parsed.hostname === "docs.qq.com" && parsed.pathname.includes(documentKey);
  } catch { return false; }
});
if (!page) throw new Error(`tencent_page_not_found:${documentKey}`);

const resources = await page.evaluate(() => {
  const sensitive = /(?:auth|login|passport|account|track|trace|report|monitor|collect|beacon|log)/i;
  const relevant = /(?:sheet|cell|row|workbook|document|data|record|grid|load|dop-api|office|pad|view)/i;
  const grouped = new Map();
  for (const entry of performance.getEntriesByType("resource")) {
    try {
      const parsed = new URL(entry.name);
      if (sensitive.test(`${parsed.hostname}${parsed.pathname}`) || !relevant.test(parsed.pathname)) continue;
      const key = `${parsed.hostname}${parsed.pathname}`;
      const current = grouped.get(key) || {
        host: parsed.hostname,
        path: parsed.pathname,
        initiator_types: new Set(),
        count: 0,
      };
      current.initiator_types.add(entry.initiatorType || "unknown");
      current.count += 1;
      grouped.set(key, current);
    } catch {}
  }
  return [...grouped.values()].map((item) => ({
    ...item,
    initiator_types: [...item.initiator_types],
  })).sort((left, right) => right.count - left.count).slice(0, 300);
});

console.log(JSON.stringify({ source_document_key: documentKey, resources }, null, 2));
process.exit(0);
