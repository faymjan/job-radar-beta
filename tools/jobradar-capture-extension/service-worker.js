importScripts("capture-core.js");

const sessions = new Map();
const CaptureCore = globalThis.JobRadarCaptureCore;

const SAMPLE_TARGETS = [
  {
    id: "tencent_td1_986nx3",
    provider: "tencent",
    label: "腾讯 27秋招",
    url: "https://docs.qq.com/sheet/DQUNxdHRXcndkeHFK?tab=986nx3",
    declaredRows: 2166,
    sourceDocumentKey: "DQUNxdHRXcndkeHFK",
    sourceSheetKey: "986nx3",
  },
  {
    id: "feishu_xiaolin_tbl9yRzedJi2IHX3",
    provider: "feishu",
    label: "飞书 xiaolin 26-27届校招",
    url: "https://ycnynolbv7lx.feishu.cn/base/M7p6bYxFWa3GcXscQ1HcHaAWnod?table=tbl9yRzedJi2IHX3&view=vewXjLcyvq",
    declaredRows: 80,
    sourceDocumentKey: "M7p6bYxFWa3GcXscQ1HcHaAWnod",
    sourceSheetKey: "tbl9yRzedJi2IHX3",
  },
  {
    id: "wps_summary_cgwTrw5tEYiR",
    provider: "wps",
    label: "WPS 求职信息汇总表",
    url: "https://www.kdocs.cn/l/cgwTrw5tEYiR",
    declaredRows: null,
    sourceDocumentKey: "cgwTrw5tEYiR",
    sourceSheetKey: "dynamic",
  },
];

const SAMPLE_WAIT_MS = 18000;

const SENSITIVE_KEY = CaptureCore.SENSITIVE_KEY;
const BUSINESS_KEY = /^(?:record(?:s|map)?|rows?|values?|sheets?|tables?|views?|fields?|cells?|blocks?|content|meta|pagination|page(?:size|token)?|total|company|employer|position|location|education|major|experience|salary|headcount|deadline|status|apply_url|notice_url)$/i;

function providerFor(rawUrl) {
  let host;
  try {
    host = new URL(rawUrl).hostname;
  } catch {
    return null;
  }
  if (host === "docs.qq.com") return "tencent";
  if (host.endsWith(".feishu.cn")) return "feishu";
  if (host === "www.kdocs.cn" || host.endsWith(".wps.cn") || host.endsWith(".wps.com")) return "wps";
  return null;
}

function allowedResponse(provider, rawUrl) {
  const path = new URL(rawUrl).pathname;
  if (provider === "tencent") return path === "/dop-api/get/sheet";
  if (provider === "feishu") {
    return path.endsWith("/ssr_data") || path.endsWith("/records_and_meta") || path.endsWith("/records");
  }
  if (provider === "wps") return /\/api\/v3\/office\/file\/[^/]+\/open\/et$/.test(path);
  return false;
}

function allowedSocket(rawUrl) {
  const parsed = new URL(rawUrl);
  const label = `${parsed.hostname}${parsed.pathname}`;
  return /(?:kdocs|wps)/i.test(parsed.hostname)
    && /(?:office|collab|websocket|socket|coauthor|et)/i.test(label)
    && !/(?:trace|track|collect|report|monitor|passport|account|log)/i.test(label);
}

function decodeBody(bodyResult) {
  if (!bodyResult.base64Encoded) return new TextEncoder().encode(bodyResult.body);
  const binary = atob(bodyResult.body.replace(/\s+/g, ""));
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return bytes;
}

async function getResponseBodyWithRetry(source, requestId) {
  let lastError;
  for (const waitMilliseconds of [0, 120, 500]) {
    if (waitMilliseconds) await delay(waitMilliseconds);
    try {
      return await chrome.debugger.sendCommand(source, "Network.getResponseBody", { requestId });
    } catch (error) {
      lastError = error;
    }
  }
  throw lastError || new Error("response_body_unavailable");
}

async function sha256Hex(bytes) {
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

function safeShape(value) {
  const keyCounts = {};
  const arrayMax = {};
  const numericSignals = {};
  const booleanSignals = {};
  const schemaPaths = [];
  let visited = 0;
  let rowEstimate = null;
  const queue = [{ value, path: "$", depth: 0 }];
  while (queue.length && visited < 200000) {
    const item = queue.shift();
    const current = item.value;
    visited += 1;
    if (Array.isArray(current)) {
      for (const child of current.slice(0, 20000)) {
        if (child && typeof child === "object") {
          queue.push({ value: child, path: `${item.path}[]`, depth: item.depth + 1 });
        }
      }
      continue;
    }
    if (!current || typeof current !== "object") continue;
    if (Number.isFinite(current.startrow) && Number.isFinite(current.endrow)) {
      rowEstimate = Math.max(rowEstimate || 0, current.endrow - current.startrow + 1);
    }
    for (const [key, child] of Object.entries(current)) {
      if (SENSITIVE_KEY.test(key)) continue;
      const path = `${item.path}.${key}`;
      if (typeof child === "string" && /^html$/i.test(key)) {
        const htmlRows = (child.match(/<(?:tr)\b|data-row-index\s*=|data-record-id\s*=/gi) || []).length;
        if (htmlRows) rowEstimate = Math.max(rowEstimate || 0, htmlRows);
      }
      if (schemaPaths.length < 240 && item.depth < 8) {
        schemaPaths.push({
          path,
          type: Array.isArray(child) ? "array" : typeof child,
          size: Array.isArray(child) || typeof child === "string" ? child.length : undefined,
        });
      }
      if (BUSINESS_KEY.test(key)) {
        keyCounts[key] = (keyCounts[key] || 0) + 1;
        if (Array.isArray(child)) arrayMax[key] = Math.max(arrayMax[key] || 0, child.length);
      }
      if (/^(?:total|count|rowcount|row_count|recordcount|record_count|maxrow|max_row|startrow|endrow|pagesize|page_size)$/i.test(key)
          && Number.isFinite(child)) {
        const values = numericSignals[key] || [];
        if (!values.includes(child) && values.length < 20) values.push(child);
        numericSignals[key] = values;
      }
      if (/^(?:hasmore|has_more|more)$/i.test(key) && typeof child === "boolean") {
        booleanSignals[key] = child;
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
  return {
    keyCounts,
    arrayMax,
    numericSignals,
    booleanSignals,
    rowEstimate,
    schemaPaths,
    visitedNodes: visited,
  };
}

async function summarizeBody(bodyResult, mimeType, linkSource) {
  const bytes = decodeBody(bodyResult);
  const summary = {
    bytes: bytes.length,
    sha256: await sha256Hex(bytes),
    base64Encoded: Boolean(bodyResult.base64Encoded),
    json: false,
  };
  if (!bodyResult.base64Encoded && /json/i.test(mimeType || "")) {
    try {
      const parsed = JSON.parse(bodyResult.body);
      summary.shape = safeShape(parsed);
      summary.linkExtraction = CaptureCore.extractLinks(parsed, linkSource);
      summary.json = true;
    } catch {}
  }
  if (!summary.json) {
    const decodedText = new TextDecoder("utf-8", { fatal: false }).decode(bytes);
    summary.linkExtraction = CaptureCore.extractLinks({ content: decodedText }, linkSource);
    summary.binary = {
      firstBytesHex: Array.from(bytes.slice(0, 12), (byte) => byte.toString(16).padStart(2, "0")).join(""),
    };
  }
  return summary;
}

function safeError(error) {
  return String(error?.message || error || "capture_error")
    .replace(/https?:\/\/\S+/g, "[url]")
    .slice(0, 240);
}

function storageKey(tabId) {
  return `capture_${tabId}`;
}

function publicDiscoveryQueue(queueState) {
  if (!queueState) return null;
  return {
    schema_version: queueState.schema_version,
    max_depth: queueState.max_depth,
    items: queueState.items.map((item) => ({
      target_key: item.target_key,
      target_url: item.target_url,
      target_document_id: item.target_document_id,
      target_sheet_or_table_id: item.target_sheet_or_table_id,
      queue_kind: item.queue_kind,
      depth: item.depth,
      status: item.status,
      reason: item.reason,
      attempts: item.attempts,
      lineage: item.lineage.map((entry) => ({
        discovered_from_document: entry.discovered_from_document,
        discovered_from_sheet_or_table: entry.discovered_from_sheet_or_table,
        row: entry.row,
        column: entry.column,
        source_record_key: entry.source_record_key,
        link_record_key: entry.link_record_key,
        target: entry.target,
      })),
      checkpoint: {
        status: item.checkpoint.status,
        updated_at: item.checkpoint.updated_at,
        snapshot_sha256: item.checkpoint.snapshot_sha256,
        receipt: item.checkpoint.receipt,
      },
    })),
  };
}

async function publishState(session) {
  const safeState = {
    attached: session.attached,
    provider: session.provider,
    startedAt: session.startedAt,
    responses: session.responses.slice(-100),
    websocket: session.websocket,
    errors: session.errors.slice(-20),
    run: session.run || null,
    discoveryQueue: publicDiscoveryQueue(session.discoveryQueue),
    credential_data_persisted: false,
  };
  await chrome.storage.session.set({ [storageKey(session.tabId)]: safeState });
}

async function attachAndReload(tabId, tabUrl) {
  const provider = providerFor(tabUrl);
  if (!provider) throw new Error("unsupported_source_page");
  const target = { tabId };
  try {
    await chrome.debugger.attach(target, "1.3");
  } catch (error) {
    if (!String(error?.message || error).includes("already attached")) throw error;
    try {
      await chrome.debugger.sendCommand(target, "Runtime.enable");
    } catch {
      throw new Error("capture_tab_owned_by_another_debugger");
    }
  }
  const session = {
    tabId,
    provider,
    attached: true,
    startedAt: new Date().toISOString(),
    responses: [],
    websocket: { sockets: 0, frames: 0, bytes: 0, opcodes: {}, row_estimate: null, json_frames: 0 },
    socketIds: new Set(),
    errors: [],
    pendingCaptures: new Set(),
    discoveryQueue: CaptureCore.createDiscoveryQueue(3),
  };
  sessions.set(tabId, session);
  await chrome.debugger.sendCommand(target, "Network.enable", {
    maxTotalBufferSize: 200000000,
    maxResourceBufferSize: 100000000,
  });
  await chrome.debugger.sendCommand(target, "Page.enable");
  await chrome.debugger.sendCommand(target, "Runtime.enable");
  await publishState(session);
  await chrome.debugger.sendCommand(target, "Page.reload", { ignoreCache: false });
  return { attached: true, provider };
}

async function resolveCaptureTarget(requestedTabId) {
  try {
    const requested = await chrome.tabs.get(requestedTabId);
    if (providerFor(requested.url)) return { tabId: requestedTabId, url: requested.url };
  } catch {}
  const targets = await chrome.debugger.getTargets();
  const supported = targets.filter((target) => target.type === "page" && target.tabId
    && providerFor(target.url) && !target.attached);
  const priority = (target) => {
    if (/M7p6bYxFWa3GcXscQ1HcHaAWnod|shrcnSysjxPBwHaDwqnGK5btTad/.test(target.url)) return 0;
    if (providerFor(target.url) === "tencent") return 1;
    if (providerFor(target.url) === "wps") return 2;
    return 3;
  };
  supported.sort((left, right) => priority(left) - priority(right) || left.tabId - right.tabId);
  if (!supported.length) throw new Error("no_unattached_supported_source_tab");
  return { tabId: supported[0].tabId, url: supported[0].url };
}

async function publishRunFailure(tabId, error) {
  const safeState = {
    attached: false,
    provider: null,
    startedAt: new Date().toISOString(),
    responses: [],
    websocket: { sockets: 0, frames: 0, bytes: 0, opcodes: {}, row_estimate: null, json_frames: 0 },
    errors: [{ error: safeError(error) }],
    run: {
      kind: "three_provider_samples",
      status: "failed",
      passed: false,
      error: safeError(error),
      completedAt: new Date().toISOString(),
      results: [],
    },
    discoveryQueue: CaptureCore.createDiscoveryQueue(3),
    credential_data_persisted: false,
  };
  await chrome.storage.session.set({ [storageKey(tabId)]: safeState });
  await chrome.tabs.create({ url: chrome.runtime.getURL(`report.html?tabId=${tabId}`), active: true });
}

function delay(milliseconds) {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

const MAIN_WORLD_LINK_PROBE = `(() => {
  const sensitive = /(?:auth|cookie|csrf|xsrf|token|session|account|user|member|tenant|trace|track|device|passport|header|nonce|secret|credential|storage)/i;
  const urlKey = /^(?:url|uri|href|link|hyperlink|target|target_url|targetUrl|link_url|linkUrl|jump_url|jumpUrl|redirect_url|redirectUrl)$/i;
  const textKey = /^(?:text|label|title|display|display_text|displayText|link_text|linkText|name|caption)$/i;
  const rowKey = /^(?:row|row_index|rowIndex|row_number|rowNumber|startrow|ri)$/i;
  const columnKey = /^(?:column|col|column_index|columnIndex|column_number|columnNumber|ci)$/i;
  const recordKey = /^(?:source_record_key|record_key|recordKey|record_id|recordId|row_id|rowId)$/i;
  const sheetKey = /^(?:sheet_id|sheetId|table_id|tableId|view_id|viewId|sheet_key|sheetKey)$/i;
  const acceptableUrl = (value) => typeof value === "string" && value.length < 8192
    && /^(?:https?:|javascript:)/i.test(value.trim());
  const scalar = (descriptors, matcher) => {
    for (const [key, descriptor] of Object.entries(descriptors)) {
      if (!matcher.test(key) || !("value" in descriptor)) continue;
      if (["string", "number"].includes(typeof descriptor.value)) return String(descriptor.value);
    }
    return null;
  };
  const links = [];
  const push = (entry) => {
    if (links.length >= 5000 || !acceptableUrl(entry.raw_url)) return;
    links.push(entry);
  };
  for (const anchor of Array.from(document.querySelectorAll("a[href], [data-href], [data-url]")).slice(0, 20000)) {
    const cell = anchor.closest("[data-row-index], [data-row], [row], [aria-rowindex], [data-grid-row-index], [data-record-id], [data-record-key], [data-row-id], [data-cell]");
    const rawUrl = anchor.getAttribute("href") || anchor.getAttribute("data-href") || anchor.getAttribute("data-url");
    push({
      raw_url: rawUrl,
      link_text: (anchor.textContent || anchor.getAttribute("aria-label") || anchor.getAttribute("title") || "").trim(),
      original_row: cell?.getAttribute("data-row-index") || cell?.getAttribute("data-row") || cell?.getAttribute("aria-rowindex")
        || cell?.getAttribute("data-grid-row-index") || cell?.getAttribute("row") || null,
      original_column: cell?.getAttribute("data-column-index") || cell?.getAttribute("data-col") || cell?.getAttribute("aria-colindex")
        || cell?.getAttribute("data-grid-column-index") || cell?.getAttribute("column") || null,
      source_record_key: cell?.getAttribute("data-record-id") || cell?.getAttribute("data-record-key")
        || cell?.getAttribute("data-row-id") || null,
      source_sheet_key: cell?.getAttribute("data-sheet-id") || cell?.getAttribute("data-table-id")
        || cell?.getAttribute("data-view-id") || null,
      extraction_path: "main:dom",
    });
  }
  const candidates = [];
  const windowDescriptors = Object.getOwnPropertyDescriptors(window);
  for (const [name, descriptor] of Object.entries(windowDescriptors)) {
    if (candidates.length >= 40) break;
    if (sensitive.test(name) || !("value" in descriptor) || !descriptor.value || typeof descriptor.value !== "object") continue;
    if (!/(?:sheet|table|workbook|grid|record|cell|base|state|data|store)/i.test(name)) continue;
    candidates.push({ value: descriptor.value, path: "main:window." + name, depth: 0, context: {} });
  }
  const seen = new WeakSet();
  let visited = 0;
  while (candidates.length && visited < 100000) {
    const item = candidates.shift();
    const value = item.value;
    if (!value || typeof value !== "object" || seen.has(value) || item.depth > 8) continue;
    seen.add(value);
    visited += 1;
    let descriptors;
    try { descriptors = Object.getOwnPropertyDescriptors(value); } catch { continue; }
    const context = { ...item.context };
    const recordPath = item.path.match(/\.recordMap\.([^\.]+)$/);
    if (recordPath) {
      context.source_record_key = context.source_record_key || recordPath[1];
      if (item.array_index !== undefined) context.original_row = context.original_row || String(item.array_index + 1);
    }
    const fieldPath = item.path.match(/\.recordMap\.[^\.]+\.([^\.]+)$/);
    if (fieldPath) context.original_column = context.original_column || fieldPath[1];
    context.original_row = scalar(descriptors, rowKey) ?? context.original_row;
    context.original_column = scalar(descriptors, columnKey) ?? context.original_column;
    context.source_record_key = scalar(descriptors, recordKey) ?? context.source_record_key;
    context.source_sheet_key = scalar(descriptors, sheetKey) ?? context.source_sheet_key;
    const nearbyText = scalar(descriptors, textKey) || "";
    for (const [descriptorIndex, [key, descriptor]] of Object.entries(descriptors).entries()) {
      if (sensitive.test(key) || !("value" in descriptor)) continue;
      const child = descriptor.value;
      const path = item.path + "." + key;
      if (urlKey.test(key) && acceptableUrl(child)) {
        push({ raw_url: child, link_text: nearbyText, ...context, extraction_path: path });
      } else if (child && typeof child === "object") {
        const childContext = { ...context };
        const childItem = { value: child, path, depth: item.depth + 1, context: childContext };
        if (item.path.endsWith(".recordMap")) {
          childItem.record_key = key;
          childItem.array_index = descriptorIndex;
        }
        candidates.push(childItem);
      }
    }
  }
  return { links, visited_nodes: visited, roots_scanned: candidates.length };
})()`;

async function extractMainWorldLinks(session, target) {
  const evaluated = await chrome.debugger.sendCommand({ tabId: session.tabId }, "Runtime.evaluate", {
    expression: MAIN_WORLD_LINK_PROBE,
    returnByValue: true,
    awaitPromise: false,
  });
  const raw = evaluated?.result?.value || { links: [], visited_nodes: 0 };
  const source = {
    source_document_key: target.sourceDocumentKey,
    source_sheet_key: target.sourceSheetKey,
  };
  const links = (raw.links || []).map((item) => CaptureCore.normalizeLinkCandidate(item, source));
  const deduped = new Map();
  for (const link of links) {
    if (link.link_url && !deduped.has(link.link_record_key)) deduped.set(link.link_record_key, link);
  }
  return { links: [...deduped.values()], visited_nodes: raw.visited_nodes || 0 };
}

function rowCompleteness(responses, links, declaredRows, extraSignals = []) {
  const signals = [];
  for (const response of responses) {
    const shape = response.shape || {};
    if (Number.isFinite(shape.rowEstimate)) signals.push(shape.rowEstimate);
    for (const values of Object.values(shape.numericSignals || {})) {
      for (const value of values) if (Number.isFinite(value)) signals.push(value);
    }
    for (const value of Object.values(shape.arrayMax || {})) if (Number.isFinite(value)) signals.push(value);
  }
  for (const link of links) {
    const row = Number(link.original_row);
    if (Number.isFinite(row)) signals.push(row);
  }
  for (const value of extraSignals) if (Number.isFinite(value)) signals.push(value);
  const physicalRowEstimate = signals.length ? Math.max(...signals) : null;
  return {
    declared_rows: declaredRows,
    physical_row_estimate: physicalRowEstimate,
    signals: [...new Set(signals)].sort((left, right) => left - right).slice(-40),
    pagination_complete: Number.isFinite(declaredRows)
      ? Number.isFinite(physicalRowEstimate) && physicalRowEstimate >= declaredRows
      : Number.isFinite(physicalRowEstimate) && physicalRowEstimate > 0,
  };
}

async function targetPageBusinessSummary(session) {
  const evaluated = await chrome.debugger.sendCommand({ tabId: session.tabId }, "Runtime.evaluate", {
    expression: `(() => ({
      final_url: location.href,
      title: (document.title || "").trim().slice(0, 500),
      headings: Array.from(document.querySelectorAll("h1,h2,[role=heading]")).slice(0, 12)
        .map((element) => (element.textContent || "").replace(/\\s+/g, " ").trim().slice(0, 500))
        .filter(Boolean)
    }))()`,
    returnByValue: true,
  });
  const value = evaluated?.result?.value || {};
  const finalUrl = CaptureCore.sanitizeUrl(value.final_url);
  const authenticationPage = /(?:login|signin|passport|account|oauth|sso)/i.test(finalUrl || "")
    || /(?:登录|登陆|sign in|log in)/i.test(value.title || "");
  return {
    final_url: finalUrl,
    authentication_required: authenticationPage,
    title: authenticationPage ? "" : value.title || "",
    headings: authenticationPage || !Array.isArray(value.headings) ? [] : value.headings,
  };
}

async function verifyFirstLink(session, target, links) {
  const link = links.find((item) => item.link_text && item.link_url && item.original_row !== null
    && item.original_column !== null && item.source_record_key);
  if (!link) return { passed: false, reason: "no_link_with_complete_lineage" };
  const verificationTargetId = `${target.id}:link:${link.link_record_key}`;
  session.currentTarget = verificationTargetId;
  await chrome.debugger.sendCommand({ tabId: session.tabId }, "Page.navigate", { url: link.link_url });
  await delay(8000);
  await Promise.allSettled([...session.pendingCaptures]);
  const page = await targetPageBusinessSummary(session);
  const responses = session.responses.filter((item) => item.targetId === verificationTargetId);
  const verification = {
    passed: Boolean(page.final_url && (page.title || page.headings.length || responses.length)),
    link_record_key: link.link_record_key,
    link_text: link.link_text,
    source_record_key: link.source_record_key,
    original_row: link.original_row,
    original_column: link.original_column,
    requested_url: link.link_url,
    final_url: page.final_url,
    business_title: page.title,
    business_headings: page.headings,
    business_response_count: responses.length,
    authentication_required: page.authentication_required,
  };
  verification.snapshot_sha256 = await sha256Hex(new TextEncoder().encode(JSON.stringify(verification)));
  const queueItem = session.discoveryQueue.items.find((item) => item.target_url === link.link_url);
  if (queueItem) {
    queueItem.status = verification.passed ? "sample_verified" : "sample_failed";
    queueItem.checkpoint = {
      status: queueItem.status,
      updated_at: new Date().toISOString(),
      snapshot_sha256: verification.snapshot_sha256,
      receipt: `session:${storageKey(session.tabId)}:${link.link_record_key}`,
    };
  }
  return verification;
}

async function navigateForCapture(session, target) {
  session.provider = target.provider;
  session.currentTarget = target.id;
  session.currentLinkSource = {
    source_document_key: target.sourceDocumentKey,
    source_sheet_key: target.sourceSheetKey,
  };
  session.responses = [];
  session.websocket = { sockets: 0, frames: 0, bytes: 0, opcodes: {}, row_estimate: null, json_frames: 0 };
  session.websocketLinks = [];
  session.socketIds.clear();
  session.errors = [];
  session.run.current = target.id;
  session.run.status = "capturing";
  await publishState(session);
  await chrome.debugger.sendCommand({ tabId: session.tabId }, "Page.navigate", { url: target.url });
  await delay(SAMPLE_WAIT_MS);
  await Promise.allSettled([...session.pendingCaptures]);
  const responses = session.responses.filter((item) => item.targetId === target.id);
  let mainWorld = { links: [], visited_nodes: 0 };
  try {
    mainWorld = await extractMainWorldLinks(session, target);
  } catch (error) {
    session.errors.push({ path: "main_world_link_probe", error: safeError(error) });
  }
  const linksByKey = new Map();
  for (const response of responses) {
    for (const link of response.linkExtraction?.links || []) linksByKey.set(link.link_record_key, link);
  }
  for (const link of session.websocketLinks) linksByKey.set(link.link_record_key, link);
  for (const link of mainWorld.links) linksByKey.set(link.link_record_key, link);
  const links = [...linksByKey.values()];
  CaptureCore.enqueueDiscovery(session.discoveryQueue, links, {
    depth: 0,
    ancestor_document_ids: [target.sourceDocumentKey],
    captured_at: new Date().toISOString(),
  });
  const completenessSignals = Number.isFinite(session.websocket.row_estimate)
    ? [session.websocket.row_estimate] : [];
  const completeness = rowCompleteness(responses, links, target.declaredRows, completenessSignals);
  const completeLineageLinks = links.filter((item) => item.link_text && item.link_url
    && item.source_document_key && item.source_sheet_key && item.original_row !== null
    && item.original_column !== null && item.source_record_key);
  const linkGate = {
    total_links: links.length,
    complete_lineage_links: completeLineageLinks.length,
    multiple_links_in_one_cell: links.some((item, index) => links.some((other, otherIndex) => otherIndex !== index
      && other.source_record_key === item.source_record_key
      && other.original_column === item.original_column
      && other.link_record_key !== item.link_record_key)),
    passed: completeLineageLinks.length > 0,
  };
  const sourceWebsocket = { ...session.websocket };
  const targetVerification = await verifyFirstLink(session, target, links);
  const result = {
    id: target.id,
    provider: target.provider,
    label: target.label,
    declaredRows: target.declaredRows,
    responses,
    websocket: sourceWebsocket,
    mainWorld: { visited_nodes: mainWorld.visited_nodes, link_count: mainWorld.links.length },
    links,
    linkGate,
    completeness,
    targetVerification,
    errors: session.errors.slice(),
    capturedAt: new Date().toISOString(),
    responseBodyCaptured: responses.some((item) => item.bytes > 0 && item.sha256),
    passed: responses.some((item) => item.bytes > 0 && item.sha256)
      && completeness.pagination_complete && linkGate.passed && targetVerification.passed,
  };
  session.run.results.push(result);
  await publishState(session);
}

async function runSampleQueue(session) {
  session.run = {
    kind: "three_provider_samples",
    status: "running",
    startedAt: new Date().toISOString(),
    current: null,
    results: [],
  };
  for (const target of SAMPLE_TARGETS) {
    try {
      await navigateForCapture(session, target);
    } catch (error) {
      session.run.results.push({
        id: target.id,
        provider: target.provider,
        label: target.label,
        declaredRows: target.declaredRows,
        responseBodyCaptured: false,
        errors: [{ error: safeError(error) }],
        capturedAt: new Date().toISOString(),
      });
    }
  }
  session.run.current = null;
  session.run.status = session.run.results.every((item) => item.passed) ? "passed" : "failed";
  session.run.passed = session.run.status === "passed";
  session.run.completedAt = new Date().toISOString();
  await publishState(session);
  await chrome.tabs.create({ url: chrome.runtime.getURL(`report.html?tabId=${session.tabId}`), active: true });
}

chrome.debugger.onEvent.addListener((source, method, params) => {
  const tabId = source.tabId;
  const session = sessions.get(tabId);
  if (!session) return;

  const responseProvider = method === "Network.responseReceived" ? providerFor(params.response.url) : null;
  if (method === "Network.responseReceived" && responseProvider && allowedResponse(responseProvider, params.response.url)) {
    const path = new URL(params.response.url).pathname;
    const eventTargetId = session.currentTarget || null;
    const eventLinkSource = { ...(session.currentLinkSource || {}) };
    const pendingCapture = getResponseBodyWithRetry(source, params.requestId)
      .then(async (bodyResult) => {
        session.responses.push({
          provider: responseProvider,
          targetId: eventTargetId,
          path,
          status: params.response.status,
          mimeType: params.response.mimeType || "",
          ...await summarizeBody(bodyResult, params.response.mimeType, eventLinkSource),
        });
        return publishState(session);
      })
      .catch((error) => {
        session.errors.push({ path, error: safeError(error) });
        return publishState(session);
      })
      .finally(() => session.pendingCaptures.delete(pendingCapture));
    session.pendingCaptures.add(pendingCapture);
    return;
  }

  if (method === "Network.webSocketCreated" && allowedSocket(params.url)) {
    session.socketIds.add(params.requestId);
    session.websocket.sockets = session.socketIds.size;
    publishState(session);
    return;
  }

  if (method === "Network.webSocketFrameReceived" && session.socketIds.has(params.requestId)) {
    const payload = params.response.payloadData || "";
    const opcode = String(params.response.opcode);
    session.websocket.frames += 1;
    session.websocket.bytes += new TextEncoder().encode(payload).length;
    session.websocket.opcodes[opcode] = (session.websocket.opcodes[opcode] || 0) + 1;
    try {
      const decoded = params.response.opcode === 2
        ? new TextDecoder("utf-8", { fatal: false }).decode(decodeBody({ body: payload, base64Encoded: true }))
        : payload;
      let value = { content: decoded };
      try {
        value = JSON.parse(decoded);
        session.websocket.json_frames += 1;
        const frameShape = safeShape(value);
        const frameSignals = [frameShape.rowEstimate, ...Object.values(frameShape.numericSignals || {})
          .flatMap((signals) => signals)];
        const rowEstimate = frameSignals.filter((item) => Number.isFinite(item));
        if (rowEstimate.length) session.websocket.row_estimate = Math.max(
          session.websocket.row_estimate || 0, ...rowEstimate,
        );
      } catch {}
      const extraction = CaptureCore.extractLinks(value, session.currentLinkSource || {});
      const existing = new Map(session.websocketLinks.map((item) => [item.link_record_key, item]));
      for (const link of extraction.links) existing.set(link.link_record_key, link);
      session.websocketLinks = [...existing.values()];
    } catch {}
    publishState(session);
  }
});

chrome.debugger.onDetach.addListener((source) => {
  const session = sessions.get(source.tabId);
  if (!session) return;
  session.attached = false;
  session.socketIds.clear();
  publishState(session);
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  (async () => {
    if (message.type === "attach") {
      const tab = await chrome.tabs.get(message.tabId);
      sendResponse(await attachAndReload(message.tabId, tab.url));
      return;
    }
    if (message.type === "detach") {
      const session = sessions.get(message.tabId);
      if (session) {
        await chrome.debugger.detach({ tabId: message.tabId });
        session.attached = false;
        await publishState(session);
      }
      sendResponse({ detached: true });
      return;
    }
    if (message.type === "run_samples") {
      try {
        const captureTarget = await resolveCaptureTarget(message.tabId);
        let session = sessions.get(captureTarget.tabId);
        if (!session) {
          await attachAndReload(captureTarget.tabId, captureTarget.url);
          session = sessions.get(captureTarget.tabId);
        }
        await runSampleQueue(session);
        sendResponse({
          completed: true,
          passed: Boolean(session.run?.passed),
          tabId: captureTarget.tabId,
        });
      } catch (error) {
        await publishRunFailure(message.tabId, error);
        sendResponse({
          completed: true,
          passed: false,
          tabId: message.tabId,
          error: safeError(error),
        });
      }
      return;
    }
    if (message.type === "status") {
      const stored = await chrome.storage.session.get(storageKey(message.tabId));
      sendResponse(stored[storageKey(message.tabId)] || { attached: false, responses: [], errors: [] });
      return;
    }
    sendResponse({ error: "unsupported_message" });
  })().catch((error) => sendResponse({ error: safeError(error) }));
  return true;
});
