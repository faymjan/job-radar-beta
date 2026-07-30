const status = document.querySelector("#status");
const version = document.querySelector("#version");
const sourceTabId = Number(new URLSearchParams(location.search).get("tabId"));

function show(value) {
  status.textContent = JSON.stringify(value, null, 2);
}

async function run() {
  const extensionVersion = chrome.runtime.getManifest().version;
  version.textContent = `v${extensionVersion}`;
  if (!Number.isInteger(sourceTabId) || sourceTabId <= 0) throw new Error("invalid_source_tab_id");

  const port = chrome.runtime.connect({ name: "jobradar-sample-runner" });
  let completed = false;
  port.onDisconnect.addListener(() => {
    if (!completed) show({ status: "runner_disconnected_before_completion", version: extensionVersion });
  });
  const heartbeat = setInterval(() => {
    try { port.postMessage({ type: "heartbeat" }); } catch {}
  }, 20000);
  port.postMessage({ type: "heartbeat" });
  show({ status: "running", sourceTabId, version: extensionVersion });
  try {
    const result = await chrome.runtime.sendMessage({ type: "run_samples", tabId: sourceTabId });
    completed = true;
    show(result);
  } finally {
    clearInterval(heartbeat);
    try { port.disconnect(); } catch {}
  }
}

run().catch((error) => show({ status: "runner_failed", error: String(error?.message || error) }));
