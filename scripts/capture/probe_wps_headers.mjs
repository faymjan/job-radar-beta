#!/usr/bin/env node

import { chromium } from "../../frontend/node_modules/playwright/index.mjs";

const browser = await chromium.connectOverCDP(
  process.env.JOBRADAR_CAPTURE_CDP || "http://127.0.0.1:9224",
);
const page = browser.contexts()[0].pages().find((item) => new URL(item.url()).hostname === "www.kdocs.cn");
if (!page) throw new Error("WPS page is not open");

const result = await page.evaluate(async () => {
  const keyword = /(?:公司|企业|岗位|职位|地点|学历|专业|薪资|截止|链接|行业|届|招聘|状态|人数|要求|批次|单位|公告|投递|工作|城市|序号|更新|类别|性质|对象)/;
  const app = window.WPSOpenApi.Application;
  const workbook = await app.ActiveWorkbook;
  const worksheets = await workbook.Worksheets;
  const count = Number(await worksheets.Count || 0);
  const toColumn = (number) => {
    let value = number;
    let result = "";
    while (value > 0) {
      value -= 1;
      result = String.fromCharCode(65 + (value % 26)) + result;
      value = Math.floor(value / 26);
    }
    return result;
  };
  const output = [];
  for (let index = 1; index <= count; index += 1) {
    const sheet = await worksheets.Item(index);
    const name = String(await sheet.Name || "");
    const usedRange = await sheet.UsedRange;
    const columns = Number(await (await usedRange.Columns).Count || 0);
    const rows = Math.min(20, Number(await (await usedRange.Rows).Count || 0));
    const range = await sheet.Range(`A1:${toColumn(columns)}${rows}`);
    const values = await range.Text;
    const candidates = [];
    for (let rowIndex = 0; rowIndex < values.length; rowIndex += 1) {
      const row = Array.isArray(values[rowIndex]) ? values[rowIndex] : [values[rowIndex]];
      for (let columnIndex = 0; columnIndex < row.length; columnIndex += 1) {
        const text = String(row[columnIndex] ?? "").replace(/\s+/g, " ").trim();
        if (!text || !keyword.test(text)) continue;
        candidates.push({ row: rowIndex + 1, column: columnIndex + 1, text: text.slice(0, 100) });
      }
    }
    output.push({ index, name, rows, columns, candidates: candidates.slice(0, 100) });
  }
  return output;
});

console.log(JSON.stringify(result, null, 2));
process.exit(0);
