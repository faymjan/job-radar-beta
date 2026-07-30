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
          item.payload = safePayload;
          item.shape = safeShape(safePayload);
          item.json = true;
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
  await Promise.allSettled(pending);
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
    physical_row_estimate: physicalRowEstimate,
    response_body_count: responses.filter((item) => item.bytes > 0 && item.payload_sha256).length,
    business_payload_count: responses.filter((item) => item.payload !== undefined).length,
    payload_hash: sha256(Buffer.from(JSON.stringify(responses))),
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
      physical_row_estimate: snapshot.physical_row_estimate,
      status: snapshot.business_payload_count > 0 && !snapshot.authentication_required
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
