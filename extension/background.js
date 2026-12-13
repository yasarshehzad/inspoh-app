"use strict";

const API = "http://127.0.0.1:3434";
const ALARM = "inspoh-x-sync";
const LOCAL_PATTERNS = ["http://127.0.0.1:3434/*", "http://localhost:3434/*"];
const X_PATTERNS = ["https://x.com/*", "https://www.x.com/*"];
const WATCHDOG = "inspoh-x-watchdog";
const STARTUP_CHECK = "inspoh-x-startup";
const DAILY_MINUTES = 24 * 60;
// A daily check is skipped when a successful check finished within this window.
const DUE_MS = 20 * 60 * 60 * 1000;
const STALL_MS = 3 * 60 * 1000;
let startingRun = null;
let activeRun = null;
let lastProgressPost = 0;

function errorCode(status, payload) {
  if (status === 401) return "AUTH_REQUIRED";
  const message = String(payload && payload.error || "").toLowerCase();
  if (message.includes("rate")) return "RATE_LIMITED";
  if (message.includes("backend") || status === 503) return "BACKEND";
  return "NETWORK";
}

async function api(path, token, body) {
  const headers = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (token) headers.Authorization = "Bearer " + token;
  let response;
  try {
    response = await fetch(API + path, {
      method: "POST",
      headers,
      body: body === undefined ? "{}" : JSON.stringify(body),
      credentials: "omit",
      cache: "no-store",
      referrerPolicy: "no-referrer",
      signal: AbortSignal.timeout(90000)
    });
  } catch {
    throw Object.assign(new Error("Chrome could not reach the local Inspoh app."), { code: "NETWORK" });
  }
  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = {};
  }
  if (!response.ok) {
    throw Object.assign(new Error(payload.error || "The local Inspoh request failed."), {
      code: errorCode(response.status, payload),
      status: response.status
    });
  }
  return payload;
}

async function stored() {
  return chrome.storage.local.get({ token: "", knownIds: [], lastFullSuccessAt: null, lastSyncAt: null, automaticPaused: false, metadataVersion: 0, historyCheckpoint: null });
}

async function ensureAlarm() {
  await chrome.alarms.create(WATCHDOG, { periodInMinutes: 1 });
  const alarm = await chrome.alarms.get(ALARM);
  // Older versions checked every 30 minutes; replace that schedule with a daily one.
  if (!alarm || alarm.periodInMinutes !== DAILY_MINUTES) {
    await chrome.alarms.create(ALARM, { delayInMinutes: 10, periodInMinutes: DAILY_MINUTES });
  }
}

async function dueForCheck() {
  const settings = await stored();
  const last = Date.parse(settings.lastSyncAt || "") || 0;
  return Date.now() - last > DUE_MS;
}

async function scheduledCheck() {
  if (await dueForCheck()) return startSync("recent", true);
  return { ok: true, message: "Checked recently; skipping." };
}

async function loadRun() {
  if (activeRun) return activeRun;
  const value = await chrome.storage.session.get({ activeRun: null });
  activeRun = value.activeRun;
  return activeRun;
}

async function saveRun(run) {
  activeRun = run;
  await chrome.storage.session.set({ activeRun: run });
}

async function notifyLocal(message) {
  const tabs = await chrome.tabs.query({ url: LOCAL_PATTERNS });
  await Promise.all(tabs.map((tab) => chrome.tabs.sendMessage(tab.id, message).catch(() => null)));
}

async function postIntent(run, phase, error) {
  const settings = await stored();
  if (!settings.token) return null;
  const status = await api("/api/x/sync/intent", settings.token, {
      phase,
      mode: run && run.mode,
      counts: run && run.counts,
      errorCode: error,
      complete: run && run.complete, reason: run && run.reason, orderedIds: run && run.orderedIds, pages: run && run.pages, viewport: run && run.viewport, scope: run && run.scope
    });
    await notifyLocal({ type: "SYNC_MESSAGE", status: phase === "success" ? "SYNC_DONE" : phase === "error" ? "SYNC_ERROR" : "SYNC_PROGRESS", message: "" });
  return status;
}

async function closeOwnedTab(run) {
  if (run && run.createdTabId) await chrome.tabs.remove(run.createdTabId).catch(() => null);
}

function expired(run) {
  return Date.now() - (run.lastProgressAt || Date.parse(run.startedAt) || 0) > STALL_MS
    || Date.now() - Date.parse(run.startedAt) > 35 * 60 * 1000;
}

async function finishError(run, code) {
  if (run) { await chrome.storage.local.set({historyCheckpoint:{...run,interrupted:true}}); await postIntent(run, "error", code).catch(() => null); }
  await closeOwnedTab(run);
  await chrome.storage.local.set({ automaticPaused: true });
  await chrome.storage.session.remove("activeRun");
  activeRun = null;
  await notifyLocal({ type: "SYNC_MESSAGE", status: "SYNC_ERROR", message: "The X sync stopped. Saved progress remains. Open X bookmarks, then choose Sync now to retry." });
}

async function recoverRun() {
  const run = await loadRun();
  if (run && expired(run)) await finishError(run, "INTERRUPTED");
}

function captureSender(run, sender) {
  return run && sender.tab && sender.tab.id === run.tabId
    && /^https:\/\/(?:www\.)?x\.com\/i\/(?:bookmarks|history)(?:[/?#]|$)/.test(sender.tab.url || "");
}

async function waitForTab(tabId, timeout = 20000) {
  const current = await chrome.tabs.get(tabId);
  if (current.status === "complete") return current;
  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      chrome.tabs.onUpdated.removeListener(listener);
      reject(new Error("The X bookmarks tab did not finish loading."));
    }, timeout);
    function listener(changedId, info) {
      if (changedId !== tabId || info.status !== "complete") return;
      clearTimeout(timer);
      chrome.tabs.onUpdated.removeListener(listener);
      resolve();
    }
    chrome.tabs.onUpdated.addListener(listener);
  });
  return chrome.tabs.get(tabId);
}

async function ensureXTab(run) {
  const tabs = await chrome.tabs.query({ url: X_PATTERNS });
  const bookmarks = tabs.find((tab) => {
    try {
      return /^\/i\/(?:bookmarks(?:\/|$)|history\/?$)/.test(new URL(tab.url || tab.pendingUrl).pathname);
    } catch {
      return false;
    }
  });
  if (bookmarks) {
    if (bookmarks.discarded) await chrome.tabs.reload(bookmarks.id);
    return { tab: await waitForTab(bookmarks.id), created: false };
  }
  const tab = await chrome.tabs.create({ url: "https://x.com/i/bookmarks", active: false });
  run.createdTabId = tab.id;
  await saveRun(run);
  return { tab: await waitForTab(tab.id), created: true };
}

async function startContent(tabId, run, knownIds) {
  let lastError = null;
  for (let attempt = 0; attempt < 12; attempt += 1) {
    try {
      const response = await chrome.tabs.sendMessage(tabId, {
        type: "START_SYNC",
        runId: run.runId,
        mode: run.mode,
        knownIds
      });
      if (response && response.ok) return;
      lastError = new Error(response && response.error || "X bookmarks were not ready.");
      if (response && response.errorCode) {
        lastError.code = response.errorCode;
        throw lastError;
      }
    } catch (error) {
      if (error.code) throw error;
      lastError = error;
    }
    if (attempt === 3) await chrome.tabs.reload(tabId).catch(() => null);
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
  throw Object.assign(lastError || new Error("X bookmarks were not ready."), { code: lastError && lastError.code || "X_UNAVAILABLE" });
}

function startSync(requestedMode, automatic = false) {
  if (startingRun) return startingRun;
  startingRun = beginSync(requestedMode, automatic).finally(() => { startingRun = null; });
  return startingRun;
}

async function beginSync(requestedMode, automatic) {
  await recoverRun();
  const current = await loadRun();
  if (current) return { ok: true, message: "A sync is already running." };
  const settings = await stored();
  if (!settings.token) return { ok: false, error: "Pair the Inspoh Chrome extension first." };
  if (automatic && settings.automaticPaused) return { ok: false, error: "Automatic checks paused after an error. Use Sync now to retry." };
  const mode = requestedMode === "full" ? "full" : settings.lastFullSuccessAt ? "recent" : "full";
  const run = {
    runId: crypto.randomUUID(),
    mode,
    counts: { scanned: 0, new: 0, existing: 0, failed: 0, pending: 0 },
    startedAt: new Date().toISOString(),
    lastProgressAt: Date.now(),
    tabId: null,
    createdTabId: null
  };
  await saveRun(run);
  await chrome.storage.local.set({ automaticPaused: false });
  try {
    await postIntent(run, "started");
    await notifyLocal({ type: "SYNC_MESSAGE", status: "SYNC_STARTED", message: "Chrome is checking X bookmarks." });
    const x = await ensureXTab(run);
    run.tabId = x.tab.id;
    await saveRun(run);
    if (x.created) {
      run.createdTabId = x.tab.id;
      await saveRun(run);
    }
    await startContent(x.tab.id, run, settings.metadataVersion >= 2 ? settings.knownIds : []);
    return { ok: true, message: "X bookmark sync started." };
  } catch (error) {
    await finishError(run, error.code || "X_UNAVAILABLE");
    return { ok: false, error: error.message || "X bookmark sync could not start.", errorCode: error.code || "X_UNAVAILABLE" };
  }
}

async function completeRun(incoming, sender) {
  const run = await loadRun();
  if (!captureSender(run, sender) || incoming.runId !== run.runId) return;
  run.counts = incoming.counts;
  run.complete = incoming.complete === true; run.reason = incoming.reason; run.orderedIds = incoming.orderedIds; run.pages = incoming.pages; run.viewport = incoming.viewport; run.scope = incoming.scope;
  if (Number(run.counts.failed) || Number(run.counts.pending)) {
    await finishError(run, "BACKEND");
    return;
  }
  const finished = run.mode === "recent" && run.reason === "recent_overlap" || run.complete;
  try { await postIntent(run, finished ? "success" : "incomplete"); } catch (error) {
    await finishError(run, error.code || "NETWORK");
    return;
  }
  const now = new Date().toISOString();
  const values = { automaticPaused: false, metadataVersion: 2, historyCheckpoint: {...run, interrupted:false} };
  if (finished) values.lastSyncAt = now;
  if (run.mode === "full" && run.complete) values.lastFullSuccessAt = now;
  await chrome.storage.local.set(values);
  if (run.createdTabId) await chrome.tabs.remove(run.createdTabId).catch(() => null);
  await chrome.storage.session.remove("activeRun");
  activeRun = null;
  await notifyLocal({ type: "SYNC_MESSAGE", status: "SYNC_DONE", message: finished ? "X bookmark sync finished." : "Bookmarks saved. Historical scan is incomplete; open X bookmarks and retry backfill." });
}

async function captureBatch(incoming, sender) {
  if (!sender.tab || !/^https:\/\/(?:www\.)?x\.com\//.test(sender.tab.url || "")) {
    return { ok: false, errorCode: "X_UNAVAILABLE", error: "Capture must come from the X bookmarks tab." };
  }
  const run = await loadRun();
  if (!captureSender(run, sender) || incoming.runId !== run.runId || !Array.isArray(incoming.records) || !incoming.records.length || incoming.records.length > 100) {
    return { ok: false, errorCode: "INTERRUPTED", error: "The capture batch is stale or invalid." };
  }
  const settings = await stored();
  if (!settings.token) return { ok: false, errorCode: "AUTH_REQUIRED", error: "Pair the extension again." };
  try {
    run.lastProgressAt = Date.now();
    await saveRun(run);
    const result = await api("/api/x/sync/batch", settings.token, {
      mode: run.mode,
      records: incoming.records
    });
    const known = new Set(settings.knownIds);
    for (const item of result.accepted || []) known.add(item.id);
    const knownIds = [...known].slice(-12000);
    await chrome.storage.local.set({ knownIds });
    run.counts.new += Number(result.counts && result.counts.created || 0);
    run.counts.existing += Number(result.counts && result.counts.existing || 0);
    run.counts.failed += Number(result.counts && result.counts.failed || 0);
    await saveRun(run);
    await postIntent(run, "progress");
    return { ok: true, accepted: result.accepted || [], counts: result.counts || {}, status: result.status };
  } catch (error) {
    await finishError(run, error.code || "BACKEND");
    return { ok: false, errorCode: error.code || "BACKEND", error: error.message };
  }
}

async function updateProgress(incoming, sender) {
  const run = await loadRun();
  if (!captureSender(run, sender) || incoming.runId !== run.runId) return { ok: false, error: "Stale sync progress." };
  run.lastProgressAt = Date.now();
  run.counts = incoming.counts || run.counts;
  run.reason = incoming.reason; run.orderedIds = incoming.orderedIds; run.pages = incoming.pages; run.viewport = incoming.viewport; run.scope = incoming.scope;
  await chrome.storage.local.set({historyCheckpoint:{...run,interrupted:false}});
  await saveRun(run);
  if (Date.now() - lastProgressPost > 5000) {
    lastProgressPost = Date.now();
    await postIntent(run, "progress");
  }
  return { ok: true };
}

async function popupStatus() {
  await recoverRun();
  const settings = await stored();
  if (!settings.token) return { paired: false, token: false };
  try {
    const status = await api("/api/x/sync/status", settings.token, {});
    return { paired: true, token: true, status };
  } catch (error) {
    return { paired: true, token: true, error: error.message, errorCode: error.code };
  }
}

async function pair(code) {
  try {
    const result = await api("/api/x/pair", null, { code });
    await chrome.storage.local.set({ token: result.token });
    await chrome.storage.local.remove(["lastFullSuccessAt"]);
    setTimeout(() => startSync("full"), 250);
    return { ok: true, status: result.status };
  } catch (error) {
    return { ok: false, error: error.message, errorCode: error.code };
  }
}

async function disconnect() {
  const settings = await stored();
  if (!settings.token) return { ok: true };
  try {
    await api("/api/x/sync/disconnect", settings.token, {});
  } catch {
    // Local credential removal still completes if the local server is unavailable.
  }
  await closeOwnedTab(await loadRun());
  // Forget per-library capture state too, so re-pairing (for example to a restored library) re-sends everything.
  await chrome.storage.local.remove(["token", "lastFullSuccessAt", "lastSyncAt", "automaticPaused", "knownIds", "metadataVersion", "historyCheckpoint"]);
  await chrome.storage.session.remove("activeRun");
  activeRun = null;
  await notifyLocal({ type: "SYNC_MESSAGE", status: "SYNC_ERROR", message: "X extension disconnected." });
  return { ok: true };
}

ensureAlarm().catch(() => null);

chrome.runtime.onInstalled.addListener(() => {
  ensureAlarm().catch(() => null);
});

chrome.runtime.onStartup.addListener(() => {
  ensureAlarm().catch(() => null);
  // Check once shortly after Chrome starts (if the last check is older than a day's window).
  chrome.alarms.create(STARTUP_CHECK, { delayInMinutes: 2 }).catch(() => null);
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === WATCHDOG) return recoverRun().catch(() => null);
  if (alarm.name === ALARM || alarm.name === STARTUP_CHECK) return scheduledCheck().catch(() => null);
});

chrome.runtime.onMessage.addListener((incoming, sender, sendResponse) => {
  if (!incoming || typeof incoming.type !== "string") return false;
  const task = (async () => {
    if (incoming.type === "SYNC_NOW") return startSync(incoming.mode);
    if (incoming.type === "PAIR") return pair(incoming.code);
    if (incoming.type === "DISCONNECT") return disconnect();
    if (incoming.type === "GET_STATUS") return popupStatus();
    if (incoming.type === "CAPTURE_BATCH") return captureBatch(incoming, sender);
    if (incoming.type === "SYNC_PROGRESS") return updateProgress(incoming, sender);
    if (incoming.type === "SYNC_COMPLETE") {
      await completeRun(incoming, sender);
      return { ok: true };
    }
    if (incoming.type === "SYNC_ERROR") {
      const run = await loadRun();
      if (captureSender(run, sender) && incoming.runId === run.runId) await finishError(run, incoming.errorCode || "INTERRUPTED");
      return { ok: true };
    }
    if (incoming.type === "SYNC_MESSAGE") {
      await notifyLocal(incoming);
      return { ok: true };
    }
    return { ok: false, error: "Unknown extension request." };
  })();
  task.then(sendResponse, (error) => sendResponse({ ok: false, error: String(error && error.message || error) }));
  return true;
});
