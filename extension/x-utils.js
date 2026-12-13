(function (root) {
  "use strict";

  function textOf(node) {
    const value = node && (node.innerText || node.textContent);
    return typeof value === "string" ? value.replace(/\s+/g, " ").trim() : "";
  }

  function canonicalStatus(value) {
    try {
      const url = new URL(String(value || ""), "https://x.com");
      if (!["x.com", "www.x.com", "twitter.com", "www.twitter.com"].includes(url.hostname.toLowerCase())) return null;
      const match = url.pathname.match(/\/(?:[^/]+\/status|i\/web\/status)\/(\d+)(?:\/.*)?$/);
      return match ? { id: match[1], url: "https://x.com/i/web/status/" + match[1] } : null;
    } catch {
      return null;
    }
  }

  function cleanText(value, limit) {
    if (typeof value !== "string") return "";
    return value.replace(/\u0000/g, "").trim().slice(0, limit);
  }

  function safeMedia(value) {
    try {
      const url = new URL(String(value || ""));
      return url.protocol === "https:" && ["pbs.twimg.com", "video.twimg.com"].includes(url.hostname)
        ? url.href
        : null;
    } catch {
      return null;
    }
  }

  // X renders "Display Name @handle · 2h" in one node; keep the handle separate.
  function authorParts(value) {
    const handle = value.match(/@([A-Za-z0-9_]{1,15})\b/);
    if (!handle) return { username: value.replace(/^@/, ""), displayName: value };
    const name = value.slice(0, handle.index).trim();
    return { username: handle[1], displayName: name || "@" + handle[1] };
  }

  function recordFromParts(parts) {
    const status = canonicalStatus(parts && parts.url);
    if (!status) return null;
    const author = cleanText(parts.author, 120);
    const text = cleanText(parts.text, 12000);
    const media = Array.isArray(parts.media) ? [...new Set(parts.media.map(safeMedia).filter(Boolean))].slice(0, 10) : [];
    const quoted = Array.isArray(parts.quotedUrls)
      ? [...new Set(parts.quotedUrls.map(canonicalStatus).filter((item) => item && item.id !== status.id).map((item) => item.url))].slice(0, 4)
      : [];
    const created = cleanText(parts.datetime, 80);
    return {
      id: status.id,
      url: status.url,
      text,
      author: authorParts(author),
      postCreatedAt: created || null,
      media: { images: media, videos: media.map((url) => ({ thumbnailUrl: url, postUrl: status.url })) },
      quotedPosts: quoted.map((url) => ({ url })),
      capturedAt: new Date().toISOString(),
      origin: "Inspoh Chrome extension"
    };
  }

  function extractArticle(article) {
    if (!article || typeof article.querySelectorAll !== "function") return null;
    const links = [...article.querySelectorAll('a[href*="/status/"]')].map((node) => node.getAttribute("href") || node.href);
    const statuses = links.map(canonicalStatus).filter(Boolean);
    if (!statuses.length) return null;
    const status = statuses[0];
    const text = textOf(article.querySelector('[data-testid="tweetText"]'));
    const authorNode = article.querySelector('[data-testid="User-Name"]');
    const author = textOf(authorNode);
    const timeNode = article.querySelector("time[datetime]");
    const images = [...article.querySelectorAll('img[src*="pbs.twimg.com/media/"]')].map((node) => node.currentSrc || node.src);
    const videos = [...article.querySelectorAll("video[poster]")].map((node) => node.poster);
    return recordFromParts({
      url: status.url,
      text,
      author,
      datetime: timeNode && timeNode.getAttribute("datetime"),
      media: [...images, ...videos],
      quotedUrls: statuses.map((item) => item.url)
    });
  }

  const api = { canonicalStatus, recordFromParts, extractArticle, safeMedia };
  root.InspohCapture = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
