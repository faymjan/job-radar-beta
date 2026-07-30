import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const directory = new URL("./", import.meta.url);
const status = { textContent: "" };
const version = { textContent: "" };
const sentMessages = [];
const portMessages = [];
let disconnectListener;
let intervalCallback;

const context = vm.createContext({
  URLSearchParams,
  location: { search: "?tabId=41" },
  setInterval(callback) {
    intervalCallback = callback;
    return 7;
  },
  clearInterval() {},
  document: {
    querySelector(selector) { return selector === "#status" ? status : version; },
  },
  chrome: {
    runtime: {
      getManifest() { return { version: "0.3.5" }; },
      connect() {
        return {
          onDisconnect: { addListener(callback) { disconnectListener = callback; } },
          postMessage(value) { portMessages.push(JSON.parse(JSON.stringify(value))); },
          disconnect() {},
        };
      },
      sendMessage(value) {
        sentMessages.push(JSON.parse(JSON.stringify(value)));
        return Promise.resolve({ completed: true, passed: false, tabId: 41 });
      },
    },
  },
});

vm.runInContext(readFileSync(new URL("runner.js", directory), "utf8"), context, { filename: "runner.js" });
await new Promise((resolve) => setTimeout(resolve, 0));

assert.equal(version.textContent, "v0.3.5");
assert.deepEqual(sentMessages, [{ type: "run_samples", tabId: 41 }]);
assert.deepEqual(portMessages, [{ type: "heartbeat" }]);
assert.equal(typeof intervalCallback, "function");
assert.equal(typeof disconnectListener, "function");
assert.match(status.textContent, /"completed": true/);
console.log("runner keepalive lifecycle passed");
