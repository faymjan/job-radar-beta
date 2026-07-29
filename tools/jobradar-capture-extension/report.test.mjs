import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const directory = new URL("./", import.meta.url);
const TestURL = class extends URL {};
TestURL.createObjectURL = () => "blob:safe-report";
TestURL.revokeObjectURL = () => {};
const clickedDownloads = [];
const status = { textContent: "" };
const context = vm.createContext({
  Blob,
  TextEncoder,
  URL: TestURL,
  URLSearchParams,
  location: { search: "?tabId=41" },
  setTimeout,
  document: {
    body: { append() {} },
    querySelector() { return status; },
    createElement() {
      return {
        href: "",
        download: "",
        click() { clickedDownloads.push(this.download); },
        remove() {},
      };
    },
  },
  chrome: {
    storage: {
      session: {
        get() { return Promise.resolve({ capture_41: { credential_data_persisted: false } }); },
      },
    },
  },
});

vm.runInContext(readFileSync(new URL("report.js", directory), "utf8"), context, { filename: "report.js" });
await new Promise((resolve) => setTimeout(resolve, 0));

const blocked = vm.runInContext(`downloadSafeReport({
  credential_data_persisted: false,
  requestHeaders: { Authorization: "must-not-persist" }
})`, context);
assert.equal(blocked.downloaded, false);
assert.deepEqual([...blocked.blocked_paths], ["$.requestHeaders", "$.requestHeaders.Authorization"]);

const safe = vm.runInContext(`downloadSafeReport({
  credential_data_persisted: false,
  discoveryQueue: {
    schema_version: "jobradar.discovery-queue/v1",
    max_depth: 3,
    items: [{ target_url: "https://jobs.example.cn/apply?from=sheet" }]
  }
})`, context);
assert.equal(safe.downloaded, true);
assert.equal(safe.blocked_paths, undefined);
assert.equal(clickedDownloads.length, 2);
console.log("credential-free report gate passed");
