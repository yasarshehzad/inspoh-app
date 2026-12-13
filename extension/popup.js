"use strict";

const $ = (id) => document.getElementById(id);
const state = { paired: false, running: false };

function send(message) {
  return chrome.runtime.sendMessage(message);
}

function formatDate(value) {
  if (!value) return "Never";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "Unknown" : date.toLocaleString(undefined, {
    day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"
  });
}

function render(result) {
  $("loading").hidden = true;
  state.paired = Boolean(result && result.paired);
  $("pairView").hidden = state.paired;
  $("connectedView").hidden = !state.paired;
  if (!state.paired) {
    $("status").textContent = result && result.error ? result.error : "";
    return;
  }
  const status = result.status || {};
  state.running = status.state === "running";
  $("stateBadge").textContent = status.state === "running" ? "Syncing" : status.state === "error" ? "Needs attention" : "Connected";
  $("stateBadge").dataset.state = status.state || "ready";
  $("lastSync").textContent = formatDate(status.lastSuccessAt);
  $("imported").textContent = String(status.totalImported || 0);
  $("syncNow").disabled = state.running;
  $("syncAll").disabled = state.running;
  $("automaticStatus").textContent = status.state === "error" ? "Paused — use Sync now" : "Once a day and when Chrome starts";
  $("status").textContent = result.error || (status.state === "error"
    ? "Saved progress remains. Open History → Bookmarks in X, then choose Sync now."
    : "");
}

async function refresh() {
  try {
    render(await send({ type: "GET_STATUS" }));
  } catch (error) {
    $("loading").hidden = true;
    $("status").textContent = error.message || "Cannot read the local connection.";
  }
}

$("pairForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  $("status").textContent = "Pairing locally…";
  try {
    const result = await send({ type: "PAIR", code: $("pairCode").value });
    if (!result.ok) throw new Error(result.error || "Pairing failed.");
    $("pairCode").value = "";
    $("status").textContent = "Connected. The initial full scan will start in Chrome.";
    await refresh();
  } catch (error) {
    $("status").textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

$("syncNow").addEventListener("click", async () => {
  $("status").textContent = "Requesting a recent sync…";
  const result = await send({ type: "SYNC_NOW", mode: "recent" });
  $("status").textContent = result.message || result.error || "";
  setTimeout(refresh, 800);
});

$("syncAll").addEventListener("click", async () => {
  $("status").textContent = "Starting a full X bookmark rescan…";
  const result = await send({ type: "SYNC_NOW", mode: "full" });
  $("status").textContent = result.message || result.error || "";
  setTimeout(refresh, 800);
});

$("disconnect").addEventListener("click", async () => {
  $("status").textContent = "Disconnecting…";
  await send({ type: "DISCONNECT" });
  await refresh();
});

refresh();
setInterval(() => {
  if (state.running) refresh();
}, 5000);
