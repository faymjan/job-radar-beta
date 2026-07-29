const sessions = new Map();

const SAMPLE_TARGETS = [
  {
    id: "tencent_td1_986nx3",
    provider: "tencent",
    label: "腾讯 27秋招",
    url: "https://docs.qq.com/sheet/DQUNxdHRXcndkeHFK?tab=986nx3",
    declaredRows: 2166,
  },
  {
    id: "feishu_xiaolin_tbl9yRzedJi2IHX3",
    provider: "feishu",
    label: "飞书 xiaolin 26-27届校招",
    url: "https://ycnynolbv7lx.feishu.cn/base/M7p6bYxFWa3GcXscQ1HcHaAWnod?table=tbl9yRzedJi2IHX3&view=vewXjLcyvq",
    declaredRows: 80,
  },
  {
    id: "wps_summary_cgwTrw5tEYiR",
    provider: "wps",
    label: "WPS 求职信息汇总表",
    url: "https://www.kdocs.cn/l/cgwTrw5tEYiR",
    declaredRows: null,
  },
];

const SAMPLE_WAIT_MS = 18000;

const SENSITIVE_KEY = /(?:auth|cookie|csrf|xsrf|token|session|account|user|member|tenant|trace|track|device|passport|header|nonce)/i;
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

async function summarizeBody(bodyResult, mimeType) {
  const bytes = decodeBody(bodyResult);
  const summary = {
    bytes: bytes.length,
    sha256: await sha256Hex(bytes),
    base64Encoded: Boolean(bodyResult.base64Encoded),
    json: false,
  };
  if (!bodyResult.base64Encoded && /json/i.test(mimeType || "")) {
    try {
      summary.shape = safeShape(JSON.parse(bodyResult.body));
      summary.json = true;
    } catch {}
  }
  if (!summary.json) {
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

async function publishState(session) {
  const safeState = {
    attached: session.attached,
    provider: session.provider,
    startedAt: session.startedAt,
    responses: session.responses.slice(-100),
    websocket: session.websocket,
    errors: session.errors.slice(-20),
    run: session.run || null,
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
  }
  const session = {
    tabId,
    provider,
    attached: true,
    startedAt: new Date().toISOString(),
    responses: [],
    websocket: { sockets: 0, frames: 0, bytes: 0, opcodes: {} },
    socketIds: new Set(),
    errors: [],
  };
  sessions.set(tabId, session);
  await chrome.debugger.sendCommand(target, "Network.enable", {
    maxTotalBufferSize: 200000000,
    maxResourceBufferSize: 100000000,
  });
  await chrome.debugger.sendCommand(target, "Page.enable");
  await publishState(session);
  await chrome.debugger.sendCommand(target, "Page.reload", { ignoreCache: false });
  return { attached: true, provider };
}

function delay(milliseconds) {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

async function navigateForCapture(session, target) {
  session.provider = target.provider;
  session.currentTarget = target.id;
  session.responses = [];
  session.websocket = { sockets: 0, frames: 0, bytes: 0, opcodes: {} };
  session.socketIds.clear();
  session.errors = [];
  session.run.current = target.id;
  session.run.status = "capturing";
  await publishState(session);
  await chrome.debugger.sendCommand({ tabId: session.tabId }, "Page.navigate", { url: target.url });
  await delay(SAMPLE_WAIT_MS);
  const responses = session.responses.filter((item) => item.targetId === target.id);
  const result = {
    id: target.id,
    provider: target.provider,
    label: target.label,
    declaredRows: target.declaredRows,
    responses,
    websocket: { ...session.websocket },
    errors: session.errors.slice(),
    capturedAt: new Date().toISOString(),
    responseBodyCaptured: responses.some((item) => item.bytes > 0 && item.sha256),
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
  session.run.status = "complete";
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
    chrome.debugger.sendCommand(source, "Network.getResponseBody", { requestId: params.requestId })
      .then(async (bodyResult) => {
        session.responses.push({
          provider: responseProvider,
          targetId: eventTargetId,
          path,
          status: params.response.status,
          mimeType: params.response.mimeType || "",
          ...await summarizeBody(bodyResult, params.response.mimeType),
        });
        return publishState(session);
      })
      .catch((error) => {
        session.errors.push({ path, error: safeError(error) });
        return publishState(session);
      });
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
      const tab = await chrome.tabs.get(message.tabId);
      let session = sessions.get(message.tabId);
      if (!session) {
        await attachAndReload(message.tabId, tab.url);
        session = sessions.get(message.tabId);
      }
      runSampleQueue(session).catch(async (error) => {
        session.run = {
          ...(session.run || {}),
          status: "failed",
          error: safeError(error),
          completedAt: new Date().toISOString(),
        };
        await publishState(session);
      });
      sendResponse({ started: true, tabId: message.tabId });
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
