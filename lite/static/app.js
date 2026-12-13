"use strict";

const $ = (id) => document.getElementById(id);
const PAGE = 60;
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
const state = { route: "home", board: null, boards: [], q: "", offset: 0, total: 0, loading: false, done: false, token: 0, item: null,
  selecting: false, sel: new Set(), lastPick: null };

// ---------------------------------------------------------------- helpers
async function api(path, body) {
  const options = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Hub-CSRF": "local" },
    body: JSON.stringify(body)
  };
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || "Request failed");
  return data;
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("data-")) node.setAttribute(key, value);
    else if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  for (const child of children.flat()) if (child) node.append(child);
  return node;
}

function toast(message) {
  const t = $("toast");
  t.textContent = message;
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { t.hidden = true; }, 2600);
}

function shortDate(value) {
  if (!value) return "";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: d.getFullYear() === new Date().getFullYear() ? undefined : "numeric" });
}

// ---------------------------------------------------------------- live previews
// Clips load only near the viewport and play only while mostly visible.
const loader = new IntersectionObserver((entries) => {
  for (const entry of entries) {
    if (!entry.isIntersecting) continue;
    const video = entry.target;
    if (!video.src && video.dataset.src) { video.src = video.dataset.src; video.load(); }
    loader.unobserve(video);
  }
}, { rootMargin: "300px 0px" });

const player = new IntersectionObserver((entries) => {
  for (const entry of entries) {
    const video = entry.target;
    if (entry.isIntersecting && entry.intersectionRatio >= 0.5 && !reducedMotion && !document.hidden) {
      if (!video.src && video.dataset.src) video.src = video.dataset.src;
      video.play().catch(() => null);
    } else {
      video.pause();
    }
  }
}, { threshold: [0, 0.5] });

function clipVideo(src, poster, label) {
  const video = el("video", { muted: true, loop: true, playsInline: true, preload: "none", poster: poster || undefined, "aria-label": label || "Preview clip", "data-src": src });
  video.muted = true;
  video.setAttribute("muted", "");
  loader.observe(video);
  player.observe(video);
  if (reducedMotion) {
    video.addEventListener("mouseenter", () => { if (!video.src) video.src = video.dataset.src; video.play().catch(() => null); });
    video.addEventListener("mouseleave", () => video.pause());
  }
  return video;
}

document.addEventListener("visibilitychange", () => {
  if (document.hidden) document.querySelectorAll("video").forEach((v) => v.pause());
});

function forgetVideos(root) {
  root.querySelectorAll("video").forEach((v) => { player.unobserve(v); loader.unobserve(v); v.pause(); v.removeAttribute("src"); v.load(); });
}

function previewNode(item, large = false) {
  if (item.clip) return clipVideo(item.clip, item.thumb, item.title);
  if (item.thumb) return el("img", { src: item.thumb, alt: "", loading: large ? "eager" : "lazy", decoding: "async" });
  if (item.kind === "x" || item.kind === "text") {
    return el("div", { class: "textcard" }, el("b", { text: item.author || (item.kind === "x" ? "X post" : "Note") }), el("span", { text: item.text || item.title }));
  }
  return el("div", { class: "textcard site" }, el("b", { text: item.domain }), el("span", { text: item.title }));
}

// ---------------------------------------------------------------- boards
function mosaic(board) {
  const covers = board.covers.slice(0, 4);
  const box = el("div", { class: "mosaic n" + Math.max(1, covers.length) });
  if (!covers.length) box.append(el("div", { class: "label", text: "Empty board" }));
  covers.forEach((cover, index) => {
    if (cover.clip && index === 0) box.append(clipVideo(cover.clip, cover.thumb, board.name));
    else if (cover.thumb) box.append(el("img", { src: cover.thumb, alt: "", loading: "lazy", decoding: "async" }));
    else box.append(el("div", { class: "label", text: cover.label }));
  });
  return box;
}

async function renderHome() {
  const data = await api("/api/boards");
  state.boards = data.boards;
  updateCounts(data.counts);
  const grid = $("boards");
  forgetVideos(grid);
  grid.replaceChildren(...data.boards.map((board) => el("a", { class: "board", href: "#/board/" + board.id },
    mosaic(board),
    el("h2", { text: board.name }),
    el("p", {}, String(board.count) + (board.count === 1 ? " item" : " items"),
      board.clips ? el("span", { class: "live", text: " · " + board.clips + " live" }) : null))));
}

function updateCounts(counts) {
  if (!counts) return;
  $("countAll").textContent = counts.items;
  $("countReview").textContent = counts.needsReview || "";
  $("countLive").textContent = counts.clips || "";
  $("countX").textContent = counts.x || "";
}

// ---------------------------------------------------------------- item grid
function card(item) {
  const thumb = el("button", { class: "thumb", type: "button", "aria-label": "Open details for " + item.title }, previewNode(item));
  if (item.clip) thumb.append(el("span", { class: "badge", text: "LIVE" }));
  thumb.addEventListener("click", (event) => {
    if (state.selecting || event.metaKey || event.ctrlKey || event.shiftKey) { event.preventDefault(); togglePick(item.id, event.shiftKey); }
    else openDetail(item.id);
  });
  const picked = state.sel.has(item.id);
  const pick = el("button", { class: "pick", type: "button", "aria-pressed": String(picked), "aria-label": "Select " + item.title });
  pick.addEventListener("click", (event) => { event.stopPropagation(); togglePick(item.id, event.shiftKey); });
  const sub = [item.kind === "x" ? (item.author || "X") : item.domain, shortDate(item.savedAt || item.savedEstimate || item.importedAt)].filter(Boolean).join(" · ");
  return el("article", { class: "card" + (picked ? " picked" : ""), "data-id": item.id },
    thumb,
    pick,
    item.needsReview ? el("span", { class: "flag", text: "Review" }) : null,
    item.url ? el("a", { class: "go", href: item.url, target: "_blank", rel: "noopener noreferrer", title: "Open original", "aria-label": "Open original", text: "↗" }) : null,
    el("h3", { text: item.title }),
    el("p", { class: "sub", text: sub }),
    item.note ? el("p", { class: "note", text: item.note }) : null);
}

function listQuery() {
  const params = new URLSearchParams({ limit: PAGE, offset: state.offset, sort: $("sort").value });
  if (state.q) params.set("q", state.q);
  if (state.route === "board") params.set("board", state.board);
  if (state.route === "review") params.set("review", "1");
  if (state.route === "live") params.set("media", "clip");
  if (state.route === "x") params.set("kind", "x");
  return "/api/items?" + params;
}

async function loadMore() {
  if (state.loading || state.done) return;
  state.loading = true;
  const token = state.token;
  try {
    const data = await api(listQuery());
    if (token !== state.token) return;
    state.total = data.total;
    state.offset += data.items.length;
    state.done = state.offset >= data.total || !data.items.length;
    $("grid").append(...data.items.map(card));
    $("empty").hidden = data.total > 0;
    $("empty").textContent = state.q ? "Nothing matches “" + state.q + "”." : "Nothing here yet.";
    updateInfo();
  } catch (error) {
    toast(error.message);
  } finally {
    if (token === state.token) state.loading = false;
  }
}

function updateInfo() {
  const board = state.boards.find((b) => String(b.id) === String(state.board));
  const n = state.total.toLocaleString() + (state.total === 1 ? " item" : " items");
  $("listInfo").textContent = state.q ? n + " matching “" + state.q + "”" + (board && state.route === "board" ? " in this board" : "") : (board && state.route === "board" && board.description ? board.description + " · " : "") + n;
}

new IntersectionObserver((entries) => { if (entries.some((e) => e.isIntersecting)) loadMore(); }, { rootMargin: "800px 0px" }).observe($("more"));

async function renderList() {
  state.token += 1;
  state.offset = 0;
  state.done = false;
  state.loading = false;
  forgetVideos($("grid"));
  $("grid").replaceChildren();
  $("empty").hidden = true;
  if (!state.boards.length) state.boards = (await api("/api/boards")).boards;
  const board = state.boards.find((b) => String(b.id) === String(state.board));
  const titles = { all: "All items", review: "Needs review", live: "Live previews", x: "X posts", search: "Search" };
  $("listTitle").textContent = state.route === "board" ? (board ? board.name : "Board") : titles[state.route];
  $("boardMenu").hidden = $("boardDelete").hidden = state.route !== "board";
  clearSelection();
  $("back").hidden = state.route !== "board";
  await loadMore();
}

// ---------------------------------------------------------------- routing
function route() {
  const hash = location.hash.replace(/^#\/?/, "");
  const [name, id] = hash.split("/");
  if ($("detail").open) $("detail").close();   // a new link (e.g. from the widget) replaces an open item
  // #/item/<id> (used by the Mac widget) opens one item over the All items list.
  if (name === "item" && /^\d+$/.test(id || "")) {
    history.replaceState(null, "", "#/all");
    route();
    openDetail(id).catch((e) => toast(e.message));
    return;
  }
  state.route = name === "board" && /^\d+$/.test(id || "") ? "board" : ["all", "review", "live", "x"].includes(name) ? name : "home";
  state.board = state.route === "board" ? id : null;
  if (state.route === "home" && state.q) state.route = "search";
  document.querySelectorAll("#filters a").forEach((a) => {
    if (a.dataset.route === state.route) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
  const home = state.route === "home";
  $("home").hidden = !home;
  $("list").hidden = home;
  if (home) { forgetVideos($("grid")); renderHome().catch((e) => toast(e.message)); }
  else renderList().catch((e) => toast(e.message));
}
addEventListener("hashchange", route);

let searchTimer = 0;
$("q").addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    state.q = $("q").value.trim();
    if (state.route === "home" || state.route === "search") {
      if (state.q) { state.route = "search"; $("home").hidden = true; $("list").hidden = false; renderList(); }
      else route();
    } else renderList();
  }, 140);
});
$("sort").addEventListener("change", () => renderList());

addEventListener("keydown", (event) => {
  if (event.key === "/" && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) {
    event.preventDefault();
    $("q").focus();
  } else if (event.key === "Escape" && document.activeElement === $("q") && $("q").value) {
    $("q").value = "";
    $("q").dispatchEvent(new Event("input"));
  }
});

// ---------------------------------------------------------------- quick save
$("save").addEventListener("submit", async (event) => {
  event.preventDefault();
  const url = $("saveUrl").value.trim();
  if (!url) return;
  try {
    const board = state.route === "board" ? [Number(state.board)] : [];
    const result = await api("/api/items", { url, boards: board });
    $("saveUrl").value = "";
    toast(result.created ? "Saved. Run the capture job for a preview." : "Already saved; opened it for you.");
    if (state.route !== "home") renderList();
    openDetail(result.item.id);
  } catch (error) {
    toast(error.message);
  }
});
$("saveUrl").addEventListener("paste", () => setTimeout(() => {
  if (/^https?:\/\/\S+$/.test($("saveUrl").value.trim())) $("save").requestSubmit();
}, 0));

// ---------------------------------------------------------------- detail
async function openDetail(id) {
  const item = await api("/api/items/" + id);
  state.item = item;
  if (!state.boards.length) state.boards = (await api("/api/boards")).boards;
  const preview = $("dPreview");
  forgetVideos(preview);
  const node = previewNode(item, true);
  preview.replaceChildren(node);
  if (node.tagName === "VIDEO") { node.src = node.dataset.src; node.controls = true; node.play().catch(() => null); }
  $("dTitle").value = item.title;
  $("dNote").value = item.note || "";
  $("dTags").value = item.tags.join(", ");
  $("dReview").checked = item.needsReview;
  $("dBody").textContent = item.kind === "x" || item.kind === "text" ? item.body : item.description;
  const dates = [item.savedAt ? "Saved " + shortDate(item.savedAt) : item.savedEstimate ? "Saved on or after " + shortDate(item.savedEstimate) : "Imported " + shortDate(item.importedAt),
    item.publishedAt ? "published " + shortDate(item.publishedAt) : "", item.source].filter(Boolean);
  $("dMeta").textContent = [item.kind === "x" ? item.author : item.domain, ...dates].filter(Boolean).join(" · ");
  $("dOpen").hidden = !item.url;
  $("dOpen").href = item.url || "#";
  const member = new Set(item.boards.map((b) => b.id));
  $("dBoards").replaceChildren(...state.boards.map((b) => el("label", {}, el("input", { type: "checkbox", value: b.id, checked: member.has(b.id) }), b.name)));
  $("dStatus").textContent = "";
  if (!$("detail").open) $("detail").showModal();
}

$("detail").addEventListener("close", () => forgetVideos($("dPreview")));
$("detailForm").addEventListener("submit", (event) => {
  if (!event.submitter || event.submitter.value !== "close") { event.preventDefault(); $("dSave").click(); }
});

$("dSave").addEventListener("click", async () => {
  const item = state.item;
  if (!item) return;
  $("dStatus").textContent = "Saving…";
  try {
    const updated = await api("/api/items/" + item.id, {
      title: $("dTitle").value,
      note: $("dNote").value,
      tags: $("dTags").value.split(",").map((t) => t.trim()).filter(Boolean),
      boards: [...$("dBoards").querySelectorAll("input:checked")].map((i) => Number(i.value)),
      needs_review: $("dReview").checked
    });
    $("dStatus").textContent = "Saved";
    const old = document.querySelector('.card[data-id="' + item.id + '"]');
    if (old) { forgetVideos(old); old.replaceWith(card(updated)); }
    state.item = updated;
    setTimeout(() => $("detail").close(), 350);
  } catch (error) {
    $("dStatus").textContent = error.message;
  }
});

$("dDelete").addEventListener("click", async () => {
  const item = state.item;
  if (!item || !confirm("Delete “" + item.title + "” from Inspoh?")) return;
  await api("/api/items/" + item.id + "/delete", {});
  document.querySelector('.card[data-id="' + item.id + '"]')?.remove();
  $("detail").close();
  toast("Deleted");
});

// ---------------------------------------------------------------- boards admin
$("newBoard").addEventListener("click", async () => {
  const name = prompt("New board name");
  if (!name) return;
  try { await api("/api/boards", { name }); state.boards = []; renderHome(); } catch (error) { toast(error.message); }
});
$("boardMenu").addEventListener("click", async () => {
  const board = state.boards.find((b) => String(b.id) === String(state.board));
  const name = prompt("Rename board", board ? board.name : "");
  if (!name) return;
  try { await api("/api/boards/" + state.board, { name }); state.boards = []; renderList(); } catch (error) { toast(error.message); }
});
// Two choices: drop the board only, or the board and every item in it (typed confirmation).
let boardToDelete = null;
$("boardDelete").addEventListener("click", async () => {
  const board = state.boards.find((b) => String(b.id) === String(state.board));
  if (!board) return;
  let stats = { items: board.count, alsoElsewhere: 0 };
  try { stats = await api("/api/boards/" + board.id + "/stats"); } catch { /* fall back to the board count */ }
  boardToDelete = { ...board, ...stats };
  const n = stats.items;
  const items = n.toLocaleString() + (n === 1 ? " item" : " items");
  $("bdTitle").textContent = "Delete “" + board.name + "”?";
  $("bdKeepText").textContent = n ? "Its " + items + " stay in your library and in any other boards." : "The board is empty.";
  $("bdAllText").textContent = n ? "Permanently deletes the board and its " + items + ", with their notes and previews." : "Same as deleting the board only.";
  $("bdEverything").hidden = n === 0;
  $("bdWarn").textContent = "This permanently deletes " + items + ". " +
    (stats.alsoElsewhere ? stats.alsoElsewhere.toLocaleString() + " of them are also in other boards and will disappear from those too. " : "") + "It can’t be undone.";
  $("bdConfirm").textContent = "Delete board and " + items;
  $("bdStep1").hidden = false;
  $("bdStep2").hidden = true;
  $("bdType").value = "";
  $("bdConfirm").disabled = true;
  $("bdMsg").textContent = "";
  $("boardDelDialog").showModal();
  $("bdBoardOnly").focus();
});
async function deleteBoard(withItems) {
  const board = boardToDelete;
  if (!board) return;
  try {
    const body = withItems ? { items: true, confirm: $("bdType").value.trim() } : {};
    const result = await api("/api/boards/" + board.id + "/delete", body);
    $("boardDelDialog").close();
    state.boards = [];
    location.hash = "#/";
    toast(withItems ? "Deleted the board and " + result.itemsDeleted + " items" : "Board deleted; " + result.itemsKept + " items kept");
  } catch (error) { $("bdMsg").textContent = error.message; }
}
$("bdBoardOnly").addEventListener("click", () => deleteBoard(false));
$("bdEverything").addEventListener("click", () => { $("bdStep1").hidden = true; $("bdStep2").hidden = false; $("bdType").focus(); });
$("bdBack").addEventListener("click", () => { $("bdStep2").hidden = true; $("bdStep1").hidden = false; $("bdEverything").focus(); });
$("bdType").addEventListener("input", () => { $("bdConfirm").disabled = $("bdType").value.trim() !== "DELETE"; });
$("bdType").addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); if (!$("bdConfirm").disabled) deleteBoard(true); } });
$("bdConfirm").addEventListener("click", () => deleteBoard(true));

// ---------------------------------------------------------------- multi-select
function cardsInOrder() { return [...$("grid").querySelectorAll(".card")].map((c) => Number(c.dataset.id)); }

function paintCard(id) {
  const node = $("grid").querySelector('.card[data-id="' + id + '"]');
  if (!node) return;
  const on = state.sel.has(id);
  node.classList.toggle("picked", on);
  node.querySelector(".pick")?.setAttribute("aria-pressed", String(on));
}

function togglePick(id, range = false) {
  if (range && state.lastPick !== null && state.lastPick !== id) {
    const order = cardsInOrder();
    const a = order.indexOf(state.lastPick), b = order.indexOf(id);
    if (a >= 0 && b >= 0) {
      const on = !state.sel.has(id);
      for (const each of order.slice(Math.min(a, b), Math.max(a, b) + 1)) { on ? state.sel.add(each) : state.sel.delete(each); paintCard(each); }
      state.lastPick = id;
      return updateSelection();
    }
  }
  state.sel.has(id) ? state.sel.delete(id) : state.sel.add(id);
  state.lastPick = id;
  paintCard(id);
  updateSelection();
}

function updateSelection() {
  const n = state.sel.size;
  if (n && !state.selecting) state.selecting = true;
  document.body.classList.toggle("selecting", state.selecting);
  $("selectToggle").setAttribute("aria-pressed", String(state.selecting));
  $("selectToggle").textContent = state.selecting ? "Done" : "Select";
  $("selBar").hidden = !state.selecting;
  $("selCount").textContent = n ? n.toLocaleString() + " selected" : "Choose items";
  const inBoard = state.route === "board";
  $("selMove").hidden = !inBoard;
  $("selRemove").hidden = !inBoard;
  for (const id of ["selMove", "selAdd", "selRemove", "selDelete"]) $(id).disabled = !n;
  $("selAll").textContent = n && n >= state.total ? "Select none" : "Select all " + state.total.toLocaleString();
}

function clearSelection() {
  state.sel.clear();
  state.selecting = false;
  state.lastPick = null;
  $("grid").querySelectorAll(".card.picked").forEach((c) => { c.classList.remove("picked"); c.querySelector(".pick")?.setAttribute("aria-pressed", "false"); });
  updateSelection();
}

$("selectToggle").addEventListener("click", () => {
  if (state.selecting) clearSelection();
  else { state.selecting = true; updateSelection(); }
});
$("selDone").addEventListener("click", clearSelection);
$("selAll").addEventListener("click", async () => {
  if (state.sel.size && state.sel.size >= state.total) { state.sel.clear(); cardsInOrder().forEach(paintCard); return updateSelection(); }
  $("selAll").disabled = true;
  try {
    while (!state.done) { const before = state.offset; await loadMore(); if (state.offset === before) break; }
    cardsInOrder().forEach((id) => { state.sel.add(id); paintCard(id); });
  } finally { $("selAll").disabled = false; updateSelection(); }
});
addEventListener("keydown", (event) => {
  if (event.key === "Escape" && state.selecting && !document.querySelector("dialog[open]") && document.activeElement !== $("q")) clearSelection();
});

function removeCards(ids) {
  for (const id of ids) {
    const node = $("grid").querySelector('.card[data-id="' + id + '"]');
    if (node) { forgetVideos(node); node.remove(); }
  }
  state.total = Math.max(0, state.total - ids.length);
  state.offset = Math.max(0, state.offset - ids.length);
  updateInfo();
  $("empty").hidden = state.total > 0;
}

// Board picker shared by Move and Add.
let pickMode = "add";
async function openPicker(mode) {
  pickMode = mode;
  state.boards = (await api("/api/boards")).boards;
  const n = state.sel.size;
  $("pdTitle").textContent = (mode === "move" ? "Move " : "Add ") + n.toLocaleString() + (n === 1 ? " item" : " items") + (mode === "move" ? " to…" : " to a board");
  $("pdFilter").value = "";
  $("pdNew").value = "";
  $("pdMsg").textContent = "";
  renderPicker();
  $("pickDialog").showModal();
  $("pdFilter").focus();
}
function renderPicker() {
  const f = $("pdFilter").value.trim().toLowerCase();
  const list = state.boards.filter((b) => String(b.id) !== String(state.board) && (!f || b.name.toLowerCase().includes(f)));
  $("pdList").replaceChildren(...list.map((b) => {
    const button = el("button", { type: "button", class: "pick-board" }, el("span", { text: b.name }), el("span", { class: "muted small", text: String(b.count) }));
    button.addEventListener("click", () => applyBoards(b.id, b.name));
    return button;
  }));
  if (!list.length) $("pdList").append(el("p", { class: "muted small", text: "No boards match." }));
}
$("pdFilter").addEventListener("input", renderPicker);
$("pdFilter").addEventListener("keydown", (event) => {
  if (event.key === "Enter") { event.preventDefault(); $("pdList").querySelector("button")?.click(); }
});
$("pdCreate").addEventListener("click", async () => {
  const name = $("pdNew").value.trim();
  if (!name) return $("pdNew").focus();
  try { const made = await api("/api/boards", { name }); await applyBoards(made.id, name); } catch (error) { $("pdMsg").textContent = error.message; }
});
$("pdNew").addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); $("pdCreate").click(); } });

async function applyBoards(boardId, name) {
  const ids = [...state.sel];
  const move = pickMode === "move" && state.route === "board";
  try {
    const result = await api("/api/items/bulk", { action: "boards", ids, add: boardId, remove: move ? Number(state.board) : null });
    $("pickDialog").close();
    state.boards = [];
    if (move) removeCards(ids);
    clearSelection();
    toast((move ? "Moved " : "Added ") + result.changed + " to " + name);
  } catch (error) { $("pdMsg").textContent = error.message; }
}
$("selMove").addEventListener("click", () => openPicker("move").catch((e) => toast(e.message)));
$("selAdd").addEventListener("click", () => openPicker("add").catch((e) => toast(e.message)));
$("selRemove").addEventListener("click", async () => {
  const ids = [...state.sel];
  const board = state.boards.find((b) => String(b.id) === String(state.board));
  try {
    const result = await api("/api/items/bulk", { action: "boards", ids, remove: Number(state.board) });
    removeCards(ids);
    clearSelection();
    state.boards = [];
    toast("Removed " + result.changed + " from " + (board ? board.name : "this board") + "; they stay in your library");
  } catch (error) { toast(error.message); }
});

// Deleting many asks for a typed DELETE from 20 items up.
const TYPE_FROM = 20;
$("selDelete").addEventListener("click", () => {
  const n = state.sel.size;
  if (!n) return;
  const items = n.toLocaleString() + (n === 1 ? " item" : " items");
  $("bxTitle").textContent = "Delete " + items + "?";
  $("bxConfirm").textContent = "Delete " + items;
  $("bxTypeWrap").hidden = n < TYPE_FROM;
  $("bxType").value = "";
  $("bxConfirm").disabled = n >= TYPE_FROM;
  $("bulkDelDialog").showModal();
  (n >= TYPE_FROM ? $("bxType") : $("bxConfirm")).focus();
});
$("bxType").addEventListener("input", () => { $("bxConfirm").disabled = $("bxType").value.trim() !== "DELETE"; });
$("bxConfirm").addEventListener("click", async () => {
  const ids = [...state.sel];
  try {
    const result = await api("/api/items/bulk", { action: "delete", ids });
    $("bulkDelDialog").close();
    removeCards(ids);
    clearSelection();
    state.boards = [];
    toast("Deleted " + result.deleted + (result.deleted === 1 ? " item" : " items"));
  } catch (error) { toast(error.message); }
});

// ---------------------------------------------------------------- X sync
async function refreshX() {
  try {
    const s = await api("/api/x/status");
    const when = s.lastSuccessAt ? new Date(s.lastSuccessAt).toLocaleString() : "never";
    $("xState").textContent = s.connected
      ? "Paired with Chrome. Last successful check: " + when + ". " + s.uniqueImported.toLocaleString() + " posts known." + (s.state === "error" ? " The last run stopped (" + (s.error || "error") + "); choose Sync now with X open in Chrome." : "")
      : "Not paired yet. Create a pairing code and paste it into the Inspoh X Bookmarks extension.";
  } catch (error) {
    $("xState").textContent = error.message;
  }
}
$("xButton").addEventListener("click", () => { refreshX(); $("xCode").hidden = true; $("xMsg").textContent = ""; $("xDialog").showModal(); });
$("xPair").addEventListener("click", async () => {
  try {
    const result = await api("/api/x/pair/start", {});
    $("xCode").textContent = result.code;
    $("xCode").hidden = false;
    $("xMsg").textContent = "Open the extension in Chrome and paste this code within 10 minutes.";
  } catch (error) { $("xMsg").textContent = error.message; }
});
$("xSync").addEventListener("click", () => {
  if (document.documentElement.dataset.inspohExtension !== "ready") {
    $("xMsg").textContent = "Open Inspoh in Chrome (with the extension enabled) to start a sync from here, or use the extension’s Sync now button.";
    return;
  }
  window.postMessage({ source: "inspoh-page", type: "SYNC_NOW", mode: "recent" }, location.origin);
  $("xMsg").textContent = "Asked Chrome to check X bookmarks…";
});
addEventListener("message", (event) => {
  if (event.source !== window || !event.data || event.data.source !== "inspoh-extension") return;
  if (event.data.message) $("xMsg").textContent = event.data.message;
  if (event.data.type === "SYNC_DONE") refreshX();
});

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => null);
api("/api/status").then((s) => updateCounts(s.counts)).catch(() => null);
route();
