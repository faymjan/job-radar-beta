import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { webcrypto } from "node:crypto";
import vm from "node:vm";

const directory = new URL("./", import.meta.url);
const listeners = { debuggerEvent: null, debuggerDetach: null, runtimeMessage: null };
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
      getTargets() { return Promise.resolve([]); },
    },
    runtime: {
      onMessage: { addListener(callback) { listeners.runtimeMessage = callback; } },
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
assert.equal(manifest.version, "0.3.3");
assert.deepEqual(manifest.permissions, ["activeTab", "debugger", "storage"]);
const workerSource = readFileSync(new URL("service-worker.js", directory), "utf8");
assert.match(workerSource, /await runSampleQueue\(session\)/);
assert.doesNotMatch(workerSource, /runSampleQueue\(session\)\.catch/);
console.log("service-worker registration and permission gates passed");
