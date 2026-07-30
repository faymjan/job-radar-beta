#!/usr/bin/env node

import { chromium } from "../../frontend/node_modules/playwright/index.mjs";

const endpoint = process.env.JOBRADAR_CAPTURE_CDP || "http://127.0.0.1:9224";
const sources = [
  {
    provider: "feishu",
    url: "https://ycnynolbv7lx.feishu.cn/base/M7p6bYxFWa3GcXscQ1HcHaAWnod?table=tbl9yRzedJi2IHX3&view=vewXjLcyvq",
  },
  { provider: "wps", url: "https://www.kdocs.cn/l/cgwTrw5tEYiR" },
];

const browser = await chromium.connectOverCDP(endpoint);
const context = browser.contexts()[0];
const opened = [];
for (const source of sources) {
  const page = await context.newPage();
  await page.goto(source.url, { waitUntil: "domcontentloaded", timeout: 60000 }).catch(() => {});
  await page.bringToFront();
  opened.push({ provider: source.provider, url: await page.url(), title: await page.title() });
}
console.log(JSON.stringify({ endpoint: "127.0.0.1:9224", opened }, null, 2));
