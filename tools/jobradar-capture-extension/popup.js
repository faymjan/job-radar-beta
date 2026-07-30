let activeTabId = null;

const source = document.querySelector("#source");
const status = document.querySelector("#status");
const attach = document.querySelector("#attach");
const samples = document.querySelector("#samples");
const detach = document.querySelector("#detach");

function show(value) {
  status.textContent = JSON.stringify(value, null, 2);
}

async function currentTab() {
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  if (tabs.length !== 1) throw new Error("无法确定当前标签页");
  return tabs[0];
}

async function refresh() {
  const tab = await currentTab();
  activeTabId = tab.id;
  const host = tab.url ? new URL(tab.url).hostname : "未知来源";
  source.textContent = `当前来源：${host}`;
  show(await chrome.runtime.sendMessage({ type: "status", tabId: activeTabId }));
}

attach.addEventListener("click", async () => {
  attach.disabled = true;
  try {
    const tab = await currentTab();
    activeTabId = tab.id;
    show(await chrome.runtime.sendMessage({ type: "attach", tabId: activeTabId }));
  } catch (error) {
    show({ error: String(error?.message || error) });
  } finally {
    attach.disabled = false;
  }
});

samples.addEventListener("click", async () => {
  samples.disabled = true;
  try {
    const tab = await currentTab();
    activeTabId = tab.id;
    show(await chrome.runtime.sendMessage({ type: "launch_samples", tabId: activeTabId }));
    window.close();
  } catch (error) {
    show({ error: String(error?.message || error) });
    samples.disabled = false;
  }
});

detach.addEventListener("click", async () => {
  if (activeTabId === null) return;
  show(await chrome.runtime.sendMessage({ type: "detach", tabId: activeTabId }));
});

refresh().catch((error) => show({ error: String(error?.message || error) }));
