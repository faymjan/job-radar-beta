#!/usr/bin/env node

import { createHash } from "node:crypto";
import { mkdir, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { chromium } from "../../frontend/node_modules/playwright/index.mjs";

const argumentValue = (name) => {
  const index = process.argv.indexOf(name);
  return index >= 0 ? process.argv[index + 1] || "" : "";
};
const endpoint = process.env.JOBRADAR_CAPTURE_CDP || "http://127.0.0.1:9224";
const outputRoot = argumentValue("--output") || process.env.JOBRADAR_CAPTURE_OUTPUT
  || "reports/overnight/fallback/cdp_samples";
const documentFilter = argumentValue("--document") || process.env.JOBRADAR_CAPTURE_DOCUMENT || "";
const requestedUrl = argumentValue("--url");
const SENSITIVE = /(?:auth|cookie|csrf|xsrf|token|session|account|user|member|tenant|trace|track|device|passport|header|nonce|secret|credential|profile|identity|email|phone|mobile|avatar|nickname|displayname)/i;
const ROW_KEYS = /^(?:row|rows|records|record|items|values|cells|data|results|total|count|pagination|page|sheet|table|view)/i;

const TARGETS = [
  {
    provider: "tencent",
    label: "腾讯 牛马国央企周更",
    url: "https://docs.qq.com/sheet/DSm5KSWxoYUNvcnJu?tab=jbc2ep",
    source_document_key: "DSm5KSWxoYUNvcnJu",
    source_sheet_key: "jbc2ep",
    declared_rows: 575,
  },
  {
    provider: "feishu",
    label: "飞书 xiaolin 26-27届校招",
    url: "https://ycnynolbv7lx.feishu.cn/base/M7p6bYxFWa3GcXscQ1HcHaAWnod?table=tbl9yRzedJi2IHX3&view=vewXjLcyvq",
    source_document_key: "M7p6bYxFWa3GcXscQ1HcHaAWnod",
    source_sheet_key: "tbl9yRzedJi2IHX3",
    declared_rows: 80,
  },
  {
    provider: "wps",
    label: "WPS 求职信息汇总表",
    url: "https://www.kdocs.cn/l/cgwTrw5tEYiR",
    source_document_key: "cgwTrw5tEYiR",
    source_sheet_key: "总表",
    declared_rows: 11839,
  },
];

function sha256(value) {
  return createHash("sha256").update(value).digest("hex");
}

function sanitize(value, depth = 0) {
  if (depth > 12 || value === null || value === undefined) return value ?? null;
  if (Array.isArray(value)) return value.slice(0, 20000).map((item) => sanitize(item, depth + 1));
  if (typeof value === "string" && /^\s*[\[{]/.test(value)) {
    try { return sanitize(JSON.parse(value), depth + 1); } catch {}
  }
  if (typeof value !== "object") return value;
  const result = {};
  for (const [key, child] of Object.entries(value)) {
    if (SENSITIVE.test(key)) continue;
    result[key] = sanitize(child, depth + 1);
  }
  return result;
}

function safeShape(value) {
  const keyCounts = {};
  const numericSignals = [];
  const queue = [{ value, depth: 0 }];
  let visited = 0;
  while (queue.length && visited < 200000) {
    const current = queue.shift();
    visited += 1;
    if (Array.isArray(current.value)) {
      numericSignals.push(current.value.length);
      if (current.depth < 8) for (const child of current.value.slice(0, 20000)) {
        if (child && typeof child === "object") queue.push({ value: child, depth: current.depth + 1 });
      }
      continue;
    }
    if (!current.value || typeof current.value !== "object") continue;
    for (const [key, child] of Object.entries(current.value)) {
      if (SENSITIVE.test(key)) continue;
      if (ROW_KEYS.test(key)) {
        keyCounts[key] = (keyCounts[key] || 0) + 1;
        if (typeof child === "number") numericSignals.push(child);
        if (Array.isArray(child)) numericSignals.push(child.length);
      }
      if (child && typeof child === "object") queue.push({ value: child, depth: current.depth + 1 });
    }
  }
  const plausibleRowSignal = (signal) => Number.isInteger(signal) && signal >= 0 && signal <= 5000000;
  return {
    visited_nodes: visited,
    key_counts: keyCounts,
    numeric_signals: [...new Set(numericSignals.filter(plausibleRowSignal))].sort((a, b) => a - b).slice(-40),
  };
}

function providerResponse(provider, rawUrl) {
  const parsed = new URL(rawUrl);
  if (provider === "tencent") return ["/dop-api/get/sheet", "/dop-api/opendoc"].includes(parsed.pathname);
  if (provider === "feishu") return ["/ssr_data", "/records_and_meta", "/records"].some((suffix) => parsed.pathname.endsWith(suffix));
  return provider === "wps" && /\/api\/v3\/office\/file\/[^/]+\/open\/et$/.test(parsed.pathname);
}

function providerFor(rawUrl) {
  const host = new URL(rawUrl).hostname;
  if (host === "docs.qq.com") return "tencent";
  if (host.endsWith(".feishu.cn")) return "feishu";
  if (host === "www.kdocs.cn" || host.endsWith(".wps.cn") || host.endsWith(".wps.com")) return "wps";
  return null;
}

function targetFromPage(page, rawUrl, title) {
  const parsed = new URL(rawUrl);
  const provider = providerFor(rawUrl);
  if (!provider) return null;
  const pathParts = parsed.pathname.split("/").filter(Boolean);
  const sourceDocumentKey = provider === "tencent"
    ? (pathParts[pathParts.indexOf("sheet") + 1] || parsed.hostname)
    : provider === "feishu"
      ? (pathParts.includes("wiki")
          ? pathParts[pathParts.indexOf("wiki") + 1]
          : pathParts.includes("view")
            ? pathParts[pathParts.indexOf("view") + 1]
            : pathParts[pathParts.indexOf("base") + 1]) || parsed.hostname
      : (pathParts[pathParts.indexOf("l") + 1] || parsed.hostname);
  const sourceSheetKey = provider === "tencent"
    ? (parsed.searchParams.get("tab") || "*")
    : provider === "feishu"
      ? (parsed.searchParams.get("table")
        || (pathParts.includes("view") ? sourceDocumentKey : parsed.searchParams.get("view")) || "*")
      : "*";
  return {
    provider,
    label: title || rawUrl,
    url: rawUrl,
    source_document_key: sourceDocumentKey,
    source_sheet_key: sourceSheetKey,
    declared_rows: null,
    page,
  };
}

function socketAllowed(rawUrl) {
  const parsed = new URL(rawUrl);
  return /(?:kdocs|wps)/i.test(parsed.hostname)
    && /(?:office|collab|websocket|socket|coauthor|et)/i.test(parsed.pathname)
    && !/(?:trace|track|collect|report|monitor|passport|account|log)/i.test(parsed.pathname);
}

async function withTimeout(promise, milliseconds, code) {
  let timer;
  const timeout = new Promise((_, reject) => { timer = setTimeout(() => reject(new Error(code)), milliseconds); });
  try { return await Promise.race([promise, timeout]); } finally { clearTimeout(timer); }
}

async function readTencentBusinessTables(page, target) {
  return page.evaluate(async ({ sourceDocumentKey, sourceSheetKey }) => {
    const app = window.SpreadsheetApp;
    const workbook = app?.workbook;
    const sheet = workbook?.worksheetManager?.getSheetBySheetId?.(sourceSheetKey)
      || workbook?.activeSheet;
    if (!sheet || String(sheet.getSheetId?.() || "") !== String(sourceSheetKey)) return [];

    const dataCenter = app?.dataCenterService;
    if (!dataCenter?.getIsLoaded?.(sourceSheetKey)) {
      try { await dataCenter?.loadSheetData?.(sourceSheetKey); } catch {}
    }
    for (let attempt = 0; attempt < 40; attempt += 1) {
      const loaded = dataCenter?.getIsLoaded?.(sourceSheetKey) !== false;
      const fetching = dataCenter?.getIsFetching?.(sourceSheetKey) === true;
      const allChunks = sheet?.highWaterMark?.isAllChunkLoaded?.() === true;
      if (loaded && !fetching && allChunks) break;
      await new Promise((resolve) => setTimeout(resolve, 500));
    }

    const sanitizeUrl = (raw) => {
      try {
        const match = String(raw || "").match(/https?:\/\/[^\s"'<>]+/i);
        if (!match) return "";
        const parsed = new URL(match[0]);
        for (const key of [...parsed.searchParams.keys()]) {
          if (/(auth|token|csrf|xsrf|session|ticket|signature|secret|credential|passport|trace|track|device|account|user|share|source|channel|scene|spm|click|from_|referrer|referer|poc|uin|biz|mid|idx|sn)/i.test(key)) parsed.searchParams.delete(key);
        }
        parsed.username = "";
        parsed.password = "";
        return parsed.toString();
      } catch { return ""; }
    };
    const scalar = (value, depth = 0) => {
      if (depth > 8 || value === null || value === undefined) return "";
      if (["string", "number", "boolean"].includes(typeof value)) return String(value).trim();
      if (Array.isArray(value)) return value.slice(0, 100).map((item) => scalar(item, depth + 1)).filter(Boolean).join(" ");
      if (typeof value !== "object") return "";
      for (const key of ["text", "value", "name", "title", "label", "displayValue", "display_value", "formattedValue"]) {
        const result = scalar(value[key], depth + 1);
        if (result) return result;
      }
      return "";
    };
    const targetParts = (raw) => {
      try {
        const parsed = new URL(raw);
        const parts = parsed.pathname.split("/").filter(Boolean);
        const marker = ["sheet", "base", "wiki", "view"].map((part) => parts.indexOf(part)).find((index) => index >= 0);
        return {
          target_document_id: marker === undefined ? null : (parts[marker + 1] || null),
          target_sheet_or_table_id: parsed.searchParams.get("tab") || parsed.searchParams.get("table") || null,
          link_kind: /(?:docs\.qq\.com|feishu\.cn|kdocs\.cn)$/i.test(parsed.hostname)
            ? "supported_document" : "external_business_url",
        };
      } catch {
        return { target_document_id: null, target_sheet_or_table_id: null, link_kind: "external_business_url" };
      }
    };
    const collectLinks = (value, row, column, sourceRecordKey, linkText, output, depth = 0) => {
      if (depth > 8 || value === null || value === undefined) return;
      if (typeof value === "string") {
        const url = sanitizeUrl(value);
        if (url) output.push({
          link_text: linkText,
          link_url: url,
          ...targetParts(url),
          source_document_key: sourceDocumentKey,
          source_sheet_key: sourceSheetKey,
          original_row: row,
          original_column: column,
          source_record_key: sourceRecordKey,
        });
        return;
      }
      if (Array.isArray(value)) {
        for (const item of value.slice(0, 100)) collectLinks(item, row, column, sourceRecordKey, linkText, output, depth + 1);
        return;
      }
      if (typeof value !== "object") return;
      for (const child of Object.values(value)) collectLinks(child, row, column, sourceRecordKey, linkText, output, depth + 1);
    };
    const rows = Number(sheet.getRowCount?.() || 0);
    const columns = Number(sheet.getColCount?.() || 0);
    const records = [];
    const links = [];
    for (let rowIndex = 0; rowIndex < rows; rowIndex += 1) {
      const cells = [];
      const sourceRecordKey = `${sourceDocumentKey}:${sourceSheetKey}:r${rowIndex + 1}`;
      for (let columnIndex = 0; columnIndex < columns; columnIndex += 1) {
        const cell = sheet.getCellDataAtPosition?.(rowIndex, columnIndex);
        if (!cell) continue;
        let value = "";
        for (const reader of [
          () => cell.getFormattedValue?.(),
          () => cell.getValue?.(),
          () => cell.formattedValue,
          () => cell.value,
        ]) {
          try {
            value = scalar(reader());
            if (value) break;
          } catch {}
        }
        const cellLinks = [];
        for (const method of ["getHyperlinks", "getCellHyperlinksInfo", "getHyperlink"]) {
          try {
            collectLinks(cell[method]?.(), rowIndex + 1, columnIndex + 1, sourceRecordKey, value, cellLinks);
          } catch {}
        }
        const uniqueLinks = [...new Map(cellLinks.map((link) => [link.link_url, link])).values()];
        if (value || uniqueLinks.length) cells.push({
          column: columnIndex + 1,
          value,
          links: uniqueLinks,
        });
        links.push(...uniqueLinks);
      }
      records.push({ original_row: rowIndex + 1, source_record_key: sourceRecordKey, cells });
    }
    return [{
      source_sheet_key: String(sheet.getSheetId?.() || sourceSheetKey),
      sheet_name: String(sheet.getSheetName?.() || sourceSheetKey),
      physical_rows: rows,
      captured_rows: records.length,
      physical_columns: columns,
      all_chunks_loaded: sheet?.highWaterMark?.isAllChunkLoaded?.() === true,
      records,
      links: [...new Map(links.map((link) => [JSON.stringify([
        link.link_url, link.original_row, link.original_column,
      ]), link])).values()],
    }];
  }, { sourceDocumentKey: target.source_document_key, sourceSheetKey: target.source_sheet_key });
}

async function readFeishuBusinessTables(page) {
  return page.evaluate(() => {
    const aliases = {
      company: ["企业名称", "公司名称", "公司", "雇主", "单位", "company"],
      position: ["招聘岗位", "岗位", "职位", "jd名称", "title", "position", "post"],
      location: ["工作地点", "工作地", "城市", "地点", "地区", "location"],
      deadline: ["截止时间", "截止日期", "投递截止", "报名截止", "截止", "deadline"],
      jiebie: ["招聘对象", "面向届", "届别", "届", "年级", "grade"],
      batch: ["招聘类型", "类别", "批次", "提前批", "正式批", "阶段", "batch"],
      apply_url: ["投递方式", "投递链接", "相关链接", "网申链接", "投递", "网申", "报名", "申请", "url", "apply"],
      notice_url: ["官方公告", "招聘公告", "公告", "notice"],
      recruit_status: ["网申状态", "招聘状态", "投递状态", "岗位状态", "status"],
      requirements: ["要求", "职责", "jd", "任职", "qualification", "描述"],
      position_direction: ["招聘方向", "岗位方向", "职能方向", "业务方向", "direction"],
      education: ["学历要求", "最低学历", "学历", "学位要求", "学位", "education", "degree"],
      major: ["专业要求", "所需专业", "专业", "major"],
      experience: ["经验要求", "工作经验", "实习经验", "经验", "experience"],
      salary: ["薪资范围", "薪酬范围", "薪资", "薪酬", "工资", "年薪", "月薪", "待遇", "salary"],
      headcount: ["招聘人数", "需求人数", "计划人数", "人数", "名额", "headcount", "openings"],
    };
    const classify = (label) => {
      const text = String(label || "").trim().toLowerCase();
      if (!text) return null;
      for (const [semantic, names] of Object.entries(aliases)) {
        if (names.some((name) => text.includes(String(name).toLowerCase()))) return semantic;
      }
      return null;
    };
    const scalar = (value, depth = 0) => {
      if (depth > 8 || value === null || value === undefined) return "";
      if (["string", "number", "boolean"].includes(typeof value)) return String(value).trim();
      if (Array.isArray(value)) return value.slice(0, 100).map((item) => scalar(item, depth + 1)).filter(Boolean).join(" ");
      if (typeof value !== "object") return "";
      for (const key of ["text", "value", "name", "title", "label", "displayValue", "display_value"]) {
        if (value[key] !== undefined && value[key] !== null) {
          const result = scalar(value[key], depth + 1);
          if (result) return result;
        }
      }
      return "";
    };
    const sanitizeUrl = (raw) => {
      try {
        const parsed = new URL(String(raw));
        if (!/^https?:$/.test(parsed.protocol)) return "";
        for (const key of [...parsed.searchParams.keys()]) {
          if (/(auth|token|csrf|xsrf|session|ticket|signature|secret|credential|passport|trace|track|device|account|user|share|source|channel|scene|spm|click|from_|referrer|referer|poc|uin|biz|mid|idx|sn)/i.test(key)) parsed.searchParams.delete(key);
        }
        parsed.username = "";
        parsed.password = "";
        return parsed.toString();
      } catch { return ""; }
    };
    const targetParts = (raw) => {
      try {
        const parsed = new URL(raw);
        const parts = parsed.pathname.split("/").filter(Boolean);
        const docIndex = ["base", "wiki", "sheet", "view"].map((part) => parts.indexOf(part)).find((index) => index >= 0);
        return {
          target_document_id: docIndex === undefined ? null : (parts[docIndex + 1] || null),
          target_sheet_or_table_id: parsed.searchParams.get("table") || parsed.searchParams.get("tab") || null,
        };
      } catch { return { target_document_id: null, target_sheet_or_table_id: null }; }
    };
    const linksFrom = (value, row, column, sourceRecordKey, output, depth = 0) => {
      if (depth > 8 || value === null || value === undefined) return;
      if (Array.isArray(value)) {
        for (const item of value.slice(0, 100)) linksFrom(item, row, column, sourceRecordKey, output, depth + 1);
        return;
      }
      if (typeof value !== "object") return;
      for (const key of ["url", "href", "link", "address", "targetUrl", "target_url"]) {
        const url = sanitizeUrl(value[key]);
        if (!url) continue;
        const target = targetParts(url);
        output.push({
          link_text: scalar(value.text || value.label || value.title || value.value || ""),
          link_url: url,
          link_kind: "cell_hyperlink",
          ...target,
          original_row: row,
          original_column: column,
          source_record_key: sourceRecordKey,
        });
      }
      for (const child of Object.values(value)) linksFrom(child, row, column, sourceRecordKey, output, depth + 1);
    };
    const store = window.bitableStore
      || [...(window.bitableConnectContexts || [])][0]?.base?.bitableStore;
    const decodeExport = async (tableId) => {
      for (let attempt = 0; attempt < 5; attempt += 1) {
        try {
          const encoded = (await store?.getTableDataForServerCopy?.(tableId))?.data || "";
          if (encoded.startsWith("H4sI")) {
            const binary = atob(encoded);
            const bytes = Uint8Array.from(binary, (character) => character.charCodeAt(0));
            const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"));
            return JSON.parse(await new Response(stream).text());
          }
        } catch {}
        await new Promise((resolve) => setTimeout(resolve, 1000));
      }
      return null;
    };
    const base = store?.modelOperator?.base;
    const tables = Array.isArray(base?.tables) ? base.tables : [];
    return Promise.all(tables.map(async (table) => {
      const exported = await decodeExport(String(table?.id || ""));
      const fieldSource = Object.keys(table?.fields || {}).length ? table.fields : (exported?.fieldMap || {});
      const fieldDefs = Object.entries(fieldSource).map(([id, field], index) => ({
        field_id: String(id), field_name: String(field?.name || id), semantic: classify(field?.name || id), original_column: index + 1,
      }));
      const fieldById = new Map(fieldDefs.map((field) => [field.field_id, field]));
      const recordSource = exported?.recordMap || table?.records || {};
      const records = Object.entries(recordSource).slice(0, 200000).map(([recordId, record], rowIndex) => {
        const fields = {};
        const links = [];
        for (const [fieldId, cell] of Object.entries(record || {})) {
          const definition = fieldById.get(String(fieldId));
          const rawValue = cell && typeof cell === "object" && "value" in cell ? cell.value : cell;
          if (definition?.semantic) fields[definition.semantic] = { value: scalar(rawValue), field_name: definition.field_name };
          linksFrom(cell, rowIndex + 1, definition?.original_column || null, String(recordId), links);
        }
        const uniqueLinks = [...new Map(links.map((link) => [JSON.stringify([link.link_url, link.original_row, link.original_column]), link])).values()];
        return { original_row: rowIndex + 1, source_record_key: String(recordId), fields, links: uniqueLinks };
      });
      return {
        source_sheet_key: String(table?.id || ""),
        sheet_name: String(table?.name || table?.id || ""),
        physical_rows: Number(table?.recordsNum || exported?.recordMeta && Object.keys(exported.recordMeta).length || records.length),
        captured_rows: records.length,
        fields: fieldDefs,
        records,
      };
    }));
  });
}

async function readFeishuSharedTable(page) {
  return page.evaluate(async () => {
    const resource = performance.getEntriesByType("resource")
      .map((entry) => entry.name)
      .find((name) => name.includes("records_and_meta"));
    if (!resource) return [];
    const aliases = {
      company: /企业名称|公司名称|公司|雇主|单位|company/i,
      position: /招聘岗位|岗位|职位|title|position|post/i,
      location: /工作地点|工作地|城市|地点|地区|location/i,
      deadline: /截止时间|截止日期|投递截止|报名截止|截止|deadline/i,
      jiebie: /招聘对象|面向届|届别|届|年级|grade/i,
      batch: /招聘类型|类别|批次|提前批|正式批|阶段|batch/i,
      apply_url: /投递方式|投递链接|相关链接|网申链接|投递|网申|报名|申请|url|apply/i,
      notice_url: /官方公告|招聘公告|公告|notice/i,
      recruit_status: /网申状态|招聘状态|投递状态|岗位状态|status/i,
      requirements: /要求|职责|jd|任职|qualification|描述/i,
    };
    const semantic = (label) => Object.entries(aliases).find(([, pattern]) => pattern.test(String(label || "")))?.[0] || null;
    const scalar = (value, depth = 0) => {
      if (depth > 8 || value === null || value === undefined) return "";
      if (["string", "number", "boolean"].includes(typeof value)) return String(value).trim();
      if (Array.isArray(value)) return value.slice(0, 100).map((item) => scalar(item, depth + 1)).filter(Boolean).join(" ");
      if (typeof value !== "object") return "";
      for (const key of ["text", "value", "name", "title", "label", "displayValue", "display_value"]) {
        const result = scalar(value[key], depth + 1);
        if (result) return result;
      }
      return "";
    };
    const sanitizeUrl = (raw) => {
      try {
        const parsed = new URL(String(raw));
        if (!/^https?:$/.test(parsed.protocol)) return "";
        for (const key of [...parsed.searchParams.keys()]) {
          if (/(auth|token|csrf|xsrf|session|ticket|signature|secret|credential|passport|trace|track|device|account|user|share|source|channel|scene|spm|click|from_|referrer|referer|poc|uin|biz|mid|idx|sn)/i.test(key)) parsed.searchParams.delete(key);
        }
        parsed.username = "";
        parsed.password = "";
        return parsed.toString();
      } catch { return ""; }
    };
    const targetParts = (raw) => {
      try {
        const parsed = new URL(raw);
        const parts = parsed.pathname.split("/").filter(Boolean);
        const index = ["base", "wiki", "sheet", "view"].map((part) => parts.indexOf(part)).find((item) => item >= 0);
        return { target_document_id: index === undefined ? null : (parts[index + 1] || null), target_sheet_or_table_id: parsed.searchParams.get("table") || parsed.searchParams.get("tab") || null };
      } catch { return { target_document_id: null, target_sheet_or_table_id: null }; }
    };
    const linksFrom = (value, row, column, sourceRecordKey, output, depth = 0) => {
      if (depth > 8 || value === null || value === undefined) return;
      if (Array.isArray(value)) { for (const item of value.slice(0, 100)) linksFrom(item, row, column, sourceRecordKey, output, depth + 1); return; }
      if (typeof value !== "object") return;
      for (const key of ["url", "href", "link", "address", "targetUrl", "target_url"]) {
        const url = sanitizeUrl(value[key]);
        if (url) output.push({ link_text: scalar(value.text || value.label || value.title || value.value || ""), link_url: url, link_kind: "cell_hyperlink", ...targetParts(url), original_row: row, original_column: column, source_record_key: sourceRecordKey });
      }
      for (const child of Object.values(value)) linksFrom(child, row, column, sourceRecordKey, output, depth + 1);
    };
    const allRecords = new Map();
    let fieldMap = {};
    let total = 0;
    let tableId = "";
    for (let offset = 0; offset < 1000000; offset += 1000) {
      const url = new URL(resource);
      url.searchParams.set("offset", String(offset));
      const response = await fetch(url.toString(), { credentials: "include", cache: "no-store" });
      const body = await response.json();
      let snapshot;
      try { snapshot = JSON.parse(body?.data?.snapshot || ""); } catch { break; }
      const entity = snapshot?.viewShareEntity;
      if (!entity?.recordMap) break;
      fieldMap = fieldMap && Object.keys(fieldMap).length ? fieldMap : (snapshot.fieldMap || {});
      tableId = String(entity.tableID || tableId);
      total = Number(entity.recordsNum || total);
      for (const [recordId, record] of Object.entries(entity.recordMap)) allRecords.set(String(recordId), record);
      if (!entity.hasMore || allRecords.size >= total) break;
    }
    const fields = Object.entries(fieldMap).map(([id, field], index) => ({ field_id: String(id), field_name: String(field?.name || id), semantic: semantic(field?.name || id), original_column: index + 1 }));
    const fieldById = new Map(fields.map((field) => [field.field_id, field]));
    const records = [...allRecords.entries()].map(([recordId, record], rowIndex) => {
      const row = rowIndex + 1;
      const values = {};
      const links = [];
      for (const [fieldId, cell] of Object.entries(record || {})) {
        const definition = fieldById.get(String(fieldId));
        const rawValue = cell && typeof cell === "object" && "value" in cell ? cell.value : cell;
        if (definition?.semantic) values[definition.semantic] = { value: scalar(rawValue), field_name: definition.field_name };
        linksFrom(cell, row, definition?.original_column || null, recordId, links);
      }
      return { original_row: row, source_record_key: recordId, fields: values, links: [...new Map(links.map((link) => [JSON.stringify([link.link_url, link.original_row, link.original_column]), link])).values()] };
    });
    return [{ source_sheet_key: tableId, sheet_name: tableId, physical_rows: total || records.length, captured_rows: records.length, fields, records }];
  });
}

async function captureTarget(context, target) {
  const page = target.page || await context.newPage();
  const keepPage = Boolean(target.page);
  const session = await context.newCDPSession(page);
  await session.send("Network.enable", { maxTotalBufferSize: 200000000, maxResourceBufferSize: 100000000 });
  await session.send("Network.setCacheDisabled", { cacheDisabled: true });
  await session.send("Network.setBypassServiceWorker", { bypass: true });
  const pending = [];
  const responses = [];
  const sockets = new Map();
  session.on("Network.responseReceived", (event) => {
    if (!providerResponse(target.provider, event.response.url)) return;
    pending.push((async () => {
      const item = {
        url_path: new URL(event.response.url).pathname,
        status: event.response.status,
        mime_type: event.response.mimeType || "",
        request_id: undefined,
      };
      try {
        let body;
        for (const waitMs of [0, 120, 500]) {
          if (waitMs) await new Promise((resolve) => setTimeout(resolve, waitMs));
          try { body = await session.send("Network.getResponseBody", { requestId: event.requestId }); break; } catch {}
        }
        if (!body) throw new Error("response_body_unavailable");
        const bytes = body.base64Encoded ? Buffer.from(body.body, "base64") : Buffer.from(body.body, "utf8");
        item.bytes = bytes.length;
        let parsed;
        const bodyText = bytes.toString("utf8");
        try { parsed = JSON.parse(bodyText); } catch { parsed = null; }
        if (parsed === null && /(?:javascript|json)/i.test(item.mime_type)) {
          const open = bodyText.indexOf("(");
          const close = bodyText.lastIndexOf(")");
          if (open >= 0 && close > open) {
            try {
              parsed = JSON.parse(bodyText.slice(open + 1, close));
              if (typeof parsed === "string" && /^\s*[\[{]/.test(parsed)) parsed = JSON.parse(parsed);
            } catch { parsed = null; }
          }
        }
        if (parsed === null) {
          item.payload_sha256 = sha256(bytes);
          item.binary_head_hex = bytes.subarray(0, 16).toString("hex");
          item.json = false;
        } else {
          const safePayload = sanitize(parsed);
          const serialized = Buffer.from(JSON.stringify(safePayload));
          item.payload_sha256 = sha256(serialized);
          item.shape = safeShape(safePayload);
          item.json = true;
          item.business_json = true;
        }
      } catch (error) {
        item.error = String(error?.message || error).slice(0, 240);
      }
      responses.push(item);
    })());
  });
  session.on("Network.webSocketCreated", (event) => {
    if (target.provider !== "wps" || !socketAllowed(event.url)) return;
    const parsed = new URL(event.url);
    sockets.set(event.requestId, { host: parsed.hostname, path: parsed.pathname, frames: 0, bytes: 0, opcodes: {} });
  });
  session.on("Network.webSocketFrameReceived", (event) => {
    const socket = sockets.get(event.requestId);
    if (!socket) return;
    const payload = event.response.payloadData || "";
    socket.frames += 1;
    socket.bytes += Buffer.byteLength(payload, "utf8");
    socket.opcodes[event.response.opcode] = (socket.opcodes[event.response.opcode] || 0) + 1;
  });
  const startedAt = new Date().toISOString();
  let navigationError = null;
  try {
    if (keepPage) await page.reload({ waitUntil: "domcontentloaded", timeout: 60000 });
    else await page.goto(target.url, { waitUntil: "domcontentloaded", timeout: 60000 });
  }
  catch (error) { navigationError = String(error?.message || error).slice(0, 240); }
  await page.waitForTimeout(18000);
  if (target.provider === "feishu" && target.source_sheet_key === target.source_document_key) {
    for (let index = 0; index < 140; index += 1) {
      await page.mouse.wheel(0, 1500);
      await page.waitForTimeout(120);
    }
  }
  await Promise.allSettled(pending);
  let businessTables = [];
  if (target.provider === "tencent") {
    try { businessTables = await readTencentBusinessTables(page, target); } catch {}
  } else if (target.provider === "feishu") {
    try { businessTables = await readFeishuBusinessTables(page); } catch {}
    if (businessTables.some((table) => table.source_sheet_key === target.source_sheet_key)
      && target.source_sheet_key !== target.source_document_key) {
      businessTables = businessTables.filter((table) => table.source_sheet_key === target.source_sheet_key);
    }
    if (!businessTables.length && target.source_sheet_key === target.source_document_key) {
      try { businessTables = await readFeishuSharedTable(page); } catch {}
    }
  }
  const pageUrl = await page.url();
  const title = await page.title();
  const authRequired = /(?:login|signin|passport|oauth|sso)/i.test(pageUrl)
    || /(?:登录|登陆|sign in|log in)/i.test(title);
  const rowSignals = responses.flatMap((item) => item.shape?.numeric_signals || []);
  const physicalRowEstimate = rowSignals.length ? Math.max(...rowSignals) : null;
  const snapshot = {
    schema_version: "jobradar.cdp-business-snapshot/v1",
    captured_at: startedAt,
    provider: target.provider,
    source_document_key: target.source_document_key,
    source_sheet_key: target.source_sheet_key,
    declared_rows: target.declared_rows,
    page_url: pageUrl,
    title: authRequired ? "" : title.slice(0, 300),
    authentication_required: authRequired,
    navigation_error: navigationError,
    responses,
    websocket: [...sockets.values()],
    business_tables: businessTables,
    business_row_count: businessTables.reduce((sum, table) => sum + Number(table.captured_rows || 0), 0),
    physical_row_estimate: physicalRowEstimate,
    response_body_count: responses.filter((item) => item.bytes > 0 && item.payload_sha256).length,
    business_payload_count: responses.filter((item) => item.business_json).length,
    credential_data_persisted: false,
    payload_hash: sha256(Buffer.from(JSON.stringify({ responses, business_tables: businessTables }))),
  };
  await session.detach();
  if (!keepPage) await page.close();
  return snapshot;
}

const browser = await chromium.connectOverCDP(endpoint);
const contexts = browser.contexts();
if (contexts.length !== 1) throw new Error(`expected_one_context:${contexts.length}`);
const context = contexts[0];
await mkdir(outputRoot, { recursive: true });
const capturedAt = new Date().toISOString();
const existingPages = context.pages().filter((page) => providerFor(page.url()));
const dynamicTargets = [];
for (const page of existingPages) {
  const url = page.url();
  const title = await page.title().catch(() => "");
  const target = targetFromPage(page, url, title);
  if (target && !dynamicTargets.some((item) => item.provider === target.provider && item.url === target.url)) {
    dynamicTargets.push(target);
  }
}
const requestedTarget = requestedUrl ? targetFromPage(null, requestedUrl, requestedUrl) : null;
const targets = (requestedTarget ? [requestedTarget] : (dynamicTargets.length ? dynamicTargets : TARGETS))
  .filter((target) => !documentFilter || target.source_document_key === documentFilter);
const results = await Promise.all(targets.map(async (target) => {
  try {
    const snapshot = await captureTarget(context, target);
    const identity = `${target.source_document_key}__${target.source_sheet_key || "root"}`
      .replace(/[^A-Za-z0-9_-]+/g, "_").slice(0, 180);
    const safeName = `${target.provider}__${identity}__${capturedAt.replace(/[:.]/g, "-")}`;
    const snapshotPath = join(outputRoot, `${safeName}.json`);
    const receiptPath = join(outputRoot, `${safeName}.receipt.json`);
    await writeFile(snapshotPath, `${JSON.stringify(snapshot, null, 2)}\n`, "utf8");
    const receipt = {
      schema_version: "jobradar.cdp-capture-receipt/v1",
      provider: target.provider,
      source_document_key: target.source_document_key,
      source_sheet_key: target.source_sheet_key,
      captured_at: capturedAt,
      snapshot_path: snapshotPath,
      payload_hash: snapshot.payload_hash,
      response_body_count: snapshot.response_body_count,
      business_payload_count: snapshot.business_payload_count,
      business_table_count: snapshot.business_tables.length,
      business_row_count: snapshot.business_row_count,
      table_completeness: snapshot.business_tables.map((table) => ({
        source_sheet_key: table.source_sheet_key,
        physical_rows: table.physical_rows,
        captured_rows: table.captured_rows,
        complete: Number(table.captured_rows) === Number(table.physical_rows),
      })),
      physical_row_estimate: snapshot.physical_row_estimate,
      credential_data_persisted: false,
      status: !snapshot.authentication_required
        && (snapshot.business_tables.length
          ? snapshot.business_row_count > 0 && snapshot.business_tables.every(
            (table) => Number(table.captured_rows) === Number(table.physical_rows),
          )
          : snapshot.business_payload_count > 0)
        ? "fresh_response_captured" : "fresh_capture_blocked",
    };
    await writeFile(receiptPath, `${JSON.stringify(receipt, null, 2)}\n`, "utf8");
    return receipt;
  } catch (error) {
    return {
      provider: target.provider,
      source_document_key: target.source_document_key,
      source_sheet_key: target.source_sheet_key,
      status: "fresh_capture_failed",
      error: String(error?.message || error).slice(0, 240),
    };
  }
}));
const report = { schema_version: "jobradar.cdp-sample-report/v1", captured_at: capturedAt, endpoint: "127.0.0.1:9224", results };
await writeFile(join(outputRoot, `sample-report__${capturedAt.replace(/[:.]/g, "-")}.json`), `${JSON.stringify(report, null, 2)}\n`, "utf8");
console.log(JSON.stringify(report, null, 2));
