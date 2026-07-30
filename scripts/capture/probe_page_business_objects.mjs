#!/usr/bin/env node

import { chromium } from "../../frontend/node_modules/playwright/index.mjs";

const endpoint = process.env.JOBRADAR_CAPTURE_CDP || "http://127.0.0.1:9224";
const browser = await chromium.connectOverCDP(endpoint);
const context = browser.contexts()[0];
const pages = context.pages();

function providerFor(url) {
  const host = new URL(url).hostname;
  if (host === "docs.qq.com") return "tencent";
  if (host.endsWith(".feishu.cn")) return "feishu";
  if (host === "www.kdocs.cn") return "wps";
  return null;
}

const results = [];
for (const page of pages) {
  const provider = providerFor(page.url());
  if (!provider) continue;
  const candidates = await page.evaluate(() => {
    const term = /(?:sheet|workbook|worksheet|office|wps|spread|bitable|base|record|grid|cell|application|pad|range)/i;
    const sensitive = /(?:auth|cookie|csrf|xsrf|token|session|account|user|member|tenant|trace|track|device|passport|header)/i;
    const names = Object.getOwnPropertyNames(window)
      .filter((name) => term.test(name) && !sensitive.test(name))
      .slice(0, 300);
    return names.map((name) => {
      let value;
      try { value = window[name]; } catch { return { name, type: "unreadable", properties: [] }; }
      const type = value === null ? "null" : typeof value;
      let properties = [];
      if ((type === "object" || type === "function") && value) {
        try {
          properties = Object.getOwnPropertyNames(value)
            .filter((property) => !sensitive.test(property))
            .slice(0, 160);
        } catch {}
      }
      return { name, type, properties };
    });
  });
  results.push({ provider, candidates });
}

console.log(JSON.stringify(results, null, 2));
process.exit(0);
