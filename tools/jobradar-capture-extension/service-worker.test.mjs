import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { webcrypto } from "node:crypto";
import { deflateSync } from "node:zlib";
import vm from "node:vm";

const directory = new URL("./", import.meta.url);
const listeners = {
  debuggerEvent: null,
  debuggerDetach: null,
  runtimeConnect: null,
  runtimeMessage: null,
};
const storageWrites = [];
const createdTabs = [];
let responseBodyAttempts = 0;

function varint(value) {
  const result = [];
  for (let current = Number(value); current > 0x7f; current = Math.floor(current / 128)) {
    result.push((current & 0x7f) | 0x80);
  }
  result.push(Number(value) & 0x7f);
  return Buffer.from(result);
}

function protobufVarint(field, value) {
  return Buffer.concat([varint(field * 8), varint(value)]);
}

function protobufBytes(field, value) {
  const buffer = Buffer.from(value);
  return Buffer.concat([varint((field * 8) + 2), varint(buffer.length), buffer]);
}

const valueReference = protobufBytes(3, protobufBytes(2, protobufVarint(1, 0)));
const tencentCell = Buffer.concat([protobufVarint(1, 42), protobufVarint(2, 6), valueReference]);
const textPoolEntry = Buffer.concat([
  protobufBytes(1, Buffer.from("腾讯投递", "utf8")),
  protobufBytes(2, Buffer.from("https://jobs.example.cn/tencent/42", "utf8")),
]);
const tencentContent = Buffer.concat([protobufBytes(5, textPoolEntry), protobufBytes(6, tencentCell)]);
const tencentRoot = protobufBytes(1, protobufBytes(5, protobufBytes(19, tencentContent)));
let responseBodyPayload = {
  data: {
    sheetId: "jbc2ep",
    initialAttributedText: {
      text: [{ block_datas: [{
        start_row_index: 0,
        end_row_index: 99,
        sheet_id: "jbc2ep",
        related_sheet: deflateSync(tencentRoot).toString("base64"),
      }] }],
    },
  },
};
const context = vm.createContext({
  Blob,
  DecompressionStream,
  Response,
  URL,
  TextEncoder,
  TextDecoder,
  crypto: webcrypto,
  atob,
  setTimeout,
  clearTimeout,
  console,
  chrome: {
    debugger: {
      onEvent: { addListener(callback) { listeners.debuggerEvent = callback; } },
      onDetach: { addListener(callback) { listeners.debuggerDetach = callback; } },
      attach() { return Promise.resolve(); },
      sendCommand(_target, method) {
        if (method === "Network.getResponseBody") {
          responseBodyAttempts += 1;
          if (responseBodyAttempts < 3) return Promise.reject(new Error("No data found for resource with given identifier"));
          return Promise.resolve({
            body: JSON.stringify(responseBodyPayload),
            base64Encoded: false,
          });
        }
        return Promise.resolve({});
      },
      getTargets() { return Promise.resolve([]); },
    },
    runtime: {
      onMessage: { addListener(callback) { listeners.runtimeMessage = callback; } },
      onConnect: { addListener(callback) { listeners.runtimeConnect = callback; } },
      getURL(path) { return `chrome-extension://jobradar/${path}`; },
      getManifest() { return { version: "0.3.8" }; },
    },
    tabs: {
      create(value) {
        createdTabs.push(JSON.parse(JSON.stringify(value)));
        return Promise.resolve(value);
      },
    },
    storage: {
      session: {
        get(key) {
          const latest = storageWrites.at(-1) || {};
          return Promise.resolve({ [key]: latest[key] });
        },
        set(value) {
          storageWrites.push(JSON.parse(JSON.stringify(value)));
          return Promise.resolve();
        },
      },
    },
  },
});
context.globalThis = context;
context.importScripts = (...paths) => {
  for (const path of paths) {
    vm.runInContext(readFileSync(new URL(path, directory), "utf8"), context, { filename: path });
  }
};

vm.runInContext(readFileSync(new URL("service-worker.js", directory), "utf8"), context, {
  filename: "service-worker.js",
});

assert.equal(typeof listeners.debuggerEvent, "function");
assert.equal(typeof listeners.debuggerDetach, "function");
assert.equal(typeof listeners.runtimeConnect, "function");
assert.equal(typeof listeners.runtimeMessage, "function");
assert.equal(typeof context.JobRadarCaptureCore.extractLinks, "function");

const manifest = JSON.parse(readFileSync(new URL("manifest.json", directory), "utf8"));
assert.equal(manifest.version, "0.3.8");
assert.deepEqual(manifest.permissions, ["activeTab", "debugger", "storage"]);
const workerSource = readFileSync(new URL("service-worker.js", directory), "utf8");
assert.match(workerSource, /runSampleQueue\(session, runId\),/);
assert.doesNotMatch(workerSource, /runSampleQueue\(session\)\.catch/);
assert.match(workerSource, /sample_capture_already_running/);
assert.match(workerSource, /ensureCaptureSession/);
assert.match(workerSource, /sample_queue_timeout_180s/);
assert.match(workerSource, /jobradar-sample-runner/);
assert.match(workerSource, /sample_capture_started/);
assert.match(workerSource, /abort_samples/);
assert.match(workerSource, /capture_target_timeout_15s/);
assert.match(workerSource, /capture_session_timeout_30s/);

const heartbeatMessages = [];
let heartbeatListener;
listeners.runtimeConnect({
  name: "jobradar-sample-runner",
  onMessage: { addListener(callback) { heartbeatListener = callback; } },
  postMessage(value) { heartbeatMessages.push(JSON.parse(JSON.stringify(value))); },
});
heartbeatListener({ type: "heartbeat" });
assert.deepEqual(heartbeatMessages, [{ type: "heartbeat_ack", runId: null, status: "idle" }]);

let launchResponse;
listeners.runtimeMessage({ type: "launch_samples", tabId: 41 }, {}, (value) => {
  launchResponse = value;
});
await new Promise((resolve) => setTimeout(resolve, 0));
assert.deepEqual(JSON.parse(JSON.stringify(launchResponse)), { launched: true, version: "0.3.8" });
assert.match(createdTabs.at(-1).url, /runner\.html\?tabId=41$/);

await vm.runInContext(
  'attachAndReload(41, "https://docs.qq.com/sheet/DQUNxdHRXcndkeHFK")',
  context,
);
const liveQueue = vm.runInContext("sessions.get(41).discoveryQueue", context);
assert.equal(typeof liveQueue.target_keys, "object");
assert.deepEqual(Object.keys(liveQueue.target_keys), []);
const ensuredSession = await vm.runInContext(
  'ensureCaptureSession(41, "https://docs.qq.com/sheet/DQUNxdHRXcndkeHFK")',
  context,
);
assert.equal(ensuredSession, liveQueue ? vm.runInContext("sessions.get(41)", context) : null);
assert.equal(vm.runInContext("activeSampleRun", context), null);
assert.equal(vm.runInContext("responseBelongsToCurrentRun(sessions.get(41), null)", context), true);
for (const runId of ["T0", "F0", "W0"]) {
  context.currentRunIdForTest = runId;
  vm.runInContext(`
    sessions.get(41).run = { id: currentRunIdForTest };
    activeSampleRun = { id: currentRunIdForTest, tabId: 41 };
  `, context);
  assert.equal(vm.runInContext(
    "responseBelongsToCurrentRun(sessions.get(41), currentRunIdForTest)",
    context,
  ), true);
}
assert.equal(vm.runInContext(
  'responseBelongsToCurrentRun(sessions.get(41), "T0")',
  context,
), false);
vm.runInContext("sessions.get(41).run = null; activeSampleRun = null", context);
vm.runInContext('activeSampleRun = { id: "sample:existing:41", tabId: 41 }', context);
let duplicateRunResponse;
listeners.runtimeMessage({ type: "run_samples", tabId: 41 }, {}, (value) => {
  duplicateRunResponse = value;
});
await new Promise((resolve) => setTimeout(resolve, 0));
assert.deepEqual(JSON.parse(JSON.stringify(duplicateRunResponse)), {
  completed: false,
  accepted: false,
  status: "sample_capture_already_running",
  runId: "sample:existing:41",
  tabId: 41,
});
vm.runInContext("activeSampleRun = null", context);

const sampleLinks = [
  context.JobRadarCaptureCore.normalizeLinkCandidate({
    raw_url: "https://jobs.example.cn/tencent/1?token=must-not-persist",
    link_text: "腾讯投递",
    original_row: 7,
    original_column: 3,
    source_record_key: "tencent-row-7",
  }, { source_document_key: "tencent-doc", source_sheet_key: "tencent-sheet" }),
  context.JobRadarCaptureCore.normalizeLinkCandidate({
    raw_url: "https://ycnynolbv7lx.feishu.cn/base/feishu-doc?table=feishu-table&authorization=blocked",
    link_text: "飞书关联表",
    original_row: 8,
    original_column: 4,
    source_record_key: "feishu-row-8",
  }, { source_document_key: "feishu-doc", source_sheet_key: "feishu-table" }),
  context.JobRadarCaptureCore.normalizeLinkCandidate({
    raw_url: "https://jobs.example.cn/wps/1?xsrf=must-not-persist",
    link_text: "WPS 投递",
    original_row: 9,
    original_column: 5,
    source_record_key: "wps-row-9",
  }, { source_document_key: "wps-doc", source_sheet_key: "wps-sheet" }),
];

context.sampleLinksForTest = sampleLinks;
await vm.runInContext(`
  CaptureCore.enqueueDiscovery(sessions.get(41).discoveryQueue, sampleLinksForTest.slice(0, 1), {
    depth: 0,
    captured_at: "2026-07-30T05:45:00+08:00"
  });
  publishState(sessions.get(41));
`, context);
await vm.runInContext(`
  CaptureCore.enqueueDiscovery(sessions.get(41).discoveryQueue, sampleLinksForTest.slice(1, 2), {
    depth: 1,
    ancestor_document_ids: ["feishu-doc"],
    captured_at: "2026-07-30T05:46:00+08:00"
  });
  publishState(sessions.get(41));
`, context);
await vm.runInContext(`
  CaptureCore.enqueueDiscovery(sessions.get(41).discoveryQueue, sampleLinksForTest.slice(2), {
    depth: 3,
    captured_at: "2026-07-30T05:47:00+08:00"
  });
  publishState(sessions.get(41));
`, context);

assert.equal(liveQueue.items.length, 3);
assert.equal(Object.keys(liveQueue.target_keys).length, 3);
assert.deepEqual([...liveQueue.items.map((item) => item.status)], ["queued", "cycle_skipped", "depth_skipped"]);
assert.deepEqual([...liveQueue.items.map((item) => item.depth)], [0, 1, 3]);

const duplicateTencentLink = context.JobRadarCaptureCore.normalizeLinkCandidate({
  raw_url: "https://jobs.example.cn/tencent/1?token=another-secret",
  link_text: "腾讯重复投递",
  original_row: 10,
  original_column: 3,
  source_record_key: "tencent-row-10",
}, { source_document_key: "tencent-doc", source_sheet_key: "tencent-sheet" });
context.duplicateTencentLinkForTest = duplicateTencentLink;
vm.runInContext(`CaptureCore.enqueueDiscovery(sessions.get(41).discoveryQueue, [duplicateTencentLinkForTest], {
  depth: 0,
  captured_at: "2026-07-30T05:48:00+08:00"
})`, context);
assert.equal(liveQueue.items.length, 3);
assert.equal(liveQueue.items[0].lineage.length, 2);

const publicQueue = vm.runInContext("publicDiscoveryQueue(sessions.get(41).discoveryQueue)", context);
assert.equal(Object.hasOwn(publicQueue, "target_keys"), false);
assert.equal(Object.hasOwn(storageWrites.at(-1).capture_41.discoveryQueue, "target_keys"), false);
assert.doesNotMatch(JSON.stringify(publicQueue), /(?:token|authorization|xsrf)=/i);
publicQueue.items[0].status = "public-view-mutation";
publicQueue.items[0].lineage[0].row = "public-view-mutation";
assert.equal(liveQueue.items[0].status, "queued");
assert.equal(liveQueue.items[0].lineage[0].row, "7");

vm.runInContext(`sessions.get(41).currentLinkSource = {
  source_document_key: "DSm5KSWxoYUNvcnJu",
  source_sheet_key: "jbc2ep"
}`, context);
listeners.debuggerEvent(
  { tabId: 41 },
  "Network.responseReceived",
  {
    requestId: "retry-body-1",
    response: {
      url: "https://docs.qq.com/dop-api/get/sheet",
      status: 200,
      mimeType: "application/json",
    },
  },
);
await new Promise((resolve) => setTimeout(resolve, 700));
const capturedAfterRetry = vm.runInContext("sessions.get(41).responses", context);
assert.equal(responseBodyAttempts, 3);
assert.equal(capturedAfterRetry.length, 1);
assert.equal(capturedAfterRetry[0].bytes > 0, true);
assert.equal(typeof capturedAfterRetry[0].sha256, "string");
assert.equal(capturedAfterRetry[0].tencentBusiness.cell_count, 1);
assert.equal(capturedAfterRetry[0].tencentBusiness.link_count, 1);
assert.equal(capturedAfterRetry[0].linkExtraction.links[0].original_row, "42");
assert.equal(capturedAfterRetry[0].linkExtraction.links[0].original_column, "6");
assert.equal(capturedAfterRetry[0].linkExtraction.links[0].source_record_key, "jbc2ep:r42");
await vm.runInContext(
  'publishRunFailure(41, new Error("sample_queue_timeout_180s"), "sample:T0:41")',
  context,
);
const timeoutState = storageWrites.at(-1).capture_41;
assert.equal(timeoutState.run.results.length, 3);
assert.deepEqual(
  [...timeoutState.run.results.map((item) => item.provider)],
  ["tencent", "feishu", "wps"],
);
assert.equal(Object.hasOwn(timeoutState.discoveryQueue, "target_keys"), false);
assert.doesNotMatch(JSON.stringify(timeoutState), /(?:token|authorization|xsrf)=/i);
assert.match(createdTabs.at(-1).url, /report\.html\?tabId=41$/);
await assert.rejects(
  vm.runInContext('withTimeout(new Promise(() => {}), 10, "bounded_timeout")', context),
  /bounded_timeout/,
);
console.log("service-worker registration and permission gates passed");
