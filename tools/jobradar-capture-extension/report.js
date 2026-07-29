const status = document.querySelector("#status");
const tabId = Number(new URLSearchParams(location.search).get("tabId"));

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
  document.title = `JobRadar Capture Report T${counts.tencent} F${counts.feishu} W${counts.wps}`;
}

render().catch((error) => {
  status.textContent = JSON.stringify({ error: String(error?.message || error) }, null, 2);
});
