/**
 * JobQuest browser tracker.
 *
 * Records one slice per contiguous period a single tab holds focus, and posts batches to
 * the local dashboard. Two constraints shape the design:
 *
 *  1. MV3 service workers are killed aggressively, so all state lives in chrome.storage
 *     rather than in module variables, and an alarm revives us every minute.
 *  2. Time must not be double counted, so we only ever track the ACTIVE tab of the FOCUSED
 *     window, and we stop the clock when Chrome loses focus or the machine goes idle.
 */

const ENDPOINT = "http://127.0.0.1:8765/api/ingest/browser";
const FLUSH_SECONDS = 20;
const IDLE_SECONDS = 180;
const MIN_SLICE_SECONDS = 3;
// Reading a long page is still work, so going idle switches the slice to "passive"
// rather than stopping the clock. This caps one unbroken passive stretch, so a tab left
// open in a focused window overnight cannot invent hours. Mirrors tracking.max_passive_minutes.
const MAX_PASSIVE_SECONDS = 30 * 60;

const CURRENT = "jq_current";
const BUFFER = "jq_buffer";
const STATS = "jq_stats";
const LOCKED = "jq_locked";

chrome.runtime.onInstalled.addListener(init);
chrome.runtime.onStartup.addListener(init);

function init() {
  chrome.idle.setDetectionInterval(IDLE_SECONDS);
  chrome.alarms.create("jq_flush", { periodInMinutes: FLUSH_SECONDS / 60 });
  refocus();
}

function isoAt(ms) {
  // Local time, matching how the server stores everything.
  const d = new Date(ms);
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T` +
         `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

function nowIso() {
  return isoAt(Date.now());
}

function manifestVersion() {
  try { return chrome.runtime.getManifest().version; } catch { return null; }
}

function trackable(url) {
  return typeof url === "string" && /^https?:\/\//i.test(url);
}

/** Close the open slice (if any) and queue it for sending. */
async function closeSlice() {
  const { [CURRENT]: cur } = await chrome.storage.session.get(CURRENT);
  await chrome.storage.session.remove(CURRENT);
  if (!cur || !cur.url) return;

  const seconds = (Date.now() - cur.startedMs) / 1000;
  if (seconds < MIN_SLICE_SECONDS) return;

  let endMs = Date.now();
  if (cur.engagement === "passive") {
    // The cap applies to the whole no-input STRETCH, not to this slice. The flush alarm
    // rolls the open slice over every interval, so a per-slice cap would reset each time
    // and never fire - a focused tab would accrue all night.
    const capMs = (cur.passiveSince || cur.startedMs) + MAX_PASSIVE_SECONDS * 1000;
    if (endMs > capMs) endMs = capMs;
    if (endMs - cur.startedMs < MIN_SLICE_SECONDS * 1000) return;  // stretch already spent
  }

  const { [BUFFER]: buf = [] } = await chrome.storage.local.get(BUFFER);
  buf.push({
    url: cur.url, title: cur.title, start: cur.start, end: isoAt(endMs),
    browser: cur.browser, engagement: cur.engagement || "active",
  });
  await chrome.storage.local.set({ [BUFFER]: buf });
}

/** Start a new slice for whatever tab is focused right now. */
async function openSlice(engagement = "active", passiveSince = 0) {
  // Nobody is at a locked machine. Without this the flush alarm would re-open a slice on
  // every tick and quietly bill the whole lock screen as browsing.
  const { [LOCKED]: locked } = await chrome.storage.session.get(LOCKED);
  if (locked) return;

  if (engagement === "passive") {
    const since = passiveSince || Date.now();
    // Past the cap nobody is reading - stop the clock until real input resumes.
    if (Date.now() - since >= MAX_PASSIVE_SECONDS * 1000) return;
    passiveSince = since;
  }
  let tab;
  try {
    const [active] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
    tab = active;
  } catch { return; }

  if (!tab || !trackable(tab.url)) return;

  const win = await chrome.windows.getLastFocused().catch(() => null);
  if (win && win.focused === false) return; // Chrome is in the background

  await chrome.storage.session.set({
    [CURRENT]: {
      url: tab.url,
      title: tab.title || "",
      start: nowIso(),
      startedMs: Date.now(),
      engagement,
      passiveSince: engagement === "passive" ? passiveSince : 0,
      browser: navigator.userAgent.includes("Edg/") ? "msedge.exe" : "chrome.exe",
    },
  });
}

/** The open slice's kind and when its no-input stretch began, so a roll-over keeps both. */
async function currentKind() {
  const { [CURRENT]: cur } = await chrome.storage.session.get(CURRENT);
  if (cur && cur.engagement === "passive") {
    return { engagement: "passive", passiveSince: cur.passiveSince || cur.startedMs };
  }
  return { engagement: "active", passiveSince: 0 };
}

async function refocus(engagement = "active", passiveSince = 0) {
  await closeSlice();
  await openSlice(engagement, passiveSince);
}

chrome.tabs.onActivated.addListener(refocus);
chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (changeInfo.url || (changeInfo.status === "complete" && tab.active)) refocus();
});
chrome.windows.onFocusChanged.addListener(async (windowId) => {
  if (windowId === chrome.windows.WINDOW_ID_NONE) {
    await closeSlice();   // Chrome lost focus; the desktop watcher takes over from here
    await flush();
  } else {
    await refocus();
  }
});
chrome.idle.onStateChanged.addListener(async (state) => {
  if (state === "locked") {
    await chrome.storage.session.set({ [LOCKED]: true });
  } else {
    await chrome.storage.session.remove(LOCKED);
  }

  if (state === "active") {
    await refocus("active");
  } else if (state === "idle") {
    // Still at the machine, still on this tab - keep crediting it, but as passive time.
    await refocus("passive", Date.now());
    await flush();
  } else {
    // "locked" - nobody is there at all, and the flag above keeps it that way.
    await closeSlice();
    await flush();
  }
});

chrome.alarms.onAlarm.addListener(async (alarm) => {
  if (alarm.name !== "jq_flush") return;
  // Roll the open slice over so long sessions still report progress, then send.
  // The passive stretch's origin rides along, so the cap survives the roll-over.
  const { engagement, passiveSince } = await currentKind();
  await closeSlice();
  await openSlice(engagement, passiveSince);
  await flush();
});

async function flush() {
  const { [BUFFER]: buf = [] } = await chrome.storage.local.get(BUFFER);
  if (!buf.length) {
    // Still send an empty beat so the server knows the extension is alive and the
    // desktop watcher keeps skipping browser windows.
    await post([]);
    return;
  }
  const ok = await post(buf);
  if (ok) {
    await chrome.storage.local.set({ [BUFFER]: [] });
  } else if (buf.length > 2000) {
    // Server has been down a long while; drop the oldest so storage cannot grow forever.
    await chrome.storage.local.set({ [BUFFER]: buf.slice(-1000) });
  }
}

async function post(events) {
  try {
    const res = await fetch(ENDPOINT, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      // The version rides along so the dashboard can show which build is actually
      // loaded - "did the reload take?" should be checkable, not assumed. It is only a
      // label, so it must never be the reason a batch of real time fails to send.
      body: JSON.stringify({ events, version: manifestVersion() }),
    });
    const ok = res.ok;
    await chrome.storage.local.set({
      [STATS]: { lastAttempt: nowIso(), ok, pending: ok ? 0 : events.length },
    });
    return ok;
  } catch {
    await chrome.storage.local.set({
      [STATS]: { lastAttempt: nowIso(), ok: false, pending: events.length },
    });
    return false;
  }
}

init();
