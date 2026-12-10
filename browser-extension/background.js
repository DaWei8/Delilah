// Delilah Tabs: switches to the tab that is playing media when Delilah asks.
// Talks only to Delilah's local helper (native messaging host "com.delilah.tabs"); no network.
const HOST = "com.delilah.tabs";
let port = null;

function connect() {
  if (port) return;
  try {
    port = chrome.runtime.connectNative(HOST);   // an open native port keeps this worker alive
  } catch (e) {
    port = null;
    return;
  }
  port.onMessage.addListener(async (msg) => {
    let reply = {id: msg.id, ok: false};
    try {
      if (msg.cmd === "focus") reply = Object.assign(reply, await focusTab(msg.title || ""));
      else if (msg.cmd === "ping") reply.ok = true;
    } catch (e) {
      reply.error = String(e);
    }
    try { port.postMessage(reply); } catch (e) {}
  });
  port.onDisconnect.addListener(() => { port = null; setTimeout(connect, 5000); });
}

function norm(s) { return (s || "").toLowerCase().replace(/\s+/g, " ").trim(); }

async function focusTab(title) {
  const tabs = await chrome.tabs.query({});
  const hint = norm(title).slice(0, 40);
  // 1) the tab named after what's playing (works for paused videos too), 2) any audible tab
  let tab = hint ? tabs.find(t => norm(t.title).includes(hint)) : null;
  if (!tab) tab = tabs.find(t => t.audible);
  if (!tab) return {ok: false, error: "no matching tab"};
  await chrome.tabs.update(tab.id, {active: true});
  await chrome.windows.update(tab.windowId, {focused: true});
  return {ok: true, title: tab.title || ""};
}

chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);
chrome.alarms.create("keepalive", {periodInMinutes: 1});
chrome.alarms.onAlarm.addListener(connect);
connect();
