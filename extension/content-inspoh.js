(function () {
  "use strict";

  document.documentElement.dataset.inspohExtension = "ready";
  window.postMessage({ source: "inspoh-extension", type: "READY" }, window.location.origin);

  window.addEventListener("message", async (event) => {
    if (event.source !== window || event.origin !== window.location.origin) return;
    if (!event.data || event.data.source !== "inspoh-page" || event.data.type !== "SYNC_NOW") return;
    const response = await chrome.runtime.sendMessage({
      type: "SYNC_NOW",
      mode: event.data.mode === "full" ? "full" : "recent"
    }).catch((error) => ({ ok: false, error: String(error && error.message || error) }));
    window.postMessage({
      source: "inspoh-extension",
      type: response && response.ok ? "SYNC_STARTED" : "SYNC_ERROR",
      message: response && response.message || response && response.error || ""
    }, window.location.origin);
  });

  chrome.runtime.onMessage.addListener((incoming) => {
    if (!incoming || incoming.type !== "SYNC_MESSAGE") return;
    window.postMessage({
      source: "inspoh-extension",
      type: incoming.status || "SYNC_MESSAGE",
      message: incoming.message || ""
    }, window.location.origin);
  });
})();
