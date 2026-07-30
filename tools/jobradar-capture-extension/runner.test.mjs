import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const directory = new URL("./", import.meta.url);
const status = { textContent: "" };
const version = { textContent: "" };
const sentMessages = [];
const portMessages = [];
let disconnectListener;
const intervalCallbacks = [];
let timeoutCallback;

const context = vm.createContext({
  URLSearchParams,
  location: { search: "?tabId=41" },
  setInterval(callback) {
    intervalCallbacks.push(callback);
    return intervalCallbacks.length;
  },
  clearInterval() {},
  setTimeout(callback) {
    timeoutCallback = callback;
    return 9;
  },
  clearTimeout() {},
  document: {
    querySelector(selector) { return selector === "#status" ? status : version; },
  },
  chrome: {
    runtime: {
      getManifest() { return { version: "0.3.8" }; },
      connect() {
        return {
          onDisconnect: { addListener(callback) { disconnectListener = callback; } },
          postMessage(value) { portMessages.push(JSON.parse(JSON.stringify(value))); },
          disconnect() {},
        };
      },
      sendMessage(value) {
        sentMessages.push(JSON.parse(JSON.stringify(value)));
        if (value.type === "run_samples") {
          return Promise.resolve({
            completed: false,
            accepted: true,
            status: "sample_capture_started",
            runId: "sample:runner:41",
            tabId: 41,
          });
        }
        return Promise.resolve({
          run: { id: "sample:runner:41", completedAt: "2026-07-30T09:00:00Z" },
        });
      },
    },
  },
});

vm.runInContext(readFileSync(new URL("runner.js", directory), "utf8"), context, { filename: "runner.js" });
await new Promise((resolve) => setTimeout(resolve, 0));

assert.equal(version.textContent, "v0.3.8");
assert.deepEqual(sentMessages, [{ type: "run_samples", tabId: 41 }]);
assert.deepEqual(portMessages, [{ type: "heartbeat" }]);
assert.equal(intervalCallbacks.length, 2);
assert.equal(typeof intervalCallbacks[0], "function");
assert.equal(typeof intervalCallbacks[1], "function");
assert.equal(typeof disconnectListener, "function");
assert.equal(typeof timeoutCallback, "function");
await intervalCallbacks[1]();
assert.deepEqual(sentMessages, [
  { type: "run_samples", tabId: 41 },
  { type: "status", tabId: 41 },
]);
assert.match(status.textContent, /"status": "completed"/);
console.log("runner keepalive lifecycle passed");
