// Inspoh Lite capture worker. Started by capture.py; never runs on its own.
// Reads a JSON job file, visits each page once in a fresh, cookie-less headless
// Chromium context (Playwright's cached build), and writes one JSON line per page:
//   { id, ok, screenshot, video, offset, motion, error }
// Python turns the screenshot into a WebP still and the recording into a short clip.
import { createRequire } from "node:module";
import { readFileSync, mkdirSync, existsSync, readdirSync, rmSync } from "node:fs";
import path from "node:path";

const require = createRequire(import.meta.url);
const [jobFile] = process.argv.slice(2);
const jobs = JSON.parse(readFileSync(jobFile, "utf8"));
const { chromium } = require(process.env.INSPOH_PLAYWRIGHT);
const VIEW = { width: 1280, height: 800 };
const WINDOW_MS = Number(process.env.INSPOH_CLIP_MS || 5200);

const CONSENT_TEXT = /^(accept( all)?( cookies)?|allow( all)?( cookies)?|agree|i agree|got it|ok(ay)?|accept & close|reject all|decline( all)?|only necessary|necessary only|alle akzeptieren|tout accepter|aceptar|consent)$/i;
const OVERLAY_SELECTOR = [
  '[id*="cookie" i]', '[class*="cookie" i]', '[id*="consent" i]', '[class*="consent" i]', '[id*="gdpr" i]', '[class*="gdpr" i]',
  "#onetrust-banner-sdk", "#onetrust-consent-sdk", ".fc-consent-root", "#usercentrics-root", "#CybotCookiebotDialog", 'iframe[src*="consent" i]'
].join(",");

// Hide only floating consent overlays (fixed/sticky boxes), never the page itself.
async function hideOverlays(page) {
  await page.evaluate((selector) => {
    for (const node of document.querySelectorAll(selector)) {
      if (node === document.body || node === document.documentElement) continue;
      const style = getComputedStyle(node);
      const r = node.getBoundingClientRect();
      const floating = style.position === "fixed" || style.position === "sticky" || node.tagName === "DIALOG";
      if (floating && r.width * r.height < innerWidth * innerHeight * 0.9) node.style.setProperty("display", "none", "important");
    }
    for (const root of [document.documentElement, document.body]) {
      if (root && getComputedStyle(root).overflow === "hidden") root.style.setProperty("overflow", "auto", "important");
    }
  }, OVERLAY_SELECTOR).catch(() => null);
}

function line(obj) { process.stdout.write(JSON.stringify(obj) + "\n"); }

async function dismissConsent(page) {
  // Consent buttons are often plain divs or live in an iframe or open shadow root; getByText reaches all of them.
  for (const frame of page.frames()) {
    try {
      const candidates = frame.getByText(CONSENT_TEXT);
      const count = Math.min(await candidates.count(), 6);
      for (let i = 0; i < count; i += 1) {
        const node = candidates.nth(i);
        if (await node.isVisible().catch(() => false)) {
          await node.click({ timeout: 1500 }).catch(() => null);
          return true;
        }
      }
    } catch { /* frames can detach mid-scan */ }
  }
  return false;
}

async function motionProbe(page) {
  return page.evaluate(() => {
    const visible = (node, minW, minH) => {
      const r = node.getBoundingClientRect();
      const s = getComputedStyle(node);
      return r.width >= minW && r.height >= minH && r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth
        && s.visibility !== "hidden" && s.display !== "none" && Number(s.opacity) > 0.05;
    };
    const videos = [...document.querySelectorAll("video")].filter((v) => visible(v, 120, 80));
    for (const v of videos) { v.muted = true; if (v.paused) v.play().catch(() => null); }
    const playing = videos.filter((v) => !v.paused && v.readyState >= 2).length;
    const canvases = [...document.querySelectorAll("canvas")].filter((c) => visible(c, 200, 150)).length;
    const animations = (document.getAnimations ? document.getAnimations() : [])
      .filter((a) => a.playState === "running" && a.effect && a.effect.target && a.effect.target.isConnected && visible(a.effect.target, 40, 40)).length;
    const gifs = [...document.querySelectorAll('img[src*=".gif" i], lottie-player, dotlottie-player, [data-lottie]')].filter((n) => visible(n, 80, 60)).length;
    const iframes = [...document.querySelectorAll('iframe[src*="youtube" i], iframe[src*="vimeo" i]')].filter((n) => visible(n, 200, 120)).length;
    // How much of the screen moves, and where the first big moving block sits further down.
    const movers = [...document.querySelectorAll('video, canvas, img[src*=".gif" i], lottie-player, dotlottie-player, iframe[src*="youtube" i], iframe[src*="vimeo" i]')]
      .filter((n) => { const r = n.getBoundingClientRect(); const s = getComputedStyle(n); return r.width >= 160 && r.height >= 90 && s.display !== "none" && s.visibility !== "hidden"; });
    for (const v of movers) if (v.tagName === "VIDEO") { v.muted = true; if (v.paused) v.play().catch(() => null); }
    let area = 0;
    for (const n of movers) {
      const r = n.getBoundingClientRect();
      const w = Math.max(0, Math.min(r.right, innerWidth) - Math.max(r.left, 0));
      const h = Math.max(0, Math.min(r.bottom, innerHeight) - Math.max(r.top, 0));
      area += w * h;
    }
    const below = movers.map((n) => n.getBoundingClientRect().top + scrollY).filter((top) => top > innerHeight * 0.45 && top < 3200).sort((a, b) => a - b);
    return { videos: videos.length, playing, canvases, animations, gifs, iframes,
      area: Math.min(1, area / (innerWidth * innerHeight)), nextTop: below.length ? Math.round(below[0]) : null };
  });
}

function isMoving(m) {
  return m.playing > 0 || m.canvases > 0 || m.animations >= 3 || m.gifs > 0 || m.iframes > 0;
}

async function capture(browser, job) {
  const videoDir = path.join(job.workDir, "video-" + job.id);
  mkdirSync(videoDir, { recursive: true });
  const context = await browser.newContext({
    viewport: VIEW, deviceScaleFactor: 1, locale: "en-GB", colorScheme: "light", reducedMotion: "no-preference",
    recordVideo: { dir: videoDir, size: VIEW }, serviceWorkers: "block", acceptDownloads: false,
    userAgent: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36"
  });
  context.setDefaultTimeout(8000);
  const page = await context.newPage();
  const t0 = Date.now();
  const result = { id: job.id, ok: false };
  try {
    page.on("dialog", (d) => d.dismiss().catch(() => null));
    const response = await page.goto(job.url, { waitUntil: "domcontentloaded", timeout: 25000 });
    result.status = response ? response.status() : null;
    result.t = { goto: Date.now() - t0 };
    await page.waitForLoadState("load", { timeout: 10000 }).catch(() => null);
    await page.waitForLoadState("networkidle", { timeout: 4000 }).catch(() => null);
    await page.waitForTimeout(800);
    if (await dismissConsent(page)) await page.waitForTimeout(600);
    await hideOverlays(page);
    await page.evaluate(() => window.scrollTo(0, 0)).catch(() => null);
    await page.waitForTimeout(1200);
    result.t.ready = Date.now() - t0;
    result.motion = await motionProbe(page).catch(() => ({}));
    result.title = await page.title().catch(() => "");
    let m = result.motion || {};
    // Galleries often start their moving grid below the hero: bring it into view.
    if (m.nextTop && (m.area || 0) < 0.2) {
      await page.evaluate((top) => window.scrollTo(0, Math.max(0, top - 140)), m.nextTop).catch(() => null);
      await page.waitForTimeout(1500);
      const after = await motionProbe(page).catch(() => ({}));
      if (isMoving(after)) { m = after; result.motion = { ...after, scrolled: true }; }
      else await page.evaluate(() => window.scrollTo(0, 0)).catch(() => null);
    }
    const moving = isMoving(m);
    result.screenshot = path.join(job.workDir, job.id + ".png");
    if (moving) {
      result.offset = (Date.now() - t0) / 1000;
      await page.waitForTimeout(WINDOW_MS);
    }
    // Late consent banners: try once more before the still.
    if (await dismissConsent(page)) await page.waitForTimeout(500);
    await hideOverlays(page);
    await page.screenshot({ path: result.screenshot, timeout: 15000 });
    result.ok = true;
    result.moving = moving;
    result.t.shot = Date.now() - t0;
  } catch (error) {
    result.error = String(error && error.message || error).split("\n")[0].slice(0, 200);
    // A partial render is still a useful still.
    try {
      result.screenshot = path.join(job.workDir, job.id + ".png");
      await page.screenshot({ path: result.screenshot, timeout: 5000 });
      result.partial = true;
    } catch { result.screenshot = null; }
  } finally {
    await context.close().catch(() => null);
    if (result.t) result.t.closed = Date.now() - t0;
  }
  const files = existsSync(videoDir) ? readdirSync(videoDir).filter((f) => f.endsWith(".webm")) : [];
  if (result.moving && files.length) result.video = path.join(videoDir, files[0]);
  else rmSync(videoDir, { recursive: true, force: true });
  return result;
}

const browser = await chromium.launch({
  headless: true,
  // capture.py passes an already-downloaded headless shell, so a Playwright update never triggers a download.
  ...(process.env.INSPOH_CHROMIUM && existsSync(process.env.INSPOH_CHROMIUM) ? { executablePath: process.env.INSPOH_CHROMIUM } : {}),
  args: ["--mute-audio", "--autoplay-policy=no-user-gesture-required", "--disable-blink-features=AutomationControlled", "--hide-scrollbars"]
});
try {
  for (const job of jobs) {
    let handle;
    const timer = new Promise((resolve) => { handle = setTimeout(() => resolve({ id: job.id, ok: false, error: "Timed out after 60 s" }), 60000); });
    line(await Promise.race([capture(browser, job).catch((e) => ({ id: job.id, ok: false, error: String(e).slice(0, 200) })), timer]));
    clearTimeout(handle);
  }
} finally {
  await browser.close().catch(() => null);
}
