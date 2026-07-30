const status = document.querySelector("#status");
const version = document.querySelector("#version");
const sourceTabId = Number(new URLSearchParams(location.search).get("tabId"));
const RUNNER_TIMEOUT_MS = 210000;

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
  let runId = null;
  let finished = false;
  const startedAt = Date.now();
  let pollTimer;
  let timeoutTimer;
  const cleanup = () => {
    if (completed) return;
    completed = true;
    clearInterval(pollTimer);
    clearInterval(heartbeat);
    clearTimeout(timeoutTimer);
    try { port.disconnect(); } catch {}
  };
  const poll = async () => {
    try {
      const state = await chrome.runtime.sendMessage({ type: "status", tabId: sourceTabId });
      if (state.run?.id) runId = runId || state.run.id;
      show({ status: state.run?.completedAt ? "completed" : "running", version: extensionVersion, state });
      if (state.run?.completedAt) {
        finished = true;
        cleanup();
      }
    } catch (error) {
      show({ status: "runner_status_failed", error: String(error?.message || error), version: extensionVersion });
    }
  };
  pollTimer = setInterval(poll, 5000);
  timeoutTimer = setTimeout(async () => {
    if (finished || Date.now() - startedAt < RUNNER_TIMEOUT_MS) return;
    try {
      await chrome.runtime.sendMessage({ type: "abort_samples", tabId: sourceTabId, runId });
    } catch (error) {
      show({ status: "runner_abort_failed", error: String(error?.message || error), version: extensionVersion });
    }
  }, RUNNER_TIMEOUT_MS);
  try {
    const result = await chrome.runtime.sendMessage({ type: "run_samples", tabId: sourceTabId });
    if (result?.runId) runId = result.runId;
    show({ status: result?.accepted ? "accepted" : result?.status || "rejected", version: extensionVersion, result });
    if (!result?.accepted) cleanup();
  } catch (error) {
    cleanup();
    throw error;
  }
}

run().catch((error) => show({ status: "runner_failed", error: String(error?.message || error) }));
