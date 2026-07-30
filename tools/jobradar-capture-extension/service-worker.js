importScripts("capture-core.js");

const sessions = new Map();
const CaptureCore = globalThis.JobRadarCaptureCore;
let activeSampleRun = null;
const SAMPLE_RUN_TIMEOUT_MS = 180000;

const SAMPLE_TARGETS = [
  {
    id: "tencent_niuma_jbc2ep",
    provider: "tencent",
    label: "腾讯 牛马国央企周更",
    url: "https://docs.qq.com/sheet/DSm5KSWxoYUNvcnJu?tab=jbc2ep",
    declaredRows: 575,
    sourceDocumentKey: "DSm5KSWxoYUNvcnJu",
    sourceSheetKey: "jbc2ep",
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
    declaredRows: 11839,
    sourceDocumentKey: "cgwTrw5tEYiR",
    sourceSheetKey: "总表",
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

function responseBelongsToCurrentRun(session, eventRunId) {
  if (sessions.get(session.tabId) !== session) return false;
  if (eventRunId === null) return true;
  return session.run?.id === eventRunId && activeSampleRun?.id === eventRunId;
}

function sampleRunIsCurrent(session, runId) {
  return sessions.get(session.tabId) === session
    && session.run?.id === runId
    && activeSampleRun?.id === runId;
}

function protobufVarint(bytes, startOffset) {
  let value = 0;
  let shift = 0;
  let offset = startOffset;
  while (offset < bytes.length && shift <= 70) {
    const byte = bytes[offset];
    offset += 1;
    value += (byte & 0x7f) * (2 ** shift);
    if (byte < 0x80) return [value, offset];
    shift += 7;
  }
  throw new Error("invalid_protobuf_varint");
}

function protobufFields(bytes) {
  if (!(bytes instanceof Uint8Array) || bytes.length > 32000000) throw new Error("protobuf_payload_too_large");
  const fields = [];
  let offset = 0;
  while (offset < bytes.length) {
    let key;
    [key, offset] = protobufVarint(bytes, offset);
    const fieldNumber = Math.floor(key / 8);
    const wireType = key & 7;
    if (!fieldNumber) throw new Error("invalid_protobuf_field");
    let value;
    if (wireType === 0) {
      [value, offset] = protobufVarint(bytes, offset);
    } else if (wireType === 1 || wireType === 5) {
      const size = wireType === 1 ? 8 : 4;
      if (offset + size > bytes.length) throw new Error("truncated_protobuf_fixed");
      value = bytes.slice(offset, offset + size);
      offset += size;
    } else if (wireType === 2) {
      let size;
      [size, offset] = protobufVarint(bytes, offset);
      if (size > 32000000 || offset + size > bytes.length) throw new Error("truncated_protobuf_bytes");
      value = bytes.slice(offset, offset + size);
      offset += size;
    } else {
      throw new Error("unsupported_protobuf_wire_type");
    }
    fields.push([fieldNumber, wireType, value]);
  }
  return fields;
}

function protobufStrings(bytes, depth = 0) {
  if (depth >= 12 || !(bytes instanceof Uint8Array) || !bytes.length) return [];
  try {
    const text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    if (!text.includes("\0")) {
      const visible = [...text].filter((character) => character >= " " || "\r\n\t".includes(character)).length;
      if (visible >= Math.max(1, Math.floor(text.length * 0.85))) {
        return [text.replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]/g, "").trim()];
      }
    }
  } catch {}
  let fields;
  try { fields = protobufFields(bytes); } catch { return []; }
  return fields.flatMap(([_, wireType, value]) => wireType === 2 ? protobufStrings(value, depth + 1) : []);
}

function protobufFirstVarint(bytes, fieldNumber) {
  try {
    return protobufFields(bytes).find(([number, wireType]) => number === fieldNumber && wireType === 0)?.[2] ?? null;
  } catch {
    return null;
  }
}

function protobufPathVarint(bytes, path) {
  let current = bytes;
  for (const fieldNumber of path.slice(0, -1)) {
    try {
      current = protobufFields(current).find(([number, wireType]) => number === fieldNumber && wireType === 2)?.[2];
    } catch { return null; }
    if (!current) return null;
  }
  return protobufFirstVarint(current, path.at(-1));
}

function tencentContentCandidates(bytes) {
  const candidates = [];
  const seen = new Set();
  const visit = (value, depth = 0) => {
    if (depth > 12 || !(value instanceof Uint8Array)) return;
    const marker = `${value.length}:${Array.from(value.slice(0, 24)).join(",")}`;
    if (seen.has(marker)) return;
    seen.add(marker);
    let fields;
    try { fields = protobufFields(value); } catch { return; }
    const textFields = fields.filter(([number, wireType]) => number === 5 && wireType === 2);
    const cellFields = fields.filter(([number, wireType, child]) => number === 6 && wireType === 2
      && protobufFirstVarint(child, 1) !== null);
    if (textFields.length && cellFields.length) candidates.push([textFields.length + cellFields.length, value]);
    for (const [_, wireType, child] of fields) if (wireType === 2) visit(child, depth + 1);
  };
  visit(bytes);
  return candidates.sort((left, right) => right[0] - left[0]).map((item) => item[1]);
}

async function inflateZlib(bytes) {
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("deflate"));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

async function decodeTencentBusiness(payload, source) {
  const blocks = [];
  const stack = [payload];
  let visited = 0;
  while (stack.length && visited < 200000 && blocks.length < 80) {
    const value = stack.pop();
    visited += 1;
    if (Array.isArray(value)) {
      stack.push(...value.slice(0, 20000));
    } else if (value && typeof value === "object") {
      const encoded = value.related_sheet || value.relatedSheet;
      if (typeof encoded === "string" && encoded.length <= 24000000) blocks.push(value);
      for (const [key, child] of Object.entries(value)) {
        if (!SENSITIVE_KEY.test(key) && child && typeof child === "object") stack.push(child);
      }
    }
  }
  const links = [];
  let decodedCells = 0;
  let minimumRow = null;
  let maximumRow = null;
  for (const block of blocks) {
    try {
      const compressed = decodeBody({ body: block.related_sheet || block.relatedSheet, base64Encoded: true });
      const raw = await inflateZlib(compressed);
      const content = tencentContentCandidates(raw)[0];
      if (!content) continue;
      const fields = protobufFields(content);
      const textPool = fields.filter(([number, wireType]) => number === 5 && wireType === 2)
        .map(([_, __, value]) => protobufStrings(value).filter(Boolean));
      const startRow = Number(block.start_row_index ?? block.startRowIndex ?? 0);
      const endRow = Number(block.end_row_index ?? block.endRowIndex ?? startRow);
      const cells = fields.filter(([number, wireType]) => number === 6 && wireType === 2);
      const rawRows = cells.map(([_, __, value]) => protobufFirstVarint(value, 1)).filter(Number.isFinite);
      const rowOffset = startRow && rawRows.length && Math.min(...rawRows) < startRow
        && Math.max(...rawRows) < Math.max(1, endRow - startRow + 1) ? startRow : 0;
      for (const [_, __, value] of cells) {
        const row = protobufFirstVarint(value, 1);
        if (!Number.isFinite(row)) continue;
        const column = protobufFirstVarint(value, 2) ?? 0;
        const index = protobufPathVarint(value, [3, 2, 1]) ?? 0;
        const absoluteRow = row + rowOffset;
        const strings = textPool[index] || [];
        const text = strings.find((item) => !/https?:\/\//i.test(item)) || "链接";
        for (const item of strings) {
          for (const match of item.match(/https?:\/\/[^\s<>"'`\\]+/gi) || []) {
            links.push(CaptureCore.normalizeLinkCandidate({
              raw_url: match,
              link_text: text,
              original_row: absoluteRow,
              original_column: column,
              source_record_key: `${source.source_sheet_key}:r${absoluteRow}`,
              extraction_path: "tencent:protobuf",
            }, source));
          }
        }
        decodedCells += 1;
        minimumRow = minimumRow === null ? absoluteRow : Math.min(minimumRow, absoluteRow);
        maximumRow = maximumRow === null ? absoluteRow : Math.max(maximumRow, absoluteRow);
      }
    } catch {}
  }
  const uniqueLinks = new Map(links.filter((item) => item.link_url).map((item) => [item.link_record_key, item]));
  return { links: [...uniqueLinks.values()], block_count: blocks.length, cell_count: decodedCells,
    minimum_row: minimumRow, maximum_row: maximumRow };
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

async function summarizeBody(bodyResult, mimeType, linkSource, provider) {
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
      if (provider === "tencent") {
        const decoded = await decodeTencentBusiness(parsed, linkSource);
        const links = new Map((summary.linkExtraction.links || []).map((item) => [item.link_record_key, item]));
        for (const link of decoded.links) links.set(link.link_record_key, link);
        summary.linkExtraction.links = [...links.values()];
        summary.tencentBusiness = {
          block_count: decoded.block_count,
          cell_count: decoded.cell_count,
          minimum_row: decoded.minimum_row,
          maximum_row: decoded.maximum_row,
          link_count: decoded.links.length,
        };
      }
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
  if (sessions.get(session.tabId) !== session) return;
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

async function ensureCaptureSession(tabId, tabUrl) {
  let session = sessions.get(tabId);
  if (session?.attached) {
    // Reuse the live debugger binding. Probing Runtime.enable here can hang
    // when Chrome has another in-flight debugger command for the same tab.
    return session;
  }
  sessions.delete(tabId);
  await attachAndReload(tabId, tabUrl);
  session = sessions.get(tabId);
  if (!session) throw new Error("capture_session_not_created");
  return session;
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

async function publishRunFailure(tabId, error, runId = null) {
  const session = sessions.get(tabId);
  const stored = await chrome.storage.session.get(storageKey(tabId));
  const persisted = stored[storageKey(tabId)] || {};
  const persistedCurrent = !runId || persisted.run?.id === runId ? persisted : {};
  const errorCode = safeError(error);
  const existingResults = new Map([...(session?.run?.results || []), ...(persistedCurrent.run?.results || [])]
    .map((item) => [item.id, item]));
  const results = SAMPLE_TARGETS.map((target) => existingResults.get(target.id) || ({
    id: target.id,
    provider: target.provider,
    label: target.label,
    declaredRows: target.declaredRows,
    responseBodyCaptured: false,
    errors: [{ error: session?.run?.current === target.id ? errorCode : `not_attempted_after_${errorCode}` }],
    capturedAt: new Date().toISOString(),
  }));
  const discoveryQueue = session?.discoveryQueue || persistedCurrent.discoveryQueue || CaptureCore.createDiscoveryQueue(3);
  if (session?.run?.id === runId) session.run.id = `aborted:${runId}`;
  if (sessions.get(tabId) === session) sessions.delete(tabId);
  const safeState = {
    attached: false,
    provider: session?.provider || persistedCurrent.provider || null,
    startedAt: session?.startedAt || persistedCurrent.startedAt || new Date().toISOString(),
    responses: (session?.responses || persistedCurrent.responses || []).slice(-100),
    websocket: session?.websocket
      || persistedCurrent.websocket
      || { sockets: 0, frames: 0, bytes: 0, opcodes: {}, row_estimate: null, json_frames: 0 },
    errors: [...(session?.errors || persistedCurrent.errors || []).slice(-19), { error: errorCode }],
    run: {
      id: runId,
      kind: "three_provider_samples",
      status: "failed",
      passed: false,
      error: errorCode,
      current: null,
      completedAt: new Date().toISOString(),
      results,
    },
    discoveryQueue: publicDiscoveryQueue(discoveryQueue),
    credential_data_persisted: false,
  };
  await chrome.storage.session.set({ [storageKey(tabId)]: safeState });
  await chrome.tabs.create({ url: chrome.runtime.getURL(`report.html?tabId=${tabId}`), active: true });
}

async function executeSampleRun(message, runId) {
  let captureTabId = message.tabId;
  try {
    await chrome.storage.session.set({ [storageKey(message.tabId)]: {
      attached: false,
      provider: null,
      startedAt: new Date().toISOString(),
      responses: [],
      errors: [],
      run: {
        id: runId,
        kind: "three_provider_samples",
        status: "starting",
        current: null,
        results: [],
      },
      discoveryQueue: publicDiscoveryQueue(CaptureCore.createDiscoveryQueue(3)),
      credential_data_persisted: false,
    } });
    const captureTarget = await withTimeout(
      resolveCaptureTarget(message.tabId),
      15000,
      "capture_target_timeout_15s",
    );
    captureTabId = captureTarget.tabId;
    if (activeSampleRun?.id === runId) activeSampleRun.tabId = captureTarget.tabId;
    await chrome.storage.session.set({ [storageKey(captureTabId)]: {
      ...(await chrome.storage.session.get(storageKey(message.tabId)))[storageKey(message.tabId)],
      provider: providerFor(captureTarget.url),
      run: {
        id: runId,
        kind: "three_provider_samples",
        status: "attaching",
        current: null,
        results: [],
      },
      credential_data_persisted: false,
    } });
    const session = await withTimeout(
      ensureCaptureSession(captureTarget.tabId, captureTarget.url),
      30000,
      "capture_session_timeout_30s",
    );
    await withTimeout(
      runSampleQueue(session, runId),
      SAMPLE_RUN_TIMEOUT_MS,
      "sample_queue_timeout_180s",
    );
  } catch (error) {
    await publishRunFailure(captureTabId, error, runId);
  } finally {
    if (activeSampleRun?.id === runId) activeSampleRun = null;
  }
}

function delay(milliseconds) {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

async function withTimeout(promise, milliseconds, errorCode) {
  let timeoutId;
  const timeout = new Promise((_, reject) => {
    timeoutId = setTimeout(() => reject(new Error(errorCode)), milliseconds);
  });
  try {
    return await Promise.race([promise, timeout]);
  } finally {
    clearTimeout(timeoutId);
  }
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

const WPS_WORKBOOK_PROBE = `(async () => {
  const app = window.WPSOpenApi?.Application;
  if (!app) return { available: false, sheets: [], links: [] };
  const workbook = await app.ActiveWorkbook;
  const worksheets = await (workbook?.Worksheets || app.Worksheets);
  const count = Math.min(50, Number(await worksheets?.Count || 0));
  const sheets = [];
  const links = [];
  const urls = (value) => String(value || "").match(/https?:\\/\\/[^\\s<>"'\\x60\\\\]+/gi) || [];
  const columnName = (number) => {
    let result = "";
    for (let value = number; value > 0; value = Math.floor((value - 1) / 26)) {
      result = String.fromCharCode(65 + ((value - 1) % 26)) + result;
    }
    return result;
  };
  const visitCells = (value, rowStart, property) => {
    const rows = Array.isArray(value) && Array.isArray(value[0]) ? value : [[value]];
    rows.slice(0, 500).forEach((row, rowOffset) => {
      row.slice(0, 80).forEach((cell, columnOffset) => {
        for (const url of urls(cell)) {
          links.push({
            raw_url: url,
            link_text: String(cell || "").replace(url, "").replace(/^[=\\s"'(,]+|["'),\\s]+$/g, "").slice(0, 500),
            original_row: rowStart + rowOffset,
            original_column: columnOffset + 1,
            source_record_key: "wps:r" + (rowStart + rowOffset),
            extraction_path: "wps_open_api:" + property,
          });
        }
      });
    });
  };
  for (let index = 1; index <= count; index += 1) {
    const sheet = await worksheets.Item(index);
    const name = String(await sheet.Name || "");
    const usedRange = await sheet.UsedRange;
    const rows = Number(await (await usedRange.Rows).Count || 0);
    const columns = Number(await (await usedRange.Columns).Count || 0);
    const startRow = Number(await usedRange.Row || 1);
    const startColumn = Number(await usedRange.Column || 1);
    sheets.push({ index, name, rows, columns, start_row: startRow, start_column: startColumn });
    if (links.length || !rows || !columns || index > 2) continue;
    const scanRows = Math.min(rows, 500);
    const scanColumns = Math.min(columns, 80);
    const address = columnName(startColumn) + startRow + ":" + columnName(startColumn + scanColumns - 1)
      + (startRow + scanRows - 1);
    try {
      const range = await sheet.Range(address);
      for (const property of ["Formula", "Value2", "Value", "Text"]) {
        try { visitCells(await range[property], startRow, property); } catch {}
        if (links.length >= 20) break;
      }
      try {
        const hyperlinks = await range.Hyperlinks;
        const hyperlinkCount = Math.min(20, Number(await hyperlinks?.Count || 0));
        for (let linkIndex = 1; linkIndex <= hyperlinkCount; linkIndex += 1) {
          const hyperlink = await hyperlinks.Item(linkIndex);
          const linkRange = await hyperlink.Range;
          const rawUrl = String(await hyperlink.Address || await hyperlink.SubAddress || "");
          if (!rawUrl) continue;
          links.push({
            raw_url: rawUrl,
            link_text: String(await hyperlink.TextToDisplay || await linkRange?.Text || "").slice(0, 500),
            original_row: Number(await linkRange?.Row || startRow),
            original_column: Number(await linkRange?.Column || startColumn),
            source_record_key: "wps:r" + Number(await linkRange?.Row || startRow),
            extraction_path: "wps_open_api:hyperlinks",
          });
        }
      } catch {}
    } catch {}
  }
  return { available: true, sheets, links: links.slice(0, 100) };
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

async function extractWpsWorkbook(session, target) {
  const evaluated = await chrome.debugger.sendCommand({ tabId: session.tabId }, "Runtime.evaluate", {
    expression: WPS_WORKBOOK_PROBE,
    returnByValue: true,
    awaitPromise: true,
  });
  const raw = evaluated?.result?.value || { available: false, sheets: [], links: [] };
  const source = {
    source_document_key: target.sourceDocumentKey,
    source_sheet_key: target.sourceSheetKey,
  };
  return {
    available: Boolean(raw.available),
    sheets: Array.isArray(raw.sheets) ? raw.sheets.slice(0, 50) : [],
    links: (raw.links || []).map((item) => CaptureCore.normalizeLinkCandidate(item, source))
      .filter((item) => item.link_url),
  };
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

async function navigateForCapture(session, target, runId) {
  if (!sampleRunIsCurrent(session, runId)) throw new Error("stale_sample_run");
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
  if (!sampleRunIsCurrent(session, runId)) throw new Error("stale_sample_run");
  await Promise.allSettled([...session.pendingCaptures]);
  const responses = session.responses.filter((item) => item.targetId === target.id);
  let mainWorld = { links: [], visited_nodes: 0 };
  try {
    mainWorld = await extractMainWorldLinks(session, target);
  } catch (error) {
    session.errors.push({ path: "main_world_link_probe", error: safeError(error) });
  }
  if (!sampleRunIsCurrent(session, runId)) throw new Error("stale_sample_run");
  let wpsWorkbook = { available: false, sheets: [], links: [] };
  if (target.provider === "wps") {
    try {
      wpsWorkbook = await withTimeout(
        extractWpsWorkbook(session, target),
        45000,
        "wps_open_api_timeout_45s",
      );
    } catch (error) {
      session.errors.push({ path: "wps_open_api_probe", error: safeError(error) });
    }
  }
  if (!sampleRunIsCurrent(session, runId)) throw new Error("stale_sample_run");
  const linksByKey = new Map();
  for (const response of responses) {
    for (const link of response.linkExtraction?.links || []) linksByKey.set(link.link_record_key, link);
  }
  for (const link of session.websocketLinks) linksByKey.set(link.link_record_key, link);
  for (const link of mainWorld.links) linksByKey.set(link.link_record_key, link);
  for (const link of wpsWorkbook.links) linksByKey.set(link.link_record_key, link);
  const links = [...linksByKey.values()];
  CaptureCore.enqueueDiscovery(session.discoveryQueue, links, {
    depth: 0,
    ancestor_document_ids: [target.sourceDocumentKey],
    captured_at: new Date().toISOString(),
  });
  const completenessSignals = Number.isFinite(session.websocket.row_estimate)
    ? [session.websocket.row_estimate] : [];
  for (const sheet of wpsWorkbook.sheets) {
    if (Number.isFinite(sheet.rows)) completenessSignals.push(sheet.rows);
  }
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
  if (!sampleRunIsCurrent(session, runId)) throw new Error("stale_sample_run");
  const result = {
    id: target.id,
    provider: target.provider,
    label: target.label,
    declaredRows: target.declaredRows,
    responses,
    websocket: sourceWebsocket,
    mainWorld: { visited_nodes: mainWorld.visited_nodes, link_count: mainWorld.links.length },
    wpsWorkbook: {
      available: wpsWorkbook.available,
      sheets: wpsWorkbook.sheets,
      link_count: wpsWorkbook.links.length,
    },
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

async function runSampleQueue(session, runId) {
  session.run = {
    id: runId,
    kind: "three_provider_samples",
    status: "running",
    startedAt: new Date().toISOString(),
    current: null,
    results: [],
  };
  for (const target of SAMPLE_TARGETS) {
    try {
      await navigateForCapture(session, target, runId);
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
  if (!sampleRunIsCurrent(session, runId)) return;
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
    const eventRunId = session.run?.id || null;
    const eventLinkSource = { ...(session.currentLinkSource || {}) };
    const pendingCapture = getResponseBodyWithRetry(source, params.requestId)
      .then(async (bodyResult) => {
        if (!responseBelongsToCurrentRun(session, eventRunId)) return null;
        session.responses.push({
          provider: responseProvider,
          targetId: eventTargetId,
          path,
          status: params.response.status,
          mimeType: params.response.mimeType || "",
          ...await summarizeBody(bodyResult, params.response.mimeType, eventLinkSource, responseProvider),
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

chrome.runtime.onConnect.addListener((port) => {
  if (port.name !== "jobradar-sample-runner") return;
  port.onMessage.addListener((message) => {
    if (message?.type !== "heartbeat") return;
    port.postMessage({
      type: "heartbeat_ack",
      runId: activeSampleRun?.id || null,
      status: activeSampleRun ? "running" : "idle",
    });
  });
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
    if (message.type === "launch_samples") {
      const runnerUrl = chrome.runtime.getURL(`runner.html?tabId=${encodeURIComponent(message.tabId)}`);
      await chrome.tabs.create({ url: runnerUrl, active: true });
      sendResponse({ launched: true, version: chrome.runtime.getManifest().version });
      return;
    }
    if (message.type === "run_samples") {
      if (activeSampleRun) {
        sendResponse({
          completed: false,
          accepted: false,
          status: "sample_capture_already_running",
          runId: activeSampleRun.id,
          tabId: activeSampleRun.tabId,
        });
        return;
      }
      const runId = `sample:${Date.now()}:${message.tabId}`;
      activeSampleRun = { id: runId, tabId: message.tabId, startedAt: new Date().toISOString() };
      void executeSampleRun(message, runId);
      sendResponse({
        completed: false,
        accepted: true,
        status: "sample_capture_started",
        runId,
        tabId: message.tabId,
      });
      return;
    }
    if (message.type === "abort_samples") {
      const stored = await chrome.storage.session.get(storageKey(message.tabId));
      const persisted = stored[storageKey(message.tabId)] || {};
      if (persisted.run?.completedAt && (!message.runId || persisted.run.id === message.runId)) {
        sendResponse({ completed: true, status: "sample_capture_already_finished", runId: persisted.run.id });
        return;
      }
      if (activeSampleRun && message.runId && activeSampleRun.id !== message.runId) {
        sendResponse({ completed: false, status: "sample_capture_already_running", runId: activeSampleRun.id });
        return;
      }
      if (activeSampleRun?.id === message.runId) activeSampleRun = null;
      await publishRunFailure(
        message.tabId,
        new Error("runner_timeout_210s"),
        message.runId || persisted.run?.id || null,
      );
      sendResponse({ completed: true, status: "sample_capture_aborted", runId: message.runId || null });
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
