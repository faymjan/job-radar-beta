#!/usr/bin/env node

import { chromium } from "../../frontend/node_modules/playwright/index.mjs";

const endpoint = process.env.JOBRADAR_CAPTURE_CDP || "http://127.0.0.1:9224";
const sensitiveKey = /(?:auth|cookie|csrf|xsrf|token|session|account|user|member|tenant|trace|track|device|passport|header)/i;
const businessKey = /^(?:record(?:s|map)?|rows?|values?|sheets?|tables?|views?|fields?|cells?|blocks?|content|meta|pagination|page(?:size|token)?|total)$/i;

function providerFor(url) {
  const host = new URL(url).hostname;
  if (host === "docs.qq.com") return "tencent";
  if (host.endsWith(".feishu.cn")) return "feishu";
  if (host === "www.kdocs.cn" || host.endsWith(".wps.cn") || host.endsWith(".wps.com")) return "wps";
  return null;
}

function allowedResponse(provider, url) {
  const path = new URL(url).pathname;
  if (provider === "tencent") return path === "/dop-api/get/sheet";
  if (provider === "feishu") {
    return path.endsWith("/ssr_data") || path.endsWith("/records_and_meta") || path.endsWith("/records");
  }
  if (provider === "wps") return /\/api\/v3\/office\/file\/[^/]+\/open\/et$/.test(path);
  return false;
}

function safeShape(value) {
  const keyCounts = {};
  const arrayMax = {};
  const schema = [];
  let visited = 0;
  const queue = [{ value, path: "$", depth: 0 }];
  while (queue.length && visited < 200000) {
    const item = queue.shift();
    const current = item.value;
    visited += 1;
    if (Array.isArray(current)) {
      if (item.depth < 7 && schema.length < 300) {
        for (const childItem of current.slice(0, 8)) {
          if (childItem && typeof childItem === "object") continue;
          const childBuffer = typeof childItem === "string" ? Buffer.from(childItem, "utf8") : null;
          schema.push({
            path: `${item.path}[]`,
            type: typeof childItem,
            size: typeof childItem === "string" ? childItem.length : undefined,
            looksJson: typeof childItem === "string" && /^\s*[\[{]/.test(childItem),
            looksBase64: typeof childItem === "string" && childItem.length > 100 && /^[A-Za-z0-9+/=\r\n]+$/.test(childItem),
            headHex: childBuffer ? childBuffer.subarray(0, 12).toString("hex") : undefined,
          });
        }
      }
      for (const childItem of current.slice(0, 20000)) {
        if (childItem && typeof childItem === "object") {
          queue.push({ value: childItem, path: `${item.path}[]`, depth: item.depth + 1 });
        }
      }
      continue;
    }
    if (!current || typeof current !== "object") continue;
    for (const [key, child] of Object.entries(current)) {
      if (sensitiveKey.test(key)) continue;
      if (businessKey.test(key)) {
        keyCounts[key] = (keyCounts[key] || 0) + 1;
        if (Array.isArray(child)) arrayMax[key] = Math.max(arrayMax[key] || 0, child.length);
      }
      const path = `${item.path}.${key}`;
      if (item.depth < 7 && schema.length < 300) {
        const schemaItem = {
          path,
          type: Array.isArray(child) ? "array" : typeof child,
          size: Array.isArray(child) || typeof child === "string" ? child.length : undefined,
          looksJson: typeof child === "string" && /^\s*[\[{]/.test(child),
          looksBase64: typeof child === "string" && child.length > 100 && /^[A-Za-z0-9+/=\r\n]+$/.test(child),
        };
        if (schemaItem.looksBase64 && /^(?:records|content|text)$/i.test(key)) {
          const decoded = Buffer.from(child, "base64");
          schemaItem.decoded = {
            bytes: decoded.length,
            headHex: decoded.subarray(0, 16).toString("hex"),
            gzip: decoded.subarray(0, 2).equals(Buffer.from([0x1f, 0x8b])),
            zlib: decoded.length > 2 && decoded[0] === 0x78,
            utf8Json: /^\s*[\[{]/.test(decoded.toString("utf8", 0, Math.min(decoded.length, 128))),
          };
        }
        schema.push(schemaItem);
      }
      if (child && typeof child === "object") {
        queue.push({ value: child, path, depth: item.depth + 1 });
      } else if (typeof child === "string" && child.length > 1 && /^\s*[\[{]/.test(child)) {
        try {
          queue.push({ value: JSON.parse(child), path: `${path}<json>`, depth: item.depth + 1 });
        } catch {}
      }
    }
  }
  return { keyCounts, arrayMax, schema, visitedNodes: visited };
}

function safeWsCandidate(url) {
  const parsed = new URL(url);
  const label = `${parsed.hostname}${parsed.pathname}`;
  if (!/(?:kdocs|wps)/i.test(parsed.hostname)) return false;
  if (/(?:trace|track|collect|report|monitor|passport|account|log)/i.test(label)) return false;
  return /(?:office|collab|websocket|socket|coauthor|et)/i.test(label);
}

const browser = await chromium.connectOverCDP(endpoint);
const contexts = browser.contexts();
if (contexts.length !== 1) throw new Error(`expected one capture context, got ${contexts.length}`);

const pages = contexts[0].pages();
const targets = new Map();
for (const page of pages) {
  const provider = providerFor(page.url());
  if (provider && !targets.has(provider)) targets.set(provider, page);
}

const summaries = [];
for (const provider of ["tencent", "feishu", "wps"]) {
  const page = targets.get(provider);
  if (!page) {
    summaries.push({ provider, pageFound: false, responses: [], websockets: [] });
    continue;
  }
  const session = await contexts[0].newCDPSession(page);
  await session.send("Network.enable", { maxTotalBufferSize: 200000000, maxResourceBufferSize: 100000000 });
  const pending = [];
  const responses = [];
  const sockets = new Map();

  session.on("Network.responseReceived", (event) => {
    if (!allowedResponse(provider, event.response.url)) return;
    pending.push((async () => {
      const parsedUrl = new URL(event.response.url);
      const result = {
        path: parsedUrl.pathname,
        status: event.response.status,
        mimeType: event.response.mimeType || "",
      };
      try {
        const bodyResult = await session.send("Network.getResponseBody", { requestId: event.requestId });
        const bytes = bodyResult.base64Encoded
          ? Buffer.from(bodyResult.body, "base64")
          : Buffer.from(bodyResult.body, "utf8");
        result.bytes = bytes.length;
        try {
          result.shape = safeShape(JSON.parse(bytes.toString("utf8")));
          result.json = true;
        } catch {
          result.json = false;
          result.binary = {
            headHex: bytes.subarray(0, 16).toString("hex"),
            zip: bytes.subarray(0, 4).equals(Buffer.from([0x50, 0x4b, 0x03, 0x04])),
            gzip: bytes.subarray(0, 2).equals(Buffer.from([0x1f, 0x8b])),
          };
        }
      } catch (error) {
        result.error = String(error?.message || error).slice(0, 240);
      }
      responses.push(result);
    })());
  });

  if (provider === "wps") {
    session.on("Network.webSocketCreated", (event) => {
      if (!safeWsCandidate(event.url)) return;
      const parsedUrl = new URL(event.url);
      sockets.set(event.requestId, {
        host: parsedUrl.hostname,
        path: parsedUrl.pathname,
        frames: 0,
        bytes: 0,
        opcodes: {},
        frameFormats: [],
      });
    });
    session.on("Network.webSocketFrameReceived", (event) => {
      const socket = sockets.get(event.requestId);
      if (!socket) return;
      const payload = event.response.payloadData || "";
      socket.frames += 1;
      socket.bytes += Buffer.byteLength(payload, "utf8");
      socket.opcodes[event.response.opcode] = (socket.opcodes[event.response.opcode] || 0) + 1;
      if (socket.frameFormats.length < 12) {
        const decoded = event.response.opcode === 2 ? Buffer.from(payload, "base64") : Buffer.from(payload, "utf8");
        socket.frameFormats.push({
          opcode: event.response.opcode,
          wireChars: payload.length,
          decodedBytes: decoded.length,
          headHex: decoded.subarray(0, 12).toString("hex"),
        });
      }
    });
  }

  try {
    await page.reload({ waitUntil: "domcontentloaded", timeout: 60000 });
  } catch (error) {
    responses.push({ reloadError: String(error?.message || error).slice(0, 240) });
  }
  await page.waitForTimeout(12000);
  await Promise.allSettled(pending);
  summaries.push({
    provider,
    pageFound: true,
    responses,
    websockets: [...sockets.values()],
  });
  await session.detach();
}

console.log(JSON.stringify({ connected: true, summaries }, null, 2));
process.exit(0);
