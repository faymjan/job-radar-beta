const status = document.querySelector("#status");
const tabId = Number(new URLSearchParams(location.search).get("tabId"));

function sensitivePaths(value) {
  const found = [];
  const sensitive = /(?:cookie|csrf|xsrf|token|authorization|requestheaders|account|user|member|tenant|trace|track|device|passport|nonce|secret|credential)/i;
  const safeKeys = new Set(["credential_data_persisted", "authentication_required"]);
  const queue = [{ value, path: "$" }];
  while (queue.length && found.length < 20) {
    const item = queue.shift();
    if (!item.value || typeof item.value !== "object") continue;
    for (const [key, child] of Object.entries(item.value)) {
      const path = `${item.path}.${key}`;
      if (sensitive.test(key) && !safeKeys.has(key)) found.push(path);
      if (child && typeof child === "object") queue.push({ value: child, path });
    }
  }
  return found;
}

function downloadSafeReport(state) {
  const blockedPaths = sensitivePaths(state);
  if (blockedPaths.length || state.credential_data_persisted !== false) {
    return { downloaded: false, blocked_paths: blockedPaths };
  }
  const payload = `${JSON.stringify(state, null, 2)}\n`;
  const blob = new Blob([payload], { type: "application/json" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = `jobradar_capture_sample_report_${new Date().toISOString().replace(/[:.]/g, "-")}.json`;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  return { downloaded: true, bytes: new TextEncoder().encode(payload).length };
}

async function render() {
  const key = `capture_${tabId}`;
  const stored = await chrome.storage.session.get(key);
  const state = stored[key] || { error: "capture_state_not_found" };
  status.textContent = JSON.stringify(state, null, 2);
  const results = state.run?.results || [];
  const counts = Object.fromEntries(["tencent", "feishu", "wps"].map((provider) => [
    provider,
    results.filter((item) => item.provider === provider && item.responseBodyCaptured).length,
  ]));
  const verdict = state.run?.passed ? "PASS" : "FAIL";
  document.title = `JobRadar Capture ${verdict} T${counts.tencent} F${counts.feishu} W${counts.wps}`;
  const download = downloadSafeReport(state);
  if (!download.downloaded) {
    document.title = "JobRadar Capture BLOCKED sensitive-report";
    status.textContent += `\n\n${JSON.stringify({ report_download: download }, null, 2)}`;
  }
}

render().catch((error) => {
  status.textContent = JSON.stringify({ error: String(error?.message || error) }, null, 2);
});
