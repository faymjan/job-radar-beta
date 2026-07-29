const sessions = new Map();

const SENSITIVE_KEY = /(?:auth|cookie|csrf|xsrf|token|session|account|user|member|tenant|trace|track|device|passport|header|nonce)/i;
const BUSINESS_KEY = /^(?:record(?:s|map)?|rows?|values?|sheets?|tables?|views?|fields?|cells?|blocks?|content|meta|pagination|page(?:size|token)?|total|company|employer|position|location|education|major|experience|salary|headcount|deadline|status|apply_url|notice_url)$/i;

function providerFor(rawUrl) {
  const host = new URL(rawUrl).hostname;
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

function bodyBytes(body, base64Encoded) {
  if (!base64Encoded) return new TextEncoder().encode(body).length;
  const clean = body.replace(/\s+/g, "");
  return Math.max(0, Math.floor(clean.length * 3 / 4) - (clean.endsWith("==") ? 2 : clean.endsWith("=") ? 1 : 0));
}

function safeShape(value) {
  const keyCounts = {};
  const arrayMax = {};
  let visited = 0;
  let rowEstimate = null;
  const queue = [value];
  while (queue.length && visited < 200000) {
    const current = queue.shift();
    visited += 1;
    if (Array.isArray(current)) {
      for (const item of current.slice(0, 20000)) {
        if (item && typeof item === "object") queue.push(item);
      }
      continue;
    }
    if (!current || typeof current !== "object") continue;
    if (Number.isFinite(current.startrow) && Number.isFinite(current.endrow)) {
      rowEstimate = Math.max(rowEstimate || 0, current.endrow - current.startrow + 1);
    }
    for (const [key, child] of Object.entries(current)) {
      if (SENSITIVE_KEY.test(key)) continue;
      if (BUSINESS_KEY.test(key)) {
        keyCounts[key] = (keyCounts[key] || 0) + 1;
        if (Array.isArray(child)) arrayMax[key] = Math.max(arrayMax[key] || 0, child.length);
      }
      if (child && typeof child === "object") queue.push(child);
    }
  }
  return { keyCounts, arrayMax, rowEstimate, visitedNodes: visited };
}

function summarizeBody(bodyResult, mimeType) {
  const summary = {
    bytes: bodyBytes(bodyResult.body, bodyResult.base64Encoded),
    base64Encoded: Boolean(bodyResult.base64Encoded),
    json: false,
  };
  if (!bodyResult.base64Encoded && /json/i.test(mimeType || "")) {
    try {
      summary.shape = safeShape(JSON.parse(bodyResult.body));
      summary.json = true;
    } catch {}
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

chrome.debugger.onEvent.addListener((source, method, params) => {
  const tabId = source.tabId;
  const session = sessions.get(tabId);
  if (!session) return;

  if (method === "Network.responseReceived" && allowedResponse(session.provider, params.response.url)) {
    const path = new URL(params.response.url).pathname;
    chrome.debugger.sendCommand(source, "Network.getResponseBody", { requestId: params.requestId })
      .then((bodyResult) => {
        session.responses.push({
          path,
          status: params.response.status,
          mimeType: params.response.mimeType || "",
          ...summarizeBody(bodyResult, params.response.mimeType),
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
    if (message.type === "status") {
      const stored = await chrome.storage.session.get(storageKey(message.tabId));
      sendResponse(stored[storageKey(message.tabId)] || { attached: false, responses: [], errors: [] });
      return;
    }
    sendResponse({ error: "unsupported_message" });
  })().catch((error) => sendResponse({ error: safeError(error) }));
  return true;
});
