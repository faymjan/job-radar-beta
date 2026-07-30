import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { webcrypto } from "node:crypto";
import vm from "node:vm";

const directory = new URL("./", import.meta.url);
const listeners = { debuggerEvent: null, debuggerDetach: null, runtimeMessage: null };
const storageWrites = [];
let responseBodyAttempts = 0;
const context = vm.createContext({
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
            body: JSON.stringify({ data: { startrow: 0, endrow: 1, rows: [{ rowIndex: 1 }] } }),
            base64Encoded: false,
          });
        }
        return Promise.resolve({});
      },
      getTargets() { return Promise.resolve([]); },
    },
    runtime: {
      onMessage: { addListener(callback) { listeners.runtimeMessage = callback; } },
    },
    storage: {
      session: {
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
assert.equal(typeof listeners.runtimeMessage, "function");
assert.equal(typeof context.JobRadarCaptureCore.extractLinks, "function");

const manifest = JSON.parse(readFileSync(new URL("manifest.json", directory), "utf8"));
assert.equal(manifest.version, "0.3.4");
assert.deepEqual(manifest.permissions, ["activeTab", "debugger", "storage"]);
const workerSource = readFileSync(new URL("service-worker.js", directory), "utf8");
assert.match(workerSource, /await runSampleQueue\(session\)/);
assert.doesNotMatch(workerSource, /runSampleQueue\(session\)\.catch/);

await vm.runInContext(
  'attachAndReload(41, "https://docs.qq.com/sheet/DQUNxdHRXcndkeHFK")',
  context,
);
const liveQueue = vm.runInContext("sessions.get(41).discoveryQueue", context);
assert.equal(typeof liveQueue.target_keys, "object");
assert.deepEqual(Object.keys(liveQueue.target_keys), []);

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
console.log("service-worker registration and permission gates passed");
