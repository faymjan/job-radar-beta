#!/usr/bin/env node

import { chromium } from "../../frontend/node_modules/playwright/index.mjs";

const browser = await chromium.connectOverCDP(
  process.env.JOBRADAR_CAPTURE_CDP || "http://127.0.0.1:9224",
);
const pages = browser.contexts()[0].pages();
const providerFilter = process.env.JOBRADAR_CAPTURE_PROVIDER || "";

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
  if (!provider || (providerFilter && provider !== providerFilter)) continue;
  const result = await page.evaluate((selectedProvider) => {
    const sensitive = /(?:auth|cookie|csrf|xsrf|token|session|account|user|member|tenant|trace|track|device|passport|header|conn|share|nonce)/i;
    const describe = (value) => {
      const type = value === null ? "null" : typeof value;
      let properties = [];
      let prototypeProperties = [];
      if ((type === "object" || type === "function") && value) {
        try {
          properties = Object.getOwnPropertyNames(value)
            .filter((property) => !sensitive.test(property))
            .slice(0, 240);
        } catch {}
        if (type === "function") {
          try {
            prototypeProperties = Object.getOwnPropertyNames(value.prototype || {})
              .filter((property) => !sensitive.test(property))
              .slice(0, 240);
          } catch {}
        }
      }
      return { type, properties, prototypeProperties };
    };
    if (selectedProvider === "wps") {
      return {
        api: describe(window.WPSOpenApi),
        application: describe(window.WPSOpenApi?.Application),
        ksheetApplication: describe(window.WPSOpenApi?.KSheetApplication),
        etApplication: describe(window.WPSOpenApi?.EtApplication),
      };
    }
    if (selectedProvider === "tencent") {
      return {
        app: describe(window.SpreadsheetApp),
        workbook: describe(window.SpreadsheetApp?.workbook),
        dataCenter: describe(window.SpreadsheetApp?.dataCenterService),
        sheetLoader: describe(window.SpreadsheetApp?.sheetApiLoader),
      };
    }
    return {
      store: describe(window.bitableStore),
      app: describe(window.bitableStore?.app),
      modelOperator: describe(window.bitableStore?.modelOperator),
      baseMeta: describe(window.bitableStore?.baseMeta),
    };
  }, provider);
  results.push({ provider, result });
}

console.log(JSON.stringify(results, null, 2));
process.exit(0);
