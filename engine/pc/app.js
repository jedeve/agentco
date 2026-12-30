"use strict";
const $ = (id) => document.getElementById(id);
const COLORS = ["#9a3f5c", "#8a5a12", "#23744a", "#5b4a9c", "#1f6f86", "#a34a22", "#52606f"];
const APPS = {
  intranet: { name: "Internet", color: "#2b6f77", icon: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM3 12h18M12 3c-6 6-6 12 0 18M12 3c6 6 6 12 0 18" },
  chat: { name: "Chat", color: "#1f6f86", icon: "M4 5h16v11H11l-5 4v-4H4z" },
  mail: { name: "Mail", color: "#1c56bd", icon: "M3 6h18v13H3zM3 7l9 7 9-7" },
  employees: { name: "Employees", color: "#5b4a9c", icon: "M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM2 21v-1a6 6 0 0 1 6-6h2a6 6 0 0 1 6 6v1M16 3.5a4 4 0 0 1 0 7M18.500 14.500a6 6 0 0 1 3.500 5.500v1" },
  tree: { name: "Company tree", color: "#1f6f86", icon: "M9 3h6v5H9zM3 16h6v5H3zM15 16h6v5h-6zM12 8v4M6 16v-4h12v4" },
  calendar: { name: "Calendar", color: "#b5432a", icon: "M4 6h16v14H4zM4 11h16M8 3v5M16 3v5" },
  files: { name: "Files", color: "#8a5a12", icon: "M3 6h7l2 2h9v11H3z" },
  contacts: { name: "Contacts", color: "#a3336b", icon: "M4 4h14v16H4zM8 16v-1a3 3 0 0 1 6 0v1M11 11a2 2 0 1 0 0-4 2 2 0 0 0 0 4M21 7v3M21 13v3" },
  company: { name: "Company", color: "#23744a", icon: "M4 20V10M10 20V4M16 20v-7M22 20H2" },
  commands: { name: "Commands", color: "#7a3fa0", icon: "M10 4L8 20M16 4l-2 16M4 9h16M4 15h16" },
  settings: { name: "Settings", color: "#3d4f66", icon: "M4 7h9M19 7h1M4 17h1M11 17h9M16 4.500a2.500 2.500 0 1 0 0 5 2.500 2.500 0 0 0 0-5zM8 14.500a2.500 2.500 0 1 0 0 5 2.500 2.500 0 0 0 0-5z" },
  debug: { name: "Debug", color: "#52606f", icon: "M4 5h16v14H4zM7 9l3 3-3 3M12 15h5" },
  viewer: { name: "Document", color: "#8a5a12", icon: "M6 3h9l4 4v14H6zM15 3v4h4M9 12h7M9 16h7", hidden: true },
  setup: { name: "New company", icon: "M4 21V8l8-5 8 5v13M12 11v6M9 14h6", hidden: true },
  remove: { name: "Delete", icon: "M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14M10 11v6M14 11v6", hidden: true },
  away: { name: "Away message", icon: "M4 20h16M12 20V9M4 11a8 8 0 0 1 16 0zM12 3v1", hidden: true },
  write: { name: "Write mail", icon: "M4 20l4-1L20 7l-3-3L5 16zM14 7l3 3", hidden: true },
};
const memory = { // this browser only: which company, which windows
  get(key, other) { try { return JSON.parse(localStorage.getItem("pc:" + key)) ?? other; } catch { return other; } },
  set(key, value) { try { localStorage.setItem("pc:" + key, JSON.stringify(value)); } catch { /* fine without */ } },
};
const night = matchMedia("(prefers-color-scheme: dark)");
const isDark = () => memory.get("dark", night.matches); // like the device, until you choose
const drawTheme = () => document.documentElement.classList.toggle("dark", isDark());
drawTheme();
night.addEventListener("change", () => { drawTheme(); draw(); });
// Loading screens and animations: only for the look of it, so off for whoever asks the device for less motion, or switches them off.
const still = matchMedia("(prefers-reduced-motion: reduce)");
const fancy = () => memory.get("effects", !still.matches);
const drawMotion = () => document.documentElement.classList.toggle("calm", !fancy());
drawMotion();
still.addEventListener("change", drawMotion);

let data = null;
let company = memory.get("company", null);
let open = memory.get("open", { mail: true, company: true });
let order = ["chat", "company", "intranet", "calendar", "mail", "employees", "tree", "files", "commands", "debug", "settings", "setup", "remove", "away", "write", "viewer"]; // back to front
let folder = "in";
let current = null; // the mail being read
let person = null; // the employee being looked at
let search = "";
let branch = null, treeSearch = "", treeShow = "all"; // the person you chose in the tree, and what you look for there
let folded = new Set(memory.get("folded", [])); // whose people are folded away
let fileSearch = "";
let trail = ["all"], step = 0; // the folders you went through, and where you are in them
let chosenFile = null;
let viewing = null; // the file in the document window: { key, place, id, name, mark, error, and pages, or sheets and tab }
let pageZoom = memory.get("page-zoom", 1);
let fileView = memory.get("file-view", "details");
let fileSort = memory.get("file-sort", { by: "ts", down: true });
let debug = null; // what happened, the work and the AI calls; only fetched while the Debug window is open
let debugTab = memory.get("debug-tab", "happened");
let debugFilter = { happened: "all", work: "all", calls: "useful", ...memory.get("debug-filter", {}) };
let chosen = {}, callText = null; // what you are looking at on each tab, and the full text of an AI call
let callSearch = "", commandSearch = "";
let settings = null, settingsTyped = {}; // limits and choices, and what you changed but did not save; only fetched while the window is open
let setup = null, setupTyped = {}; // the company in the making; only fetched while its window is open
let deleting = false; // a company is being deleted right now
let draft = null; // { reply_to, to, subject, body }
let newest = 0;
let minimized = new Set(memory.get("minimized", []));
const drawn = {}; // what each part last showed, so typing, focus and scrolling survive a refresh

// Everything goes in as text, never as HTML: people and companies write what they like.
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "class") node.className = value;
    else if (key === "color") node.style.background = value;
    else if (value !== null && value !== undefined && value !== false) node.setAttribute(key, value);
  }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false && c !== ""));
  return node;
}
function icon(path, size = 20) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  for (const [k, v] of Object.entries({ width: size, height: size, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": 2, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" })) svg.setAttribute(k, v);
  const line = document.createElementNS(ns, "path");
  line.setAttribute("d", path);
  svg.append(line);
  return svg;
}
function changed(part, value) {
  const now = JSON.stringify(value);
  if (drawn[part] === now) return false;
  drawn[part] = now;
  return true;
}

// --- talking to the bot
async function call(path, body) {
  const url = path + (company ? "?c=" + encodeURIComponent(company) : "");
  const options = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  let response;
  const sent = performance.now();
  try {
    response = await fetch(url, options);
    connected(response.status < 502, performance.now() - sent); // 502 and up: a proxy that can't find the bot
  } catch {
    connected(false);
    throw new Error("The office can't be reached. Is the bot running?");
  }
  if (response.status === 401 && path !== "/api/login") { showLogin(); throw Object.assign(new Error("Please log in again."), { status: 401 }); }
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) throw Object.assign(new Error(answer.error || "That didn't work. Try again."), { status: response.status });
  return answer;
}
let toastTimer;
function toast(text, action) { // action: what a click on it does
  $("toast").textContent = text.replace(/\*\*/g, "");
  $("toast").onclick = action ? () => { $("toast").classList.remove("show"); action(); } : null;
  $("toast").classList.toggle("act", !!action);
  $("toast").classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $("toast").classList.remove("show"), 6000);
}
const attempt = async (work) => { try { return await work(); } catch (e) { if (e.status !== 401) toast(e.message); return null; } };

let loading = null;
let again = false;
function refresh() { // one at a time; a request during a refresh makes it run once more, so what you just did is always shown
  if (loading) { again = true; return loading; }
  loading = (async () => {
    do { again = false; await load(); } while (again);
  })().finally(() => { loading = null; });
  return loading;
}
async function load() {
  if (deleting) return; // it is gone before the answer comes
  const asked = company;
  let got, gotDebug = null, gotSetup = null, gotSettings = null;
  try {
    got = await call("/api/state");
    if (open.debug) gotDebug = await call("/api/debug");
    if (open.settings && got.settings) gotSettings = await call("/api/settings");
    if (open.setup && got.setup) gotSetup = await call("/api/setup");
  } catch (e) {
    if (e.status === 404 && company) { company = null; memory.set("company", null); again = true; return; } // that company is gone
    throw e;
  }
  if (asked !== company) { again = true; return; } // you switched while it was loading
  const top = Math.max(0, ...got.mails.filter((m) => m.direction === "in").map((m) => m.id));
  const setupNews = data?.setup === "busy" && got.setup === "ready" ? "The proposal for your new company is ready."
    : data?.setup === "busy" && got.setup === "form" ? "Your new company could not be made. Open New company to see why."
    : data?.setup === "opening" && got.setup === "done" ? "Your new company is open." : "";
  const arriving = !data;
  const fresh = data && data.key === got.key ? got.mails.filter((m) => m.direction === "in" && !m.seen && m.id > newest) : [];
  newest = top;
  data = got;
  gotAt = performance.now();
  debug = gotDebug;
  setup = gotSetup;
  if (!savingSettings) settings = gotSettings; // or an answer from just before you saved puts the old values back
  $("login").hidden = true;
  $("desktop").hidden = false;
  draw();
  if (arriving && !welcomed()) boot(`Welcome, ${data.boss}`, 1600);
  for (const m of fresh.sort((a, b) => a.id - b.id)) notify(`New mail from ${m.name}: ${m.subject}`, { mail: m.id });
  if (fresh.length) chime();
  if (setupNews) notify(setupNews, { setup: true });
  lookOut();
}
function showLogin() {
  data = debug = callText = setup = settings = null;
  setupTyped = {};
  settingsTyped = {};
  chosen = {};
  draft = null;
  open.write = open.remove = false;
  $("desktop").hidden = true;
  closeFlyout();
  unlock();
  closeDeskMenu();
  welcomed(false);
  closeEntry();
  $("windows").replaceChildren(); // nothing of the company stays on the page
  for (const key of Object.keys(drawn)) delete drawn[key];
  $("login").hidden = false;
  $("password").focus();
}

// --- times, in the company's own time zone
const format = (ts, options) => new Intl.DateTimeFormat("en-GB", { timeZone: data.tz, ...options }).format(new Date(ts * 1000));
const clock = (ts) => format(ts, { hour: "2-digit", minute: "2-digit" });
const day = (ts) => format(ts, { year: "numeric", month: "2-digit", day: "2-digit" });
function shortTime(ts) {
  if (day(ts) === day(data.now)) return clock(ts);
  return data.now - ts < 6 * 86400 ? format(ts, { weekday: "short" }) : format(ts, { day: "numeric", month: "short" });
}
const longTime = (ts) => `${format(ts, { weekday: "long", day: "numeric", month: "long" })}, ${clock(ts)}`;

// --- windows
const usable = () => Object.entries(APPS).filter(([id]) => (id !== "chat" || data?.chat) && (id !== "commands" || data?.commands.length) && (id !== "settings" || data?.settings) && (!["setup", "remove"].includes(id) || data?.setup)); // there is only a chat with Matrix
function setOpen(id, value) {
  const fresh = value && !$("w-" + id), hidden = minimized.has(id);
  open[id] = value;
  setMinimized(id, false);
  if (id === "write" && !value) draft = null;
  if (id === "viewer" && !value) viewing = null;
  memory.set("open", { ...open, write: false, remove: false, viewer: false });
  if (value) front(id);
  draw();
  const win = $("w-" + id);
  if (win && (fresh || hidden)) pop(win, id);
  if (win && fresh && !["write", "remove", "viewer"].includes(id)) splash(win, id);
  if ((id === "debug" || id === "setup" || id === "settings") && value && data) attempt(refresh);
}
function front(id) {
  order = [...order.filter((x) => x !== id), id];
  order.forEach((x, i) => { if ($("w-" + x)) $("w-" + x).style.zIndex = i + 1; });
  markFront();
}
function markFront() { // the taskbar shows which window is in front
  const top = order.findLast((id) => open[id] && !minimized.has(id));
  for (const button of $("tasks").children) button.setAttribute("aria-pressed", String(button.dataset.app === top));
}
// A minimized window stays where it is, out of sight, so it keeps its scroll position and the chat stays connected.
function setMinimized(id, value) {
  if (value) minimized.add(id); else minimized.delete(id);
  memory.set("minimized", [...minimized]);
  $("w-" + id)?.classList.toggle("minimized", value);
  markFront();
}
const taskButton = (id) => $("tasks").querySelector(`[data-app="${id}"]`);
// From a window to its place on the taskbar.
function toTaskbar(win, id) {
  const from = win.getBoundingClientRect(), to = taskButton(id)?.getBoundingClientRect();
  return to ? `translate(${to.x + to.width / 2 - from.x - from.width / 2}px, ${to.y - from.y - from.height / 2}px) scale(.1)` : "scale(.8)";
}
const move = (node, frames, ms = 180) => (fancy() ? node.animate(frames, { duration: ms, easing: "ease-out" }).finished.catch(() => {}) : Promise.resolve());
function pop(win, id) {
  move(win, [{ opacity: 0, transform: "scale(.94)" }, { opacity: 1, transform: "none" }]);
}
async function minimize(win, id) {
  await move(win, [{ opacity: 1, transform: "none" }, { opacity: 0, transform: toTaskbar(win, id) }], 220);
  setMinimized(id, true);
}
async function close(win, id) {
  if (id === "write" && !mayDiscard()) return;
  await move(win, [{ opacity: 1, transform: "none" }, { opacity: 0, transform: "scale(.94)" }], 130);
  if (win.isConnected) setOpen(id, false);
}
// The taskbar: bring a window back or to the front; the one already in front goes down.
function fromTaskbar(id) {
  const win = $("w-" + id);
  if (minimized.has(id)) {
    setMinimized(id, false);
    front(id);
    move(win, [{ opacity: 0, transform: toTaskbar(win, id) }, { opacity: 1, transform: "none" }], 220);
  } else if (taskButton(id).getAttribute("aria-pressed") === "true") minimize(win, id);
  else front(id);
}
// A moment of "starting up" over a window that was just opened. What is in it is already there underneath.
function splash(win, id) {
  if (!fancy()) return;
  const cover = el("div", { class: "splash", "aria-hidden": "true" }, el("span", { class: "tile", color: APPS[id].color || "#52606f" }, icon(APPS[id].icon, 34)), el("div", { class: "spinner" }));
  win.append(cover);
  setTimeout(async () => { await move(cover, [{ opacity: 1 }, { opacity: 0 }], 160); cover.remove(); }, 350 + Math.random() * 450);
}

// Where you put a window and how big you made it, kept in this browser. Untouched windows follow the style sheet.
const places = memory.get("place", {});
const MIN_W = 320, MIN_H = 200;
const keep = (value, low, high) => Math.min(high, Math.max(low, value));
function place(win, id, fit) { // fit: nothing sticks out at the sides
  const p = places[id] || {};
  win.classList.toggle("max", !!p.max);
  const button = win.querySelector(".maximize");
  button.setAttribute("aria-label", `${p.max ? "Restore" : "Maximize"} ${APPS[id].name}`);
  button.replaceChildren(icon(p.max ? "M5 9h10v10H5zM9 9V5h10v10h-4" : "M5 5h14v14H5z", 18));
  if (p.w === undefined) return;
  // A screen that became smaller must not leave a window, or its close button, out of reach.
  const w = Math.min(p.w, innerWidth), h = Math.min(p.h, innerHeight - 60);
  Object.assign(win.style, {
    left: (fit ? keep(p.x, 0, innerWidth - w) : keep(p.x, 100 - w, innerWidth - 100)) + "px",
    top: keep(p.y, 0, innerHeight - 110) + "px",
    width: w + "px", height: h + "px", right: "auto", maxWidth: "none", maxHeight: "none",
  });
}
function remember(id, change) {
  places[id] = { ...places[id], ...change };
  memory.set("place", places);
}
function maximize(win, id) {
  remember(id, { max: !places[id]?.max });
  place(win, id);
}
// Follow the pointer until it is let go. "to" gets how far it has moved since it was pressed.
function drag(e, handle, to) {
  const x = e.clientX, y = e.clientY;
  let moved = false;
  handle.setPointerCapture(e.pointerId);
  document.body.classList.add("dragging"); // or the chat's own page takes the pointer as it passes over
  const move = (m) => {
    moved = moved || Math.hypot(m.clientX - x, m.clientY - y) > 3; // a click, or the first of two, moves nothing
    if (moved) to(m.clientX - x, m.clientY - y);
  };
  const stop = () => {
    document.body.classList.remove("dragging");
    handle.removeEventListener("pointermove", move);
    handle.removeEventListener("pointerup", stop);
    handle.removeEventListener("pointercancel", stop);
  };
  handle.addEventListener("pointermove", move);
  handle.addEventListener("pointerup", stop);
  handle.addEventListener("pointercancel", stop);
}
function movable(e, win, id, head) {
  let box = win.getBoundingClientRect();
  drag(e, head, (dx, dy) => {
    if (places[id]?.max) { // dragging a full-screen window makes it small again, still under the pointer
      const share = (e.clientX - box.left) / box.width;
      maximize(win, id);
      const small = win.getBoundingClientRect();
      box = new DOMRect(e.clientX - share * small.width, box.top, small.width, small.height);
    }
    remember(id, { x: keep(box.left + dx, 100 - box.width, innerWidth - 100), y: keep(box.top + dy, 0, innerHeight - 110), w: box.width, h: box.height });
    place(win, id);
  });
}
function resizable(e, win, id, grip, side) {
  const box = win.getBoundingClientRect();
  drag(e, grip, (dx, dy) => {
    let { left, top, right, bottom } = box;
    if (side.includes("w")) left = keep(left + dx, 0, right - MIN_W);
    if (side.includes("e")) right = keep(right + dx, left + MIN_W, innerWidth);
    if (side.includes("n")) top = keep(top + dy, 0, bottom - MIN_H);
    if (side.includes("s")) bottom = keep(bottom + dy, top + MIN_H, innerHeight - 60); // 60: the taskbar
    remember(id, { x: left, y: top, w: right - left, h: bottom - top });
    place(win, id);
  });
}
function makeWindow(id) {
  const full = el("button", { class: "maximize", onclick: () => maximize(win, id) });
  const down = el("button", { class: "minimize", "aria-label": `Minimize ${APPS[id].name}`, onclick: () => minimize(win, id) }, icon("M5 18h14", 18));
  const head = el("header", {}, el("h2", {}, APPS[id].name),
    id === "chat" && el("a", { class: "own-tab", href: data.chat, target: "_blank", rel: "noopener" }, "Open in its own tab"),
    down,
    full,
    el("button", { class: "close", "aria-label": `Close ${APPS[id].name}`, onclick: () => close(win, id) }, icon("M5 5l14 14M19 5L5 19", 18)));
  const grips = ["n", "s", "e", "w", "ne", "nw", "se", "sw"].map((side) => {
    const grip = el("div", { class: "grip " + side, "aria-hidden": "true" });
    grip.addEventListener("pointerdown", (e) => { if (e.button === 0) resizable(e, win, id, grip, side); });
    return grip;
  });
  const win = el("section", { class: "window", id: "w-" + id, "aria-label": APPS[id].name }, head, el("div", { class: "content" }), ...grips);
  place(win, id, true);
  win.classList.toggle("minimized", minimized.has(id));
  win.addEventListener("pointerdown", () => front(id), true);
  head.addEventListener("pointerdown", (e) => { if (e.button === 0 && !e.target.closest("button, a") && innerWidth > 760) movable(e, win, id, head); });
  head.addEventListener("dblclick", (e) => { if (!e.target.closest("button, a") && innerWidth > 760) maximize(win, id); });
  return win;
}
addEventListener("resize", () => {
  for (const id of Object.keys(APPS)) if ($("w-" + id)) place($("w-" + id), id, true);
});

function draw() {
  if (!data) return;
  const unread = data.mails.filter((m) => m.direction === "in" && !m.seen).length;
  document.title = (unread ? `(${unread}) ` : "") + data.company;
  const apps = usable();
  if (changed("icons", apps.map(([id]) => id))) {
    $("icons").replaceChildren(...apps.filter(([, app]) => !app.hidden).map(([id, app]) =>
      el("button", { onclick: () => setOpen(id, true) }, el("span", { class: "tile", color: app.color }, icon(app.icon, 30)), el("span", { class: "label" }, app.name))));
  }
  if (open.viewer && viewing?.key !== data.key) { open.viewer = false; viewing = null; } // a file of another company
  for (const id of Object.keys(APPS)) {
    if ((id === "chat" && !data.chat) || (id === "commands" && !data.commands.length) || (id === "settings" && !data.settings) || (["setup", "remove"].includes(id) && !data.setup)) continue;
    if (!open[id]) { $("w-" + id)?.remove(); delete drawn[id]; delete drawn[id + "-read"]; continue; }
    if (!$("w-" + id)) { $("windows").append(makeWindow(id)); front(order.at(-1)); }
    const body = $("w-" + id).querySelector(".content");
    ({ chat: drawChat, mail: drawMail, employees: drawEmployees, tree: drawTree, company: drawCompany, contacts: drawContacts, calendar: drawCalendar, files: drawFiles, commands: drawCommands, debug: drawDebug, settings: drawSettings, setup: drawSetup, remove: drawRemove, write: drawWrite, away: drawAway, viewer: drawViewer, intranet: drawIntranet })[id](body);
  }
  if (open.mail) $("w-mail").querySelector("h2").textContent = unread ? `Mail, ${unread} unread` : "Mail";
  if (changed("tasks", [open, data.chat, data.commands.length, !!data.setup])) {
    $("tasks").replaceChildren(...apps.filter(([id]) => open[id]).map(([id, app]) => // only what is open
      el("button", { "data-app": id, "aria-label": app.name, onclick: () => fromTaskbar(id) }, icon(app.icon), app.name)));
    markFront();
  }
  if (changed("menu", [data.companies, data.key, data.paused, data.chat, data.commands.length, !!data.setup, isDark(), fancy()])) drawMenu();
  drawClock();
  drawTray();
  drawWallpaper();
}
function drawClock() {
  if (!data) return;
  const now = Date.now() / 1000, [time, date] = $("clock").children;
  time.textContent = clock(now);
  date.textContent = format(now, { weekday: "short", day: "numeric", month: "short" });
}
function drawMenu() {
  const newOne = data.setup && el("button", { onclick: () => { menu(false); setOpen("setup", true); } }, "Start a new company");
  const others = data.companies.length < 2 ? [newOne] : [el("h2", {}, "Companies"), ...data.companies.map((c) => el("button", { "aria-current": String(c.key === data.key), onclick: () => switchTo(c.key) }, c.name)), newOne];
  $("start-menu").replaceChildren(...[
    el("h2", {}, data.company),
    ...usable().filter(([, app]) => !app.hidden).map(([id, app]) => el("button", { onclick: () => { menu(false); setOpen(id, true); } }, app.name)),
    ...others.filter(Boolean),
    el("h2", {}, "Office"),
    el("button", { onclick: () => { menu(false); lock(); } }, "Lock the PC"),
    el("button", { onclick: () => { menu(false); const at = $("start").getBoundingClientRect(); deskMenu(at.left, at.top); } }, "Wallpaper and lock..."),
    el("button", { onclick: () => { menu(false); memory.set("dark", !isDark()); drawTheme(); draw(); } }, isDark() ? "Light mode" : "Dark mode"),
    el("button", { onclick: () => { menu(false); memory.set("effects", !fancy()); drawMotion(); draw(); } }, fancy() ? "Turn animations off" : "Turn animations on"),
    el("button", { onclick: () => { menu(false); attempt(async () => { const paused = !data.paused; await call("/api/pause", { paused }); await refresh(); toast(paused ? "The company is paused. Everyone goes quiet." : "Back to work, everyone."); }); } }, data.paused ? "Resume the company" : "Pause the company"),
    data.setup && el("button", { class: "risky", onclick: () => { menu(false); setOpen("remove", true); $("remove-name")?.focus(); } }, "Delete this company..."),
    el("button", { onclick: () => { menu(false); attempt(async () => { await call("/api/logout", {}); await boot("Signing out", 900, showLogin); }); } }, "Log out"),
  ].filter(Boolean));
}
function menu(show) {
  $("start-menu").hidden = !show;
  $("start").setAttribute("aria-expanded", String(show));
  if (show) closeFlyout();
}
function switchTo(key) {
  menu(false);
  if (key === data.key || !mayDiscard()) return;
  goToCompany(key);
}
function goToCompany(key) {
  company = key;
  memory.set("company", key);
  current = null;
  person = branch = null;
  debug = callText = settings = null;
  settingsTyped = {};
  chosen = {};
  draft = null;
  open.write = false;
  goTo("all", true);
  attempt(refresh);
}

// --- the tray: network and volume, and the screen you see while the PC starts
function welcomed(value) { // once per tab: reloading the page doesn't start the PC again
  try {
    if (value === false) sessionStorage.removeItem("pc:booted");
    return !!sessionStorage.getItem("pc:booted");
  } catch { return true; }
}
let booting = 0;
function boot(text, ms, then) {
  try { sessionStorage.setItem("pc:booted", "1"); } catch { /* fine without */ }
  const screen = $("boot"), mine = ++booting;
  if (!fancy()) { screen.hidden = true; then?.(); return Promise.resolve(); }
  if (!screen.querySelector("svg")) screen.querySelector(".logo").append($("start").querySelector("svg").cloneNode(true));
  screen.querySelector("p").textContent = text;
  screen.hidden = false;
  return new Promise((done) => setTimeout(async () => {
    then?.();
    if (then) welcomed(false); // signing out: the next log in starts the PC again
    await move(screen, [{ opacity: 1 }, { opacity: 0 }], 350);
    if (mine === booting) screen.hidden = true;
    done();
  }, ms));
}

let online = true, ping = null;
function connected(value, ms) {
  if (ms !== undefined && value) ping = Math.max(1, Math.round(ms));
  if (value === online) return;
  online = value;
  if (data) { drawTray(); toast(online ? "Connected again." : "Connection lost. Trying again..."); }
}
addEventListener("offline", () => connected(false));
addEventListener("online", () => { if (data) refresh().catch(() => {}); });

let volume = memory.get("volume", 0); // silent until you turn it up
let audio = null;
function chime() {
  if (!volume) return;
  try {
    audio ??= new AudioContext();
    audio.resume();
    for (const [pitch, after] of [[880, 0], [1320, .12]]) {
      const tone = audio.createOscillator(), loud = audio.createGain(), at = audio.currentTime + after;
      tone.frequency.value = pitch;
      loud.gain.setValueAtTime(volume / 500, at);
      loud.gain.exponentialRampToValueAtTime(.0001, at + .4);
      tone.connect(loud).connect(audio.destination);
      tone.start(at);
      tone.stop(at + .4);
    }
  } catch { /* no sound on this device */ }
}
const WIFI = "M2 9a15 15 0 0 1 20 0M5.500 13a10 10 0 0 1 13 0M9 16.500a5 5 0 0 1 6 0M12 20h.010";
const SPEAKER = "M4 9v6h4l5 4V5L8 9z";
function drawTray() {
  const unseen = notes().filter((n) => !n.seen).length;
  if (changed("bell", unseen)) {
    $("bell").replaceChildren(...[icon(BELL), unseen > 0 && el("b", {}, unseen > 9 ? "9+" : String(unseen))].filter(Boolean));
    $("bell").title = unseen ? `Notifications: ${unseen} new` : "Notifications";
  }
  if (changed("tray", [online, volume > 0])) {
    $("net").replaceChildren(icon(online ? WIFI : WIFI + "M4 3l16 18"));
    $("net").classList.toggle("off", !online);
    $("net").title = online ? "Network: connected" : "Network: no connection";
    $("sound").replaceChildren(icon(SPEAKER + (volume ? "M16.500 9a4 4 0 0 1 0 6M19 6.500a8 8 0 0 1 0 11" : "M17 9.500l5 5M22 9.500l-5 5")));
    $("sound").title = volume ? `Volume: ${volume}%` : "Sound is off";
  }
}
let flyout = null, speedTimer;
function closeFlyout() {
  flyout = null;
  clearInterval(speedTimer);
  $("flyout").hidden = true;
  for (const id of ["bell", "net", "sound"]) $(id).setAttribute("aria-expanded", "false");
}
function openFlyout(which) {
  const same = flyout === which;
  closeFlyout();
  menu(false);
  if (same) return;
  flyout = which;
  $(which).setAttribute("aria-expanded", "true");
  if (which === "bell") {
    listNotes();
  } else if (which === "net") {
    const down = el("dd"), up = el("dd"), delay = el("dd"), state = el("p", { class: "small" });
    const measure = () => { // the response time is real; the speeds are for the look of it
      state.textContent = online ? "Connected, secured" : "No connection";
      down.textContent = online ? `${(92 + Math.random() * 14).toFixed(1)} Mbps` : "-";
      up.textContent = online ? `${(36 + Math.random() * 7).toFixed(1)} Mbps` : "-";
      delay.textContent = online && ping ? `${ping} ms` : "-";
    };
    $("flyout").replaceChildren(el("h2", {}, `${data.company} network`), state,
      el("dl", {}, el("dt", {}, "Download"), down, el("dt", {}, "Upload"), up, el("dt", {}, "Response time"), delay));
    measure();
    speedTimer = setInterval(measure, 1500);
  } else {
    const level = el("output", {}, `${volume}%`);
    const slider = el("input", { type: "range", min: 0, max: 100, step: 5, value: volume, "aria-label": "Volume",
      oninput: () => { volume = Number(slider.value); level.textContent = `${volume}%`; memory.set("volume", volume); drawTray(); },
      onchange: chime });
    $("flyout").replaceChildren(el("h2", {}, "Volume"), el("div", { class: "level" }, slider, level), el("p", { class: "small" }, "You hear a sound when new mail arrives."));
  }
  $("flyout").classList.toggle("wide", which === "bell");
  $("flyout").hidden = false;
}

// --- notices: a pop-up, and a list under the bell for what you missed. Kept in this browser, for each company.
const BELL = "M6 9a6 6 0 0 1 12 0c0 6 2 8 2 8H4s2-2 2-8M10 21h4";
let gotAt = 0;
const rightNow = () => data.now + (performance.now() - gotAt) / 1000; // the company's time, between two refreshes
const notes = () => (data ? memory.get("notes:" + data.key, []) : []);
function keepNotes(list) {
  memory.set("notes:" + data.key, list.slice(0, 30));
  drawTray();
  if (flyout === "bell") listNotes();
}
function notify(text, to) {
  text = text.replace(/\*\*/g, "");
  keepNotes([{ text, to, ts: rightNow(), seen: flyout === "bell" }, ...notes()]);
  toast(text, () => follow(to));
}
function follow(to) { // to what a notice is about
  if (!data) return;
  closeFlyout();
  if (to.mail) {
    const mail = data.mails.find((m) => m.id === to.mail);
    if (mail) showMail(mail); else toast("That mail has been deleted.");
  } else if (to.meeting) {
    const e = data.calendar.find((x) => x.id === to.meeting);
    if (!e) { toast("That meeting is no longer in the calendar."); return; }
    week = Math.round((Date.parse(mondayOf(isoDay(e.start))) - Date.parse(mondayOf(isoDay(data.now)))) / (7 * 86400000));
    chosenEvent = e.id;
    if (!isShown("player")) showCalendar("player", true);
    setOpen("calendar", true);
  } else if (to.person) {
    branch = to.person;
    setOpen("tree", true);
  } else if (to.setup && data.setup) setOpen("setup", true);
}
function listNotes() {
  const list = notes();
  $("flyout").replaceChildren(el("h2", {}, "Notifications"),
    list.length ? el("div", { class: "notes" }, ...list.map((n) => el("button", { class: n.seen ? "" : "new", onclick: () => follow(n.to) }, el("span", {}, n.text), el("time", {}, shortTime(n.ts)))))
      : el("p", { class: "small" }, "Nothing yet. New mail, meetings about to start and work that waits for you show up here."),
    ...(list.length ? [el("button", { class: "link", onclick: () => keepNotes([]) }, "Clear all")] : []));
  if (list.some((n) => !n.seen)) {
    memory.set("notes:" + data.key, list.map((n) => ({ ...n, seen: true })));
    drawTray();
  }
}
// Meetings about to start, and work that waits for your decision: each is told once.
const SOON = 5 * 60;
function lookOut() {
  if (!data) return;
  const told = new Set(memory.get("told:" + data.key, []));
  const before = told.size;
  const once = (key, text, to) => { if (!told.has(key)) { told.add(key); notify(text, to); chime(); } };
  const now = rightNow();
  for (const e of data.calendar) {
    const left = e.start - now;
    if (e.mine && !e.allday && left <= SOON && left > -60)
      once(`meeting:${e.id}:${e.start}`, left > 60 ? `In ${Math.ceil(left / 60)} minutes: ${e.title}` : `Starting now: ${e.title}`, { meeting: e.id });
  }
  for (const p of data.tree) for (const x of p.work || []) if (x.status === "waiting")
    once(`waiting:${x.kind}:${x.id}:${x.problem}`, `${p.name} needs your decision on ${x.title}`, { person: p.id });
  if (told.size !== before) memory.set("told:" + data.key, [...told].slice(-200));
}

// --- the browser (called Internet on the screen, intranet in here): the company's own pages, made from what the PC already knows. Nothing comes from the real internet.
// It also opens the websites that were made here, on an address of their own. Those run in a sandbox, and the page is then "site:<address>/<path>".
const PAGES = { home: "Home", people: "Phone book", projects: "Projects", days: "Days off", sites: "Websites" };
const SANDBOX = "allow-scripts allow-forms allow-modals allow-popups allow-pointer-lock allow-downloads";
let pages = ["home"], pageAt = 0, loadingPage, web = null; // web: the website that is open
const site = () => (pages[pageAt].startsWith("site:") ? pages[pageAt].slice(5).replace(/\/$/, "") : pages[pageAt].startsWith("lost:") ? pages[pageAt].slice(5) : `internet://${data.key}/${pages[pageAt]}`);
function browse(text) { // what you typed in the address bar
  const typed = text.trim();
  if (!typed) return;
  const [, own] = typed.match(/^int(?:er|ra)net:\/\/(?:[^/]*\/)?(\w*)\/?$/i) || [];
  const [, host, path] = typed.match(/^(?:https?:\/\/)?([^/?#]+)\/?([^?#]*)/i) || [];
  const name = host?.toLowerCase().replace(/^www\./, "");
  const found = data.sites.find((s) => s.address === host?.toLowerCase()) || data.sites.find((s) => s.address.replace(/^www\./, "") === name);
  const page = own !== undefined ? own.toLowerCase() || "home" : !path && Object.keys(PAGES).find((id) => id === typed.toLowerCase() || PAGES[id].toLowerCase() === typed.toLowerCase());
  $("web-address").blur();
  visit(PAGES[page] ? page : found ? `site:${found.address}/${path}` : "lost:" + typed.slice(0, 200));
}
function openSite(address) {
  setOpen("intranet", true);
  visit(`site:${address}/`);
}
addEventListener("message", (e) => { // a page of the website says which one it is, after you clicked a link in it
  const path = e.data?.madePage, now = pages[pageAt];
  if (!web?.frame || e.source !== web.frame.contentWindow || !web.files?.includes(path) || path === web.at || !now.startsWith(`site:${web.address}/`)) return;
  web.at = path;
  pages = [...pages.slice(0, pageAt + 1), `site:${web.address}/${shortPath(path)}`];
  pageAt = pages.length - 1;
  draw();
});
const siteRoot = () => web.entry.slice(0, web.entry.lastIndexOf("/") + 1);
const shortPath = (path) => (path === web.entry ? "" : path.startsWith(siteRoot()) ? path.slice(siteRoot().length) : "/" + path);
function longPath(path) { // the file behind an address, or undefined
  if (path === "") return web.entry;
  const at = path.startsWith("/") ? path.slice(1) : siteRoot() + path;
  let plain = at;
  try { plain = decodeURIComponent(at); } catch { /* then it is a name with a % in it */ }
  return [at, plain].flatMap((x) => [x, x.replace(/\/$/, "") + "/index.html", x.replace(/\/$/, "") + ".html"]).find((x) => web.files.includes(x));
}
function lostPage(title, text) {
  return [el("h3", {}, title), el("p", {}, text), el("div", { class: "buttons" }, el("button", { class: "plain", onclick: () => visit("sites") }, "Websites"), el("button", { class: "plain", onclick: () => visit("home") }, "Home"))];
}
function drawSite(view, page) {
  const slash = page.indexOf("/"), address = page.slice(5, slash), path = page.slice(slash + 1);
  const s = data.sites.find((x) => x.address === address);
  const say = (...what) => { if (web) web.frame = null; view.classList.remove("site"); if (changed("intranet", [page, web?.id, web?.error, what.length])) view.replaceChildren(...what); };
  if (!s) return say(...lostPage("This site can't be reached", `There is no website at ${address}.`));
  if (web?.key !== data.key || web.address !== address || web.id !== s.id || web.place !== s.place) { // the first time, or there is a new version
    const asked = web = { key: data.key, address, place: s.place, id: s.id };
    say(el("p", { class: "empty" }, "Opening..."));
    call(`${fileUrl(s)}/live`).then((d) => Object.assign(asked, d), (e) => { asked.error = e.message; }).finally(() => { if (web === asked) draw(); });
    return;
  }
  if (web.error) return say(...lostPage("This site can't be opened", web.error));
  if (!web.base) return;
  const at = longPath(path);
  if (!at) return say(...lostPage("Page not found", `${address} has no page called ${path}.`));
  const url = web.base + at.split("/").map(encodeURIComponent).join("/");
  if (!web.frame?.isConnected) {
    delete drawn.intranet;
    view.classList.add("site");
    web.frame = el("iframe", { src: url, title: s.title, sandbox: SANDBOX });
    view.replaceChildren(web.frame);
  } else if (web.at !== at) web.frame.contentWindow.location.replace(new URL(url, location.href).href); // back or forward: not one more step in the history of the real browser
  web.at = at;
}
function visit(page) {
  if (page === pages[pageAt]) return reload();
  pages = [...pages.slice(0, pageAt + 1), page];
  pageAt = pages.length - 1;
  reload();
}
function turnPage(n) {
  if (pages[pageAt + n] === undefined) return;
  pageAt += n;
  if (web?.frame && pages[pageAt].startsWith(`site:${web.address}/`)) draw(); // another page of the same website
  else reload();
}
function reload() { // a moment of loading, as a browser has
  clearTimeout(loadingPage);
  delete drawn.intranet;
  web = null;
  const view = $("web-page");
  if (!view) return;
  view.scrollTop = 0;
  const done = () => { loadingPage = null; view.classList.remove("loading"); $("web-bar").hidden = true; draw(); };
  if (!fancy()) return done();
  view.classList.add("loading");
  $("web-bar").hidden = false;
  $("web-address").value = site();
  loadingPage = setTimeout(done, 300 + Math.random() * 500);
}
function intranetPage(page) {
  const card = (title, ...content) => el("section", { class: "card" }, el("h4", {}, title), ...content);
  const list = (items, none) => (items.length ? el("ul", {}, ...items.map((x) => el("li", {}, x))) : el("p", { class: "small" }, none));
  const date = (d) => dateText(d, { weekday: "short", day: "numeric", month: "short" });
  const today = isoDay(data.now);
  const project = (p) => el("div", { class: "project" }, el("div", { class: "stat" }, el("strong", {}, p.title), el("span", {}, `${p.progress}%`)),
    el("progress", { max: 100, value: p.progress, "aria-label": p.title }), el("p", { class: "small" }, `${p.owner}${p.customer ? `, for ${p.customer}` : ""}`));
  if (page === "people") return [el("h3", {}, "Phone book"), el("div", { class: "book" }, ...[...data.employees].sort((a, b) => a.name.localeCompare(b.name)).map((p) =>
    el("button", { class: "item", onclick: () => { person = p.id; setOpen("employees", true); } }, face(p.name), el("div", {}, el("strong", {}, p.name), el("div", { class: "sub" }, p.role)))))];
  if (page === "sites") return [el("h3", {}, "Websites"), ...(data.sites.length ? data.sites.map((s) => el("button", { class: "item", onclick: () => visit(`site:${s.address}/`) },
    el("div", {}, el("strong", {}, s.title), el("div", { class: "sub" }, `${s.address}, made by ${s.by}, ${fileDate(s.ts)}`))))
    : [el("p", { class: "small" }, "No websites yet. Ask somebody in the company to make one.")])];
  if (page.startsWith("lost:")) return lostPage("This site can't be reached", `${page.slice(5)} is not one of the company's websites. This browser opens only sites that were made here, not the real internet.`);
  if (page === "projects") return [el("h3", {}, "Projects"), ...(data.projects.length ? data.projects.map(project) : [el("p", { class: "small" }, "No projects are running.")])];
  if (page === "days") {
    const holidays = Object.entries(data.holidays).filter(([d]) => d >= today).sort().slice(0, 12);
    const off = data.leave.filter((x) => x.last >= today && !x.open).sort((a, b) => a.first.localeCompare(b.first));
    return [el("h3", {}, "Days off"),
      card("Public holidays", list(holidays.map(([d, name]) => `${date(d)}: ${name}`), "None coming up.")),
      card("Who is off", list(off.map((x) => `${x.name} ${offText(x)}, ${date(x.first)}${x.last === x.first ? "" : ` to ${date(x.last)}`}`), "Nobody has anything planned."))];
  }
  const next = data.calendar.filter((e) => e.mine && !e.allday && e.end > data.now).slice(0, 4);
  return [el("div", { class: "banner" }, el("h3", {}, data.company), el("p", {}, `${data.holiday ? `Happy ${data.holiday}` : "Welcome"}, ${data.boss}. It is ${dateText(today, { weekday: "long", day: "numeric", month: "long" })}.`)),
    el("div", { class: "cards" },
      card("News", list(data.ongoing, "A quiet day. No news.")),
      card("Out today", list(data.out.map((p) => `${p.name}, back ${p.back}`), "Everyone is in.")),
      card("Your meetings", list(next.map((e) => `${shortTime(e.start)} ${day(e.start) === day(data.now) ? "" : clock(e.start)} ${e.title}`), "Nothing planned.")),
      card("Projects", data.projects.length ? el("div", {}, ...data.projects.slice(0, 3).map(project)) : el("p", { class: "small" }, "No projects are running.")))];
}
function drawIntranet(body) {
  if (!body.firstChild) {
    const nav = (id, label, path, action) => el("button", { class: "nav", id, "aria-label": label, title: label, onclick: action }, icon(path));
    body.append(
      el("div", { class: "tools explorer" },
        nav("web-back", "Back", "M20 12H4M11 5l-7 7 7 7", () => turnPage(-1)),
        nav("web-forward", "Forward", "M4 12h16M13 5l7 7-7 7", () => turnPage(1)),
        nav("web-reload", "Reload", "M20 12a8 8 0 1 1-2.300-5.600M20 3v5h-5", reload),
        el("input", { id: "web-address", class: "path", "aria-label": "Address", autocomplete: "off", spellcheck: "false", onfocus: (e) => e.target.select(), onblur: () => { $("web-address").value = site(); },
          onkeydown: (e) => { if (e.key === "Enter") browse(e.target.value); if (e.key === "Escape") e.target.blur(); } })),
      el("div", { id: "web-bar", hidden: "" }),
      el("nav", { class: "web-menu", id: "web-menu", "aria-label": "Company pages" }, ...Object.entries(PAGES).map(([id, name]) => el("button", { "data-page": id, onclick: () => visit(id) }, name))),
      el("div", { id: "web-page" }));
    delete drawn.intranet;
    clearTimeout(loadingPage);
    loadingPage = null;
  }
  if (loadingPage) return;
  if (web && web.key !== data.key) { web = null; pages = ["home"]; pageAt = 0; delete drawn.intranet; } // another company has other websites
  const page = pages[pageAt];
  if (document.activeElement !== $("web-address")) $("web-address").value = site(); // not while you are typing
  $("web-back").disabled = pageAt === 0;
  $("web-forward").disabled = pageAt === pages.length - 1;
  for (const b of $("web-menu").children) b.setAttribute("aria-current", String(b.dataset.page === page));
  if (page.startsWith("site:")) return drawSite($("web-page"), page);
  $("web-page").classList.remove("site");
  if (!changed("intranet", [data.key, page, data.sites, data.company, day(data.now), data.ongoing, data.out, data.projects, data.holidays, data.leave, data.holiday,
    data.employees.map((p) => [p.id, p.name, p.role]), data.calendar.filter((e) => e.mine && e.end > data.now)])) return;
  const view = $("web-page"), scroll = view.scrollTop;
  view.replaceChildren(...intranetPage(page));
  view.scrollTop = scroll;
}

// --- the desktop: wallpaper for each company, and the lock screen
const WALLPAPERS = { pad: "Launch pad", sunset: "Sunset", blueprint: "Blueprint", aurora: "Aurora", plain: "Plain" };
const wallpaper = () => memory.get("wallpaper", {})[data?.key] ?? "pad";
function drawWallpaper() { document.body.dataset.wallpaper = wallpaper(); }
const autoLock = () => memory.get("auto-lock", true);
function closeDeskMenu() { $("desk-menu")?.remove(); }
function deskMenu(x, y) {
  closeDeskMenu();
  closeFlyout();
  const item = (name, action, checked) => el("button", { role: checked === undefined ? "menuitem" : "menuitemcheckbox", "aria-checked": checked === undefined ? null : String(checked), onclick: () => { closeDeskMenu(); action(); } }, name);
  const box = el("div", { id: "desk-menu", role: "menu" },
    el("h2", {}, `Wallpaper for ${data.company}`),
    ...Object.entries(WALLPAPERS).map(([id, name]) => item(name, () => { memory.set("wallpaper", { ...memory.get("wallpaper", {}), [data.key]: id }); drawWallpaper(); }, wallpaper() === id)),
    el("hr"),
    item("Lock after 5 quiet minutes", () => memory.set("auto-lock", !autoLock()), autoLock()),
    item("Lock now", lock));
  box.addEventListener("keydown", (k) => {
    const items = [...box.querySelectorAll("button")], now = items.indexOf(document.activeElement);
    if (k.key === "ArrowDown" || k.key === "ArrowUp") { k.preventDefault(); items.at((now + (k.key === "ArrowDown" ? 1 : -1)) % items.length).focus(); }
    if (k.key === "Escape" || k.key === "Tab") { k.preventDefault(); closeDeskMenu(); }
  });
  document.body.append(box);
  box.style.left = Math.max(4, Math.min(x, innerWidth - box.offsetWidth - 4)) + "px";
  box.style.top = Math.max(4, Math.min(y - (y > innerHeight - 70 ? box.offsetHeight : 0), innerHeight - box.offsetHeight - 4)) + "px";
  box.querySelector("button").focus();
}
document.addEventListener("contextmenu", (e) => { // only on the empty desktop; elsewhere the browser's own menu stays
  if (!data || !e.target.closest("#desktop, .wallpaper, body") || e.target.closest(".window, #taskbar, #start-menu, #flyout, #desk-menu, #entry, #lock, button, input, textarea")) return;
  e.preventDefault();
  deskMenu(e.clientX, e.clientY);
});
document.addEventListener("pointerdown", (e) => { if (!e.target.closest("#desk-menu")) closeDeskMenu(); });

// A screen saver, not security: any key or click opens it again. A dialog, so it lies on top of everything.
const IDLE = 5 * 60000;
let lastActive = Date.now();
function lock() {
  if (!data || $("lock")) return;
  closeFlyout();
  closeDeskMenu();
  menu(false);
  const screen = el("dialog", { id: "lock", "aria-label": "Locked", onclose: unlock, onclick: unlock, onkeydown: (e) => { e.preventDefault(); unlock(); } },
    el("p", { class: "time" }), el("p", { class: "date" }), el("p", { class: "mails" }), el("p", { class: "how", tabindex: "-1", autofocus: "" }, "Click or press a key to unlock"));
  document.body.append(screen);
  drawLock();
  screen.showModal();
}
function unlock() {
  $("lock")?.remove();
  lastActive = Date.now();
}
function drawLock() {
  if (!data || !$("lock")) return;
  const now = rightNow(), unread = data.mails.filter((m) => m.direction === "in" && !m.seen).length;
  $("lock").querySelector(".time").textContent = clock(now);
  $("lock").querySelector(".date").textContent = format(now, { weekday: "long", day: "numeric", month: "long" });
  $("lock").querySelector(".mails").textContent = unread ? `${unread} unread ${unread === 1 ? "mail" : "mails"}` : "";
}
for (const type of ["pointermove", "pointerdown", "keydown", "wheel", "touchstart"]) addEventListener(type, () => { lastActive = Date.now(); }, { capture: true, passive: true });
function idle() {
  // What you do inside the chat happens in Element's page, which this one can't see: never lock while you are in there.
  if (document.activeElement?.closest("#w-chat:not(.minimized)")) lastActive = Date.now();
  if (autoLock() && data && Date.now() - lastActive > IDLE) lock();
}

// --- chat: Element, on its own address. It is made once; a refresh must not reload it.
function drawChat(body) {
  if (!body.firstChild) body.append(el("iframe", { src: data.chat, title: "Chat", allow: "clipboard-read; clipboard-write; fullscreen; microphone; camera" }));
}

// --- mail
const initials = (name) => name.replace(/"[^"]*"/g, "").split(/\s+/).filter((w) => w && !w.endsWith(".")).map((w) => w[0]).filter((c, i, all) => i === 0 || i === all.length - 1).join("").toUpperCase();
const face = (name) => el("span", { class: "face", "aria-hidden": "true", color: COLORS[[...name].reduce((n, c) => (n * 31 + c.codePointAt(0)) % 9973, 7) % COLORS.length] }, initials(name));

function drawMail(body) {
  if (!body.firstChild) {
    body.append(
      el("div", { class: "tools" },
        el("button", { class: "plain back", onclick: () => pick(null) }, "Back"),
        el("button", { class: "primary", onclick: () => write({ to: [], cc: [], subject: "", body: "" }) }, "Write mail"),
        el("button", { class: "plain", id: "do-reply", onclick: reply }, "Reply"),
        el("button", { class: "plain", id: "do-reply-all", onclick: replyAll }, "Reply all"),
        el("button", { class: "plain", id: "do-forward", onclick: forward }, "Forward"),
        el("button", { class: "plain", id: "do-delete", onclick: remove }, "Delete"),
        data.can_away && el("button", { class: "plain", onclick: () => { setOpen("away", true); front("away"); } }, "Away message")),
      el("p", { class: "notice", id: "notice", hidden: "" }),
      el("p", { class: "notice", id: "away-notice", hidden: "" }),
      el("div", { class: "split", id: "split" },
        el("div", { class: "side" }, el("div", { class: "tabs", id: "tabs" }), el("div", { class: "list", id: "list" })),
        el("article", { class: "read", id: "read" })));
  }
  const mails = data.mails.filter((m) => m.direction === folder);
  if (current && !mails.some((m) => m.id === current)) current = null;
  $("notice").textContent = data.notice;
  $("notice").hidden = !data.notice;
  $("away-notice").hidden = !data.away;
  if (data.away) $("away-notice").textContent = (data.away.on ? "Your away message is on. " : `Your away message goes on ${awayDay(data.away.start)}. `) + `You are back on ${awayDay(data.away.back)}.` + (data.away.name ? ` ${data.away.name} stands in for you.` : "");
  $("split").classList.toggle("reading", !!current);
  if (changed("mail", [folder, current, day(data.now), mails.map((m) => [m.id, m.seen, m.subject])])) {
    const focused = document.activeElement?.dataset?.mail;
    $("tabs").replaceChildren(...[["in", "Inbox"], ["out", "Sent"]].map(([id, name]) => el("button", { "aria-pressed": String(folder === id), onclick: () => { folder = id; current = null; draw(); } }, name)));
    const scroll = $("list").scrollTop;
    $("list").replaceChildren(...(mails.length ? mails.map((m) => el("button", { class: "item" + (m.seen ? "" : " new"), "data-mail": m.id, "aria-current": String(m.id === current), onclick: () => pick(m.id) },
      face(m.name),
      el("div", {}, el("div", { class: "top" }, el("span", {}, m.direction === "out" ? names(m.to) : m.name), el("time", {}, shortTime(m.ts))), el("div", { class: "sub" }, m.subject)))) :
      [el("p", { class: "empty" }, folder === "in" ? "No mail yet. HR proposals and meeting notes will arrive here, and people write to you when something comes up. Files you ask for by mail come here too." : "You haven't sent anything yet.")]));
    $("list").scrollTop = scroll;
    if (focused) $("list").querySelector(`[data-mail="${focused}"]`)?.focus();
  }
  const mail = mails.find((m) => m.id === current);
  $("do-reply").disabled = !mail?.answerable;
  $("do-reply-all").disabled = !mail?.answerable || others(mail).length < 2;
  $("do-forward").disabled = $("do-delete").disabled = !mail;
  const earlier = mail ? data.mails.filter((m) => m.thread === mail.thread && m.id < mail.id) : [];
  if (changed("mail-read", [mail, earlier.map((m) => m.id)])) {
    const same = $("read").dataset.id === String(current);
    const scroll = same ? $("read").scrollTop : 0;
    $("read").replaceChildren(...(mail ? readMail(mail, earlier) : [el("p", { class: "hint" }, "Choose a mail to read it.")]));
    $("read").dataset.id = String(current);
    $("read").scrollTop = scroll;
  }
}
function readMail(m, earlier) {
  const mine = m.direction === "out";
  return [
    el("h3", {}, m.subject),
    el("div", { class: "from" }, face(m.name), el("div", {}, el("strong", {}, mine ? "To " + names(m.to) : m.name),
      el("small", {}, [!mine && m.role, longTime(m.ts)].filter(Boolean).join(", ")),
      el("small", {}, mine ? m.to.map((x) => x.email).filter(Boolean).join(", ") : m.email),
      !mine && (m.to.length > 1 || m.cc.length > 0) && el("small", {}, "To " + names(m.to)),
      m.cc.length > 0 && el("small", {}, "CC " + names(m.cc)))),
    el("div", { class: "text" }, m.body),
    m.file && el("div", { class: "file" }, el("span", {}, m.file),
      canShow(m.file) && el("button", { class: "primary", onclick: () => view({ place: "mail", id: m.id, name: m.file }) }, "Open"),
      el("a", { class: "plain", href: `/api/mail/${m.id}/file?c=${encodeURIComponent(data.key)}` }, "Download")),
    m.waiting && el("p", { class: "hint" }, m.back ? `${m.away} is out and answers after coming back on ${m.back}.` : "No answer yet."),
    ...m.asks.map((p) => el("div", { class: "ask" }, el("strong", {}, p.summary),
      el("span", {}, p.status === "pending" ? "Waiting for your answer. Reply to this mail." : p.status === "approved" ? "You approved this." : "This was declined."))),
    ...earlier.map((x) => el("div", { class: "earlier" }, el("strong", {}, x.direction === "out" ? "You" : x.name), ", " + longTime(x.ts), el("div", { class: "text" }, x.body))),
  ].filter(Boolean);
}
function pick(id) {
  current = id;
  const mail = data.mails.find((m) => m.id === id);
  if (mail && !mail.seen) {
    mail.seen = true;
    attempt(() => call(`/api/mail/${id}/seen`, {}));
  }
  draw();
}
const selected = () => data.mails.find((m) => m.id === current);
async function remove() {
  const id = current;
  if (await attempt(() => call(`/api/mail/${id}/delete`, {}))) {
    if (current === id) current = null;
    await attempt(refresh);
  }
}
const names = (list) => list.map((x) => (x.id === "player" ? "you" : x.name)).join(", ");
// Everyone on a mail apart from yourself: the sender first.
const others = (m) => [...(m.direction === "in" ? [{ id: m.person, name: m.name }] : []), ...m.to, ...m.cc].filter((x) => x.id !== "player");
function answer(m, to, cc) {
  write({ reply_to: m.id, to, cc, subject: /^re:/i.test(m.subject) ? m.subject : "Re: " + m.subject, body: "" });
}
function reply() {
  const m = selected();
  answer(m, m.direction === "in" ? [{ id: m.person, name: m.name }] : [...m.to], []);
}
function replyAll() {
  const m = selected();
  if (m.direction === "out") answer(m, [...m.to], [...m.cc]);
  else answer(m, [{ id: m.person, name: m.name }], [...m.to, ...m.cc].filter((x) => x.id !== "player"));
}
function forward() {
  const m = selected();
  const who = m.direction === "out" ? data.boss : m.name;
  write({ to: [], cc: [], subject: "Fwd: " + m.subject, body: `\n\n--- Forwarded mail from ${who}, ${longTime(m.ts)} ---\n${m.body}`, file: m.file ? { place: "mail", id: m.id, name: m.file } : null });
}

// --- employees
function drawEmployees(body) {
  if (!body.firstChild) {
    body.append(
      el("div", { class: "tools" },
        el("button", { class: "plain back", onclick: () => show(null) }, "Back"),
        el("input", { id: "search", type: "search", placeholder: "Search name or role", "aria-label": "Search employees", value: search, oninput: (e) => { search = e.target.value; draw(); } })),
      el("div", { class: "split", id: "staff" },
        el("div", { class: "side" }, el("p", { class: "count", id: "count" }), el("div", { class: "list", id: "staff-list" })),
        el("article", { class: "read", id: "profile" })));
  }
  const all = data.employees;
  const chosen = all.find((p) => p.id === person);
  if (!chosen) person = null;
  const words = search.trim().toLowerCase();
  const found = all.filter((p) => `${p.name} ${p.role}`.toLowerCase().includes(words));
  const unnamed = all.reduce((n, p) => n + (p.unnamed || 0), 0);
  $("staff").classList.toggle("reading", !!chosen);
  if (changed("employees", [person, words, unnamed, found.map((p) => [p.id, p.name, p.role, p.status])])) {
    const focused = document.activeElement?.dataset?.person;
    const scroll = $("staff-list").scrollTop;
    $("count").textContent = `${all.length + unnamed} ${all.length + unnamed === 1 ? "person" : "people"}` + (unnamed ? `, ${unnamed} of them not listed by name` : "");
    $("staff-list").replaceChildren(...(found.length ? found.map((p) => el("button", { class: "item", "data-person": p.id, "aria-current": String(p.id === person), onclick: () => show(p.id) },
      face(p.name),
      el("div", {}, el("div", { class: "top" }, el("span", {}, p.name), p.status && p.status !== "At work" && el("time", {}, p.status)), el("div", { class: "sub" }, p.role)))) :
      [el("p", { class: "empty" }, "Nobody by that name or role.")]));
    $("staff-list").scrollTop = scroll;
    if (focused) $("staff-list").querySelector(`[data-person="${focused}"]`)?.focus();
  }
  if (changed("employees-read", chosen || null)) {
    const same = $("profile").dataset.id === String(person);
    const scroll = same ? $("profile").scrollTop : 0;
    $("profile").replaceChildren(...(chosen ? profile(chosen) : [el("p", { class: "hint" }, "Choose someone to see their details.")]));
    $("profile").dataset.id = String(person);
    $("profile").scrollTop = scroll;
  }
}
function profile(p) {
  const date = (ts) => format(ts, { day: "numeric", month: "long", year: "numeric" });
  const facts = [
    ["Status", p.status && p.status + (p.back ? `, back ${p.back}` : "")],
    ["Reports to", p.manager],
    ["Direct reports", p.reports?.join(", ")],
    ["Team", p.team ? `${p.team} ${p.team === 1 ? "person" : "people"}. ${p.team_about}` : ""],
    ["Can make", p.skills],
    ["Salary", p.salary && `${number(p.salary)} a year`],
    ["Here since", p.hired && date(p.hired)],
    ["Last raise", "raised" in p && (p.raised ? date(p.raised) : "None yet")],
    ["Hours today", p.hours?.join(" to ")],
    ["Vacation days", p.pto && `${p.pto.left} of ${p.pto.total} left in ${p.pto.year}`],
    ["Time off", p.pto?.plans.join("; ")],
    ["E-mail", p.email],
    ["Channels", p.channels.join(", ")],
  ].filter(([, value]) => value);
  return [
    el("div", { class: "from" }, face(p.name), el("div", {}, el("h3", {}, p.name), el("small", {}, p.role))),
    p.mail && el("p", {}, el("button", { class: "primary", onclick: () => write({ to: [{ id: p.id, name: p.name }], cc: [], subject: "", body: "" }) }, "Write mail"),
      p.dm === false && el("button", { class: "plain", onclick: () => attempt(async () => { const { text } = await call("/api/dm", { person: p.id }); await refresh(); toast(text); }) }, "Open a private chat")),
    el("dl", {}, ...facts.flatMap(([name, value]) => [el("dt", {}, name), el("dd", {}, value)])),
    ...(p.proposals || []).map((summary) => el("div", { class: "ask" }, el("strong", {}, summary), el("span", {}, "Waiting for your answer. Reply to the mail about it."))),
    p.reviews && el("h4", {}, "Performance reviews"),
    p.reviews && !p.reviews.length && el("p", { class: "hint" }, "Not reviewed yet."),
    ...(p.reviews || []).map((r) => el("div", { class: "earlier" }, el("strong", {}, `${r.rating} of 5`), ", " + date(r.ts),
      el("p", {}, "Strengths: " + r.strengths), el("p", {}, "To improve: " + r.improve))),
  ].filter(Boolean);
}
function show(id) {
  person = id;
  draw();
}

// --- the company tree: who works for whom, and on what
const TREE_SHOW = { all: "Everyone", busy: "Who has work", trouble: "Stuck, late or waiting for you", out: "Who is out" };
const isStuck = (p) => p.work.some((x) => x.status === "stuck");
const waitsForYou = (p) => p.work.some((x) => x.status === "waiting");
const isLate = (p) => p.work.some((x) => x.late);
function treeTags(p) {
  return [waitsForYou(p) && ["Waits for you", "#a5301b"], isStuck(p) && ["Stuck", "#b04a12"], isLate(p) && ["Late", "#8a5a12"], p.out && [`Out until ${p.out}`, "#52606f"]].filter(Boolean).map(tag);
}
function drawTree(body) {
  if (!body.firstChild) {
    const show = el("select", { id: "tree-show", "aria-label": "Who to show", onchange: () => { treeShow = show.value; draw(); } }, ...Object.entries(TREE_SHOW).map(([value, name]) => el("option", { value }, name)));
    show.value = treeShow;
    body.append(
      el("div", { class: "tools" },
        el("button", { class: "plain back", onclick: () => pickBranch(null) }, "Back"),
        el("input", { id: "tree-search", type: "search", placeholder: "Search a person, role or work", "aria-label": "Search the tree", value: treeSearch, oninput: (e) => { treeSearch = e.target.value; draw(); } }),
        show,
        el("button", { class: "plain", id: "tree-fold", onclick: foldAll })),
      el("div", { class: "split", id: "tree" },
        el("div", { class: "side" }, el("p", { class: "count", id: "tree-count" }), el("div", { class: "list", id: "tree-list" })),
        el("article", { class: "read", id: "tree-read" })));
    delete drawn.tree;
    delete drawn["tree-read"];
  }
  const people = data.tree.filter((p) => p.id), top = data.tree.find((p) => !p.id);
  if (branch && !people.some((p) => p.id === branch)) branch = null;
  $("tree").classList.toggle("reading", !!branch);
  const words = treeSearch.trim().toLowerCase();
  if (changed("tree", [data.tree, branch, words, treeShow, [...folded]])) {
    const below = (id) => people.filter((p) => p.up === id);
    const everyone = (p, seen = new Set()) => (seen.has(p.id) ? [] : (seen.add(p.id), [p, ...below(p.id).flatMap((x) => everyone(x, seen))]));
    const fits = (p) => ({ all: true, busy: p.work.length > 0, trouble: isStuck(p) || waitsForYou(p) || isLate(p), out: !!p.out })[treeShow]
      && `${p.name} ${p.role} ${p.work.map((x) => x.title).join(" ")}`.toLowerCase().includes(words);
    const looking = words || treeShow !== "all";
    const many = (n, one, more) => `${n} ${n === 1 ? one : more}`;
    const node = (p) => {
      const under = below(p.id), all = everyone(p).slice(1);
      if (looking && !fits(p) && !all.some(fits)) return null; // whoever leads to a match stays, or you can't see where it belongs
      const shut = !looking && folded.has(p.id);
      const inside = shut && [many(all.length, "person", "people"), all.some(isStuck) && many(all.filter(isStuck).length, "stuck", "stuck"), all.some((x) => x.out) && many(all.filter((x) => x.out).length, "out", "out")].filter(Boolean).join(", ");
      const kids = [...under.map(node), ...(looking ? [] : [...p.coming.map(soon), p.unnamed > 0 && soon(`${many(p.unnamed, "more person", "more people")}, not introduced yet`)])].filter(Boolean);
      const hasKids = under.length > 0 || p.coming.length > 0 || p.unnamed > 0;
      return el("li", {},
        el("div", { class: "leaf" + (looking && !fits(p) ? " dim" : "") },
          hasKids && !looking ? el("button", { class: "fold", "data-fold": p.id, "aria-expanded": String(!shut), "aria-label": `${shut ? "Show" : "Hide"} the people of ${p.name}`, onclick: () => fold(p.id) }, icon(shut ? "M9 6l6 6-6 6" : "M6 9l6 6 6-6", 18)) : el("span", { class: "fold" }),
          el("button", { class: "item", "data-branch": p.id, "aria-current": String(p.id === branch), onclick: () => pickBranch(p.id) },
            face(p.name),
            el("div", {}, el("div", { class: "who" }, el("strong", {}, p.name), ...treeTags(p)), el("div", { class: "sub" }, p.role),
              ...p.work.slice(0, 2).map((x) => el("div", { class: "doing" }, el("span", {}, x.title), el("span", {}, `${x.progress}%`))),
              p.work.length > 2 && el("div", { class: "sub" }, `and ${p.work.length - 2} more`),
              inside && el("div", { class: "sub" }, inside)))),
        !shut && kids.length > 0 && el("ul", {}, ...kids));
    };
    const soon = (text) => el("li", {}, el("div", { class: "leaf soon" }, el("span", { class: "fold" }), text));
    const roots = [...below(null).map(node), ...(looking ? [] : top.coming.map(soon))].filter(Boolean);
    const list = $("tree-list"), scroll = list.scrollTop, at = document.activeElement?.dataset;
    const [focused, foldedHere] = [at?.branch, at?.fold];
    const n = (test) => people.filter(test).length;
    $("tree-count").textContent = [many(people.length, "person", "people"), `${n((p) => p.work.length)} with work`, `${n(isStuck)} stuck`, `${n((p) => p.out)} out`].join(", ");
    $("tree-fold").textContent = folded.size ? "Unfold all" : "Fold all";
    $("tree-fold").disabled = !!looking;
    list.replaceChildren(roots.length ? el("ul", { class: "company" }, el("li", {}, el("div", { class: "leaf you" }, el("span", { class: "fold" }), face(data.boss), el("div", {}, el("strong", {}, "You"), el("div", { class: "sub" }, data.boss))), el("ul", {}, ...roots)))
      : el("p", { class: "empty" }, words ? "Nobody matches that." : { busy: "Nobody has work right now. Tell a supervisor what you want done.", trouble: "Nothing is stuck, late or waiting for you.", out: "Everyone is in." }[treeShow] || "Nobody works here."));
    list.scrollTop = scroll;
    if (focused) list.querySelector(`[data-branch="${focused}"]`)?.focus();
    if (foldedHere) list.querySelector(`[data-fold="${foldedHere}"]`)?.focus();
  }
  const p = people.find((x) => x.id === branch);
  if (changed("tree-read", [p, p && people.filter((x) => x.up === p.id)])) {
    const read = $("tree-read"), scroll = read.dataset.id === String(branch) ? read.scrollTop : 0;
    read.replaceChildren(...(p ? readBranch(p, people) : [el("p", { class: "hint" }, "Choose someone to see what they are working on.")]));
    read.dataset.id = String(branch);
    read.scrollTop = scroll;
  }
}
function readBranch(p, people) {
  const up = people.find((x) => x.id === p.up), under = people.filter((x) => x.up === p.id), file = data.employees.find((x) => x.id === p.id);
  const link = (x) => el("button", { class: "link", onclick: () => pickBranch(x.id) }, x.name);
  return [
    el("div", { class: "from" }, face(p.name), el("div", {}, el("h3", {}, p.name), el("small", {}, p.role))),
    treeTags(p).length > 0 && el("div", { class: "marks" }, ...treeTags(p)),
    el("dl", {}, el("dt", {}, "Works for"), el("dd", {}, up ? link(up) : "You"),
      under.length > 0 && [el("dt", {}, "Their people"), el("dd", { class: "links" }, ...under.map(link))],
      p.coming.length > 0 && [el("dt", {}, "Coming"), el("dd", {}, ...p.coming.map((x) => el("div", {}, x)))]),
    el("h4", {}, "Working on"),
    p.work.length ? el("div", { class: "tree" }, ...p.work.map((x) => el("div", { class: "task" },
      el("div", { class: "marks" }, el("div", {}, el("strong", {}, x.title), el("small", {}, [x.kind === "project" ? `Project for ${x.by}` : x.own ? "Their own idea" : `For ${x.by}`, until(x)].join(". "))), tag(STATES[x.status])),
      bar(x),
      x.problem && el("p", { class: "problem" }, (x.status === "waiting" ? "Your decision: " : "Stuck on: ") + x.problem),
      x.last && !(x.problem && x.last.includes(x.problem)) && el("p", {}, x.last),
      x.shared && el("p", { class: "hint" }, "Divided among several people."))))
      : el("p", { class: "hint" }, "Nothing that is being kept track of right now."),
    el("p", { class: "buttons" },
      file?.mail && el("button", { class: "primary", onclick: () => write({ to: [{ id: p.id, name: p.name }], cc: [], subject: "", body: "" }) }, "Write mail"),
      file && el("button", { class: "plain", onclick: () => { person = p.id; setOpen("employees", true); } }, "Show in Employees")),
  ].filter(Boolean);
}
function pickBranch(id) {
  branch = id;
  draw();
}
function fold(id) {
  if (!folded.delete(id)) folded.add(id);
  memory.set("folded", [...folded]);
  draw();
}
function foldAll() {
  folded = folded.size ? new Set() : new Set(data.tree.filter((p) => data.tree.some((x) => x.id && x.up === p.id)).map((p) => p.id).filter(Boolean));
  memory.set("folded", [...folded]);
  draw();
}

// --- files: everything you were given, in the chat or by mail, as folders to walk through
// A folder is "" (the company), "all", "doc", "sheet", "outside", "people" or "people/<name>".
const FOLDERS = { all: "Recent files", doc: "Documents", sheet: "Spreadsheets", outside: "From outside", people: "People" };
const TYPES = { doc: "Word document", sheet: "Excel workbook", outside: "Outside letter" };
const LIVE = { zip: "Website or folder", html: "Web page", htm: "Web page", svg: "Drawing", png: "Picture", jpg: "Picture", jpeg: "Picture", gif: "Picture", webp: "Picture", avif: "Picture",
  pptx: "Presentation", mp3: "Sound", wav: "Sound", ogg: "Sound", m4a: "Sound", mp4: "Film", webm: "Film" };
const typeOf = (f) => (f.outside ? TYPES.outside : { docx: TYPES.doc, xlsx: TYPES.sheet, pdf: "PDF file", csv: "CSV file", ...LIVE }[f.name.split(".").pop().toLowerCase()] || "Text file");
const COLUMNS = { name: "Name", from: "From", ts: "Date", type: "Type", size: "Size" };
const kindOf = (f) => (f.outside ? "outside" : /\.(xls[xm]|csv|tsv)$/i.test(f.name) ? "sheet" : "doc");
const fileKey = (f) => (f.root ? "root" + f.root : f.place + f.id); // the same file when it has changed
const size = (n) => (n < 1024 * 1024 ? `${Math.max(1, Math.round(n / 1024))} KB` : `${(n / 1024 / 1024).toFixed(1)} MB`);
const fileDate = (ts) => format(ts, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
const ART = {
  folder: [["M2 6a2 2 0 0 1 2-2h5l2.500 2.500H20a2 2 0 0 1 2 2V18a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2z", "#d9981e"], ["M2 10h20v8a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2z", "#f6c657"]],
  doc: [["M5 1.500h10l5 5v16H5z", "#fff", "#1c56bd"], ["M15 1.500l5 5h-5z", "#1c56bd"], ["M8 10.500h9v1.500H8zM8 14h9v1.500H8zM8 17.500h6V19H8z", "#1c56bd"]],
  sheet: [["M5 1.500h10l5 5v16H5z", "#fff", "#23744a"], ["M15 1.500l5 5h-5z", "#23744a"], ["M8 10h9v9H8zM9.200 11.200v2.200h2.700v-2.200zM13.100 11.200v2.200h2.700v-2.200zM9.200 15v2.800h2.700V15zM13.100 15v2.800h2.700V15z", "#23744a"]],
  outside: [["M2 5h20v14H2z", "#fff", "#a34a22"], ["M2 5h20l-10 8z", "#a34a22"]],
};
function art(kind, px) {
  const svg = icon("", px);
  svg.setAttribute("stroke", "none");
  svg.replaceChildren(...ART[kind].map(([d, fill, stroke]) => {
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    for (const [k, v] of Object.entries({ d, fill, "fill-rule": "evenodd", ...(stroke ? { stroke, "stroke-width": 1.2 } : {}) })) path.setAttribute(k, v);
    return path;
  }));
  return svg;
}

const here = () => trail[step];
const folderName = (at) => (at === "" ? data.company : at.startsWith("people/") ? at.slice(7) : FOLDERS[at]);
const above = (at) => (at === "" ? null : at.startsWith("people/") ? "people" : "");
const authors = () => [...new Set(data.files.filter((f) => !f.outside).map((f) => f.from))].sort((a, b) => a.localeCompare(b));
const insideFolder = (f, at) => ["", "all", "people"].includes(at) || (at.startsWith("people/") ? !f.outside && f.from === at.slice(7) : kindOf(f) === at);
function foldersIn(at) {
  if (at === "") return Object.keys(FOLDERS);
  return at === "people" ? authors().map((name) => "people/" + name) : [];
}
function goTo(at, afresh) {
  trail = afresh ? [at] : [...trail.slice(0, step + 1), at];
  step = trail.length - 1;
  arrived();
}
function walk(n) { // back and forward
  if (trail[step + n] === undefined) return;
  step += n;
  arrived();
}
function arrived() {
  chosenFile = null;
  fileSearch = "";
  if ($("file-search")) $("file-search").value = "";
  draw();
}
function sorted(files) {
  const value = { name: (f) => f.name, from: (f) => f.from, ts: (f) => f.ts, type: (f) => TYPES[kindOf(f)], size: (f) => f.size }[fileSort.by] ?? ((f) => f.ts);
  const compare = (a, b) => (typeof a === "string" ? a.localeCompare(b, "en", { numeric: true, sensitivity: "base" }) : a - b);
  return [...files].sort((a, b) => (fileSort.down ? -1 : 1) * compare(value(a), value(b)) || b.ts - a.ts);
}
function sortBy(by) {
  fileSort = { by, down: fileSort.by === by ? !fileSort.down : by === "ts" || by === "size" };
  memory.set("file-sort", fileSort);
  draw();
}
function setView(view) {
  memory.set("file-view", fileView = view);
  draw();
}
function openEntry(key) { // a folder opens, and so does a file
  if (key.startsWith("folder:")) { goTo(key.slice(7)); $("file-list").querySelector(".entry")?.focus(); return; }
  const f = data.files.find((x) => fileKey(x) === key);
  if (f) openFile(f);
}
const canShow = (name) => /\.(pdf|docx|docm|xlsx|xlsm|csv|tsv|txt|md|log|json|ya?ml|xml|html?|ini|py|js|css|sql|srt|eml)$/i.test(name); // as in engine/pages.py and grid.py
const siteOf = (f) => data.sites.find((s) => s.place === f.place && s.id === f.id); // the newest version; an earlier one opens in the document window
const openFile = (f) => (siteOf(f) ? openSite(siteOf(f).address) : f.live ? viewLive(f) : canShow(f.name) ? view(f) : download(f, f.name));
const fileUrl = (f) => `/api/files/${f.place}/${f.id}`;
const download = (f, name) => el("a", { href: `${fileUrl(f)}?c=${encodeURIComponent(data.key)}`, download: name }).click();
const changedBy = (f) => (f.versions.length > 1 ? `Version ${f.versions[0].version}, changed by ${f.versions[0].by}, ${fileDate(f.versions[0].ts)}. ` : "");
function shareFile(f) {
  attempt(async () => {
    await call(fileUrl(f) + "/share", { shared: !f.shared });
    await refresh();
    toast(f.shared ? `Only the people who were given ${f.name} can open it now.` : `Everyone in the company can open and change ${f.name} now.`);
  });
}
function replaceFile(f) { // you changed it on your own computer
  const chooser = el("input", { type: "file", accept: "." + f.name.split(".").pop(), onchange: () => {
    const file = chooser.files[0];
    if (!file) return;
    if (file.size > MAX_FILE) { toast("That file is too big (at most 10 MB)."); return; }
    const reader = new FileReader();
    reader.onload = () => attempt(async () => {
      await call(fileUrl(f) + "/replace", { name: file.name, data: reader.result.split(",")[1] || "" });
      await refresh();
      toast(`Everyone who has ${f.name} now has your version.`);
    });
    reader.onerror = () => toast("That file could not be opened.");
    reader.readAsDataURL(file);
  } });
  chooser.click();
}
const mailOf = (f) => (f?.place === "mail" ? data.mails.find((m) => m.id === f.id) : null);
function showMail(m) {
  folder = "in";
  setOpen("mail", true);
  pick(m.id);
}
function choose(key, focus) {
  chosenFile = key;
  const entries = [...$("file-list").querySelectorAll(".entry")];
  const at = entries.find((x) => x.dataset.key === key);
  for (const x of entries) {
    x.setAttribute("aria-current", String(x === at));
    x.tabIndex = x === (at ?? entries[0]) ? 0 : -1;
  }
  if (focus) at?.focus();
  drawFileInfo();
}
function fileKeys(e) {
  if (e.altKey && (e.key === "ArrowLeft" || e.key === "ArrowRight")) { e.preventDefault(); walk(e.key === "ArrowLeft" ? -1 : 1); return; }
  if (e.altKey || e.ctrlKey || e.metaKey) return;
  const entries = [...$("file-list").querySelectorAll(".entry")];
  const now = entries.indexOf(e.target.closest(".entry"));
  if (now < 0) return;
  if (e.key === "Enter") { e.preventDefault(); openEntry(entries[now].dataset.key); return; }
  if (e.key === "Backspace") { e.preventDefault(); walk(-1); return; }
  const icons = fileView === "icons";
  const across = icons ? entries.filter((x) => x.offsetTop === entries[0].offsetTop).length : 1;
  const next = { ArrowDown: now + across, ArrowUp: now - across, ArrowRight: icons ? now + 1 : now, ArrowLeft: icons ? now - 1 : now, Home: 0, End: entries.length - 1 }[e.key];
  if (next === undefined) return;
  e.preventDefault();
  if (entries[next]) choose(entries[next].dataset.key, true);
}
function closeFileMenu() { $("file-menu")?.remove(); }
function fileMenu(e) {
  const entry = e.target.closest(".entry");
  if (!entry) return;
  e.preventDefault();
  closeFileMenu();
  const key = entry.dataset.key;
  choose(key, true);
  const f = data.files.find((x) => fileKey(x) === key);
  const m = mailOf(f);
  const item = (name, action) => el("button", { role: "menuitem", onclick: () => { closeFileMenu(); action(); } }, name);
  const box = el("div", { id: "file-menu", role: "menu" },
    (!f || f.live || canShow(f.name)) && item("Open", () => openEntry(key)),
    f && item("Download", () => download(f, f.name)),
    f && item("Send by mail", () => write({ to: [], cc: [], subject: f.title || f.name, body: "", file: { place: f.place, id: f.id, name: f.name } })),
    f?.root && !f.outside && item("Upload a new version", () => replaceFile(f)),
    f?.root && item(f.shared ? "Stop sharing with everyone" : "Share with everyone", () => shareFile(f)),
    ...(f ? f.versions.slice(1, 6).map((v) => item(`Version ${v.version}, ${fileDate(v.ts)}`, () => (canShow(f.name) ? view({ ...v, name: f.name, version: v.version }) : download(v, "")))) : []),
    m && item("Show the mail", () => showMail(m)),
    f && !f.outside && here() !== "people/" + f.from && item(`More from ${f.from}`, () => goTo("people/" + f.from)));
  box.addEventListener("keydown", (k) => {
    const items = [...box.children], now = items.indexOf(document.activeElement);
    if (k.key === "ArrowDown" || k.key === "ArrowUp") { k.preventDefault(); items.at((now + (k.key === "ArrowDown" ? 1 : -1)) % items.length).focus(); }
    if (k.key === "Escape" || k.key === "Tab") { k.preventDefault(); closeFileMenu(); choose(key, true); }
  });
  document.body.append(box);
  const from = entry.getBoundingClientRect(); // the menu key gives no useful position
  const x = e.clientX || from.left + 40, y = e.clientY || from.top + 20;
  box.style.left = Math.max(4, Math.min(x, innerWidth - box.offsetWidth - 4)) + "px";
  box.style.top = Math.max(4, Math.min(y, innerHeight - box.offsetHeight - 4)) + "px";
  box.firstChild.focus();
}
document.addEventListener("pointerdown", (e) => { if (!e.target.closest("#file-menu")) closeFileMenu(); });

function drawFiles(body) {
  if (!body.firstChild) {
    const move = (id, label, path, action) => el("button", { class: "nav", id, "aria-label": label, title: label, onclick: action }, icon(path));
    const view = (id, label, path) => el("button", { class: "nav", "data-view": id, "aria-label": label, title: label, onclick: () => setView(id) }, icon(path));
    const list = el("div", { class: "entries", id: "file-list" });
    list.addEventListener("click", (e) => {
      const key = e.target.closest(".entry")?.dataset.key;
      if (!key && e.target.closest(".cols")) return;
      if (key?.startsWith("folder:") && e.pointerType === "touch") openEntry(key); // there is no double click with a finger
      else choose(key ?? null);
    });
    list.addEventListener("dblclick", (e) => { const entry = e.target.closest(".entry"); if (entry) openEntry(entry.dataset.key); });
    list.addEventListener("contextmenu", fileMenu);
    list.addEventListener("keydown", fileKeys);
    body.append(
      el("div", { class: "tools explorer" },
        move("file-back", "Back", "M20 12H4M11 5l-7 7 7 7", () => walk(-1)),
        move("file-forward", "Forward", "M4 12h16M13 5l7 7-7 7", () => walk(1)),
        move("file-up", "Up one folder", "M12 20V4M5 11l7-7 7 7", () => { if (above(here()) !== null) goTo(above(here())); }),
        el("nav", { class: "path", id: "file-path", "aria-label": "Folder" }),
        el("input", { type: "search", id: "file-search", "aria-label": "Search in this folder", value: fileSearch, oninput: (e) => { fileSearch = e.target.value; chosenFile = null; draw(); } }),
        el("div", { class: "views", id: "file-views" }, view("details", "Details", "M4 6h16M4 12h16M4 18h16"), view("icons", "Large icons", "M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z"))),
      el("div", { class: "split" }, el("nav", { class: "places", id: "file-places", "aria-label": "Folders" }), list),
      el("div", { class: "fileinfo", id: "file-info" }));
    delete drawn.files;
    delete drawn["files-read"];
  }
  const at = here(), words = fileSearch.trim().toLowerCase();
  const folders = words ? [] : foldersIn(at);
  const listed = words || (at !== "" && at !== "people");
  const files = sorted(listed ? data.files.filter((f) => insideFolder(f, at) && `${f.name} ${f.title} ${f.from}`.toLowerCase().includes(words)) : []);
  if (chosenFile && ![...folders.map((x) => "folder:" + x), ...files.map(fileKey)].includes(chosenFile)) chosenFile = null;
  if (changed("files", [data.key, data.company, trail, step, words, day(data.now), files, folders, authors(), data.files.length, fileView, fileSort])) {
    $("file-back").disabled = step === 0;
    $("file-forward").disabled = step === trail.length - 1;
    $("file-up").disabled = above(at) === null;
    $("file-search").placeholder = `Search ${folderName(at)}`;
    for (const b of $("file-views").children) b.setAttribute("aria-pressed", String(b.dataset.view === fileView));

    const path = [];
    for (let x = at; x !== null; x = above(x)) path.unshift(x);
    $("file-path").replaceChildren(...path.flatMap((x, i) => [i > 0 && el("span", { "aria-hidden": "true" }, "›"), el("button", { "aria-current": x === at ? "page" : null, onclick: () => { if (x !== here()) goTo(x); } }, folderName(x))]).filter(Boolean));
    const focusedPlace = document.activeElement?.dataset?.place;
    $("file-places").replaceChildren(...["", ...Object.keys(FOLDERS), ...authors().map((name) => "people/" + name)].map((x) =>
      el("button", { "data-place": x, class: x === "" ? "" : x.startsWith("people/") ? "deeper" : "deep", "aria-current": String(x === at), onclick: () => { if (x !== here()) goTo(x); } }, art("folder", 18), el("span", {}, folderName(x)))));
    if (focusedPlace !== undefined) [...$("file-places").children].find((x) => x.dataset.place === focusedPlace)?.focus();

    const list = $("file-list"), scroll = list.dataset.at === at ? list.scrollTop : 0;
    const focused = document.activeElement?.closest?.("#file-list .entry")?.dataset.key, focusedSort = document.activeElement?.dataset?.sort;
    const icons = fileView === "icons", px = icons ? 56 : 22;
    const count = (x) => data.files.filter((f) => insideFolder(f, x)).length;
    const entry = (key, picture, name, ...cells) => el("button", { class: "entry", "data-key": key, title: name }, picture, el("span", { class: "called" }, name), ...(icons ? [] : cells));
    const cell = (name, text) => el("span", { class: "c-" + name }, text);
    const rows = [
      ...folders.map((x) => entry("folder:" + x, art("folder", px), folderName(x), cell("from", ""), cell("ts", ""), cell("type", "Folder"), cell("size", x === "people" ? "" : `${count(x)} ${count(x) === 1 ? "file" : "files"}`))),
      ...files.map((f) => entry(fileKey(f), art(kindOf(f), px), f.name, cell("from", f.from), cell("ts", fileDate(f.ts)), cell("type", typeOf(f)), cell("size", size(f.size)))),
    ];
    const heads = !icons && rows.length && el("div", { class: "cols" }, ...Object.entries(COLUMNS).map(([id, name]) => {
      const on = fileSort.by === id;
      return el("button", { class: "c-" + id, "data-sort": id, "aria-label": `Sort by ${name.toLowerCase()}${on ? (fileSort.down ? ", now descending" : ", now ascending") : ""}`, onclick: () => sortBy(id) }, name, on && icon(fileSort.down ? "M6 9l6 6 6-6" : "M6 15l6-6 6 6", 14));
    }));
    const nothing = words ? "Nothing in this folder matches your search." : data.files.length ? "This folder is empty." : "No files yet. Ask someone for a document or a spreadsheet, in the chat or by mail, and it will be kept here.";
    list.className = "entries " + fileView;
    list.dataset.at = at;
    list.replaceChildren(...(rows.length ? [heads, ...rows].filter(Boolean) : [el("p", { class: "empty" }, nothing)]));
    list.scrollTop = scroll;
    choose(chosenFile);
    if (focused) [...list.querySelectorAll(".entry")].find((x) => x.dataset.key === focused)?.focus();
    if (focusedSort) list.querySelector(`[data-sort="${focusedSort}"]`)?.focus();
  }
  drawFileInfo();
}
function drawFileInfo() { // the bar at the bottom: what is selected, or how much there is
  const f = data.files.find((x) => fileKey(x) === chosenFile), m = mailOf(f);
  const count = $("file-list").querySelectorAll(".entry").length;
  if (!changed("files-read", [data.key, f, !!m, count])) return;
  $("file-info").replaceChildren(...(f ? [
    art(kindOf(f), 40),
    el("div", {}, el("strong", {}, f.title || f.name), el("span", {}, `From ${f.from}, ${(f.versions.at(-1) || f).place === "mail" ? "by mail" : "in the chat"}, ${fileDate((f.versions.at(-1) || f).ts)}. ${changedBy(f)}${f.shared ? "Shared with everyone. " : ""}${typeOf(f)}, ${size(f.size)}`)),
    m && el("button", { class: "plain", onclick: () => showMail(m) }, "Show the mail"),
    (f.live || canShow(f.name)) && el("button", { class: "plain", onclick: () => download(f, f.name) }, "Download"),
    el("button", { class: "primary", onclick: () => openEntry(fileKey(f)) }, f.live || canShow(f.name) ? "Open" : "Download"),
  ].filter(Boolean) : [el("span", {}, `${count} ${count === 1 ? "item" : "items"}`)]));
}

// --- the document window: a file as it looks on paper. The bot makes pictures of the pages, so it looks the same everywhere.
async function view(f) {
  const asked = viewing = { key: data.key, place: f.place, id: f.id, name: f.name, version: f.version };
  delete drawn.viewer;
  if (minimized.has("viewer")) setMinimized("viewer", false);
  setOpen("viewer", true);
  try {
    Object.assign(asked, await call(`${fileUrl(f)}/pages`));
  } catch (e) {
    asked.error = e.message;
  }
  if (viewing === asked) draw();
}
async function viewLive(f) { // something that was made here: a website, a drawing, a game. It runs in a sandbox of its own.
  const asked = viewing = { key: data.key, place: f.place, id: f.id, name: f.name, live: true };
  delete drawn.viewer;
  if (minimized.has("viewer")) setMinimized("viewer", false);
  setOpen("viewer", true);
  try {
    Object.assign(asked, await call(`${fileUrl(f)}/live`));
  } catch (e) {
    asked.error = e.message;
  }
  if (viewing === asked) draw();
}
function drawLive(body) {
  if (!changed("viewer", ["live", viewing.key, viewing.place, viewing.id, viewing.base, viewing.entry, viewing.error])) return;
  body.dataset.live = "1";
  const at = (name) => viewing.base + name.split("/").map(encodeURIComponent).join("/");
  const looks = (name) => /\.(html?|svg|png|jpe?g|gif|webp|avif|mp3|wav|ogg|m4a|mp4|webm|txt|md|json|css|js|py|csv)$/i.test(name);
  const show = (name) => { viewing.entry = name; draw(); };
  body.replaceChildren(...[
    el("div", { class: "tools paper-tools" },
      viewing.files?.length > 1 && viewing.entry && el("button", { class: "plain", onclick: () => show("") }, "All files"),
      el("span", {}, viewing.entry && viewing.files.length > 1 ? viewing.entry : ""),
      viewing.entry && el("a", { class: "plain", href: at(viewing.entry), target: "_blank", rel: "noopener noreferrer" }, "Open in a new tab"),
      el("button", { class: "plain", onclick: () => download(viewing, viewing.name) }, "Download")),
    viewing.entry ? el("iframe", { class: "live", src: at(viewing.entry), title: viewing.name, sandbox: "allow-scripts allow-forms allow-modals allow-popups allow-pointer-lock allow-downloads" })
      : viewing.files ? el("ul", { class: "live-files" }, ...viewing.files.map((name) => el("li", {}, looks(name) ? el("button", { class: "plain", onclick: () => show(name) }, name) : name)))
        : el("p", { class: "empty" }, viewing.error || "Opening..."),
  ]);
}
function zoom(to) {
  memory.set("page-zoom", pageZoom = Math.min(3, Math.max(.5, to)));
  draw();
}
function drawViewer(body) {
  $("w-viewer").querySelector("h2").textContent = viewing.name + (viewing.version ? ` (version ${viewing.version})` : "");
  if (viewing.live) { drawLive(body); return; }
  if (body.dataset.live) { body.replaceChildren(); delete body.dataset.live; }
  if (!body.firstChild) {
    const tool = (label, path, action) => el("button", { class: "nav", "aria-label": label, title: label, onclick: action }, icon(path));
    const sheets = el("div", { class: "sheets", id: "sheets", tabindex: "0", role: "region", "aria-label": "Pages" });
    sheets.addEventListener("scroll", countPages, { passive: true });
    body.append(el("div", { class: "tools paper-tools" },
      el("span", { id: "page-count", role: "status" }),
      tool("Smaller", "M5 12h14", () => zoom(pageZoom / 1.25)),
      el("button", { class: "plain", id: "page-zoom", title: "Back to 100%", onclick: () => zoom(1) }),
      tool("Larger", "M5 12h14M12 5v14", () => zoom(pageZoom * 1.25)),
      el("button", { class: "plain", onclick: () => download(viewing, viewing.name) }, "Download")), sheets, el("div", { class: "sheet-tabs", id: "sheet-tabs", role: "tablist", "aria-label": "Sheets", hidden: "" }));
    delete drawn.viewer;
  }
  const sheets = $("sheets");
  if (changed("viewer", [viewing.key, viewing.place, viewing.id, viewing.mark, viewing.error, viewing.tab])) {
    $("sheet-tabs").hidden = !viewing.sheets;
    sheets.classList.toggle("grid", !!viewing.sheets);
    if (viewing.sheets) { drawSheet(sheets); sheets.scrollTo(0, 0); }
    else {
    sheets.replaceChildren(...(viewing.pages || []).map(([w, h], i) => el("img", { width: w, height: h, loading: i ? "lazy" : null, alt: `Page ${i + 1} of ${viewing.pages.length}`,
      src: `${fileUrl(viewing)}/pages/${i}?c=${encodeURIComponent(viewing.key)}&w=1600&m=${viewing.mark}` })));
    if (!viewing.pages) sheets.append(el("p", { class: "empty" }, viewing.error || "Opening..."));
    sheets.scrollTop = 0;
    }
  }
  const middle = (sheets.scrollTop + sheets.clientHeight / 2) / Math.max(1, sheets.scrollHeight), before = sheets.style.getPropertyValue("--zoom");
  sheets.style.setProperty("--zoom", pageZoom);
  if (before && before !== String(pageZoom)) sheets.scrollTop = middle * sheets.scrollHeight - sheets.clientHeight / 2; // keep looking at the same place
  $("page-zoom").textContent = `${Math.round(pageZoom * 100)}%`;
  countPages();
}
const letters = (i) => (i >= 26 ? letters(Math.floor(i / 26) - 1) : "") + String.fromCharCode(65 + (i % 26));
function drawSheet(box) { // a spreadsheet: a grid, with the names of its sheets at the bottom
  const at = viewing.tab || 0, sheet = viewing.sheets[at];
  $("sheet-tabs").replaceChildren(...viewing.sheets.map((s, i) => el("button", { role: "tab", "aria-selected": String(i === at), onclick: () => { viewing.tab = i; draw(); } }, s.name)));
  const wide = Math.max(8, sheet.widths.length), table = el("table"), cols = el("colgroup", {}, el("col"));
  cols.firstChild.style.width = "3.2em";
  let total = 3.2;
  for (let i = 0; i < wide; i++) {
    const col = el("col"), w = (sheet.widths[i] || 10) * .58 + .6;
    col.style.width = w + "em";
    total += w;
    cols.append(col);
  }
  table.style.width = total + "em";
  const head = el("thead", {}, el("tr", {}, el("th"), ...Array.from({ length: wide }, (_, i) => el("th", { scope: "col" }, letters(i)))));
  const rows = Array.from({ length: Math.max(sheet.rows.length, 20) }, (_, y) => {
    const cells = sheet.rows[y] || [], tr = el("tr", {}, el("th", { scope: "row" }, String(y + 1)));
    for (let x = 0; x < wide; x++) {
      const c = cells[x];
      if (c === null) continue; // under a cell that spreads over it
      const td = el("td", { rowspan: c?.s?.[0], colspan: c?.s?.[1] }, c?.t || "");
      if (c) Object.assign(td.style, { fontWeight: c.b ? 700 : "", fontStyle: c.i ? "italic" : "", textAlign: c.r || "", color: c.c || "", background: c.f || "" });
      if (c?.t && !c.r && !c.s && cells.slice(x + 1).every((n) => !n) && c.t.length > sheet.widths[x]) td.className = "over"; // nothing beside it: it runs on, as in Excel
      if (x === 0 && y === 0 && sheet.logo && !c) td.append(el("img", { alt: "Logo", src: `${fileUrl(viewing)}/pages/${at}?c=${encodeURIComponent(viewing.key)}&m=${viewing.mark}` })), td.className = "over";
      tr.append(td);
    }
    return tr;
  });
  table.append(cols, head, el("tbody", {}, ...rows));
  box.replaceChildren(...[table, sheet.cut && el("p", { class: "empty" }, "This is only the first part. Download the file for the rest.")].filter(Boolean));
}
function countPages() {
  if (viewing?.sheets) { $("page-count").textContent = ""; return; }
  const sheets = $("sheets"), pages = [...sheets.querySelectorAll("img")];
  const half = sheets.getBoundingClientRect().top + sheets.clientHeight / 2;
  const at = Math.max(1, pages.filter((p) => p.getBoundingClientRect().top <= half).length);
  const text = pages.length ? `Page ${at} of ${pages.length}` : "";
  if ($("page-count").textContent !== text) $("page-count").textContent = text;
}

// --- commands: what you can type in the chat (Matrix only; Discord lists its own)
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch { /* only allowed over https or on this machine: the old way still works */ }
  const box = el("textarea", { class: "offscreen", readonly: "" }), before = document.activeElement;
  box.value = text;
  document.body.append(box);
  box.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch { /* then not */ }
  box.remove();
  before?.focus();
  return ok;
}
async function copyCommand(text) {
  toast(await copyText(text) ? `Copied: ${text}` : "Copying didn't work. Select the text and copy it yourself.");
}
function drawCommands(body) {
  if (!body.firstChild) {
    body.append(
      el("div", { class: "tools" }, el("input", { type: "search", id: "command-search", placeholder: "Search a command", "aria-label": "Search a command", value: commandSearch, oninput: (e) => { commandSearch = e.target.value; draw(); } })),
      el("div", { class: "commands", id: "command-list" }));
    delete drawn.commands;
  }
  const words = commandSearch.trim().toLowerCase();
  if (!changed("commands", [data.commands, words])) return;
  const groups = data.commands.map((g) => ({ ...g, commands: g.commands.filter((c) => `${g.group} ${c.usage} ${c.about}`.toLowerCase().includes(words)) })).filter((g) => g.commands.length);
  $("command-list").replaceChildren(
    el("p", { class: "hint" }, "Type these in a channel of the company, in Chat. What is between [ ] you can leave out, and a | goes between the parts."),
    ...groups.flatMap((g) => [el("h3", {}, g.group), ...g.commands.map((c) => {
      const text = /^!\w+ (\d+|all)$/.test(c.example) ? `!${c.name} ` : c.example || c.usage; // a made-up number may be a real one
      return el("div", { class: "command" },
        el("div", {}, el("code", {}, c.usage), el("p", {}, c.about), c.example && el("p", { class: "example" }, "For example: ", el("code", {}, c.example))),
        el("button", { class: "plain", "aria-label": `Copy ${text}`, onclick: () => copyCommand(text) }, "Copy"));
    })]),
    ...(groups.length ? [] : [el("p", { class: "empty" }, "Nothing matches.")]));
}

// --- debug: what went on in the background, the work that is running, and everything the AI was asked
const TABS = { happened: "What happened", work: "Work", calls: "AI calls" };
const KINDS = { task: ["Work", "#1c56bd"], team: ["Team decisions", "#7a3fa0"], talk: ["Private talks", "#a3336b"], hiring: ["Hiring", "#23744a"], people: ["People", "#2b6f77"], project: ["Projects", "#8a5a00"],
  meeting: ["Meetings", "#4a5bb0"], promise: ["Promises", "#5c6b1e"], story: ["Stories and events", "#a34a22"], money: ["Money", "#52606f"], contact: ["Outside", "#a3336b"], memory: ["Memories", "#6b5a2e"], error: ["Problems", "#a5301b"] };
const STATES = { new: ["To be divided", "#52606f"], active: ["Going well", "#1c56bd"], stuck: ["Stuck", "#b04a12"], waiting: ["Waits for you", "#a5301b"], done: ["Finished", "#23744a"], dropped: ["Stopped", "#52606f"] };
const tag = ([name, color]) => el("span", { class: "tag", color }, name);
const longDay = (ts) => (day(ts) === day(data.now) ? "Today" : day(ts) === day(data.now - 86400) ? "Yesterday" : format(ts, { weekday: "long", day: "numeric", month: "long" }));

function drawDebug(body) {
  if (!body.firstChild) {
    const which = el("select", { id: "call-which", "aria-label": "What to show", onchange: () => { debugFilter[debugTab] = which.value; memory.set("debug-filter", debugFilter); draw(); } });
    body.append(
      el("div", { class: "tools" },
        el("button", { class: "plain back", onclick: () => pickDebug(null) }, "Back"),
        el("div", { class: "switch", id: "debug-tabs" }, ...Object.entries(TABS).map(([id, name]) => el("button", { "data-tab": id, onclick: () => showTab(id) }, name))),
        el("input", { id: "call-search", type: "search", placeholder: "Search a person or word", "aria-label": "Search", value: callSearch, oninput: (e) => { callSearch = e.target.value; draw(); } }),
        which),
      el("div", { class: "split", id: "calls" },
        el("div", { class: "side" }, el("p", { class: "count", id: "call-count" }), el("div", { class: "list", id: "call-list" })),
        el("article", { class: "read", id: "call-read" })));
    for (const key of ["debug", "debug-read", "debug-tab"]) delete drawn[key];
  }
  if (changed("debug-tab", debugTab)) {
    for (const b of $("debug-tabs").children) b.setAttribute("aria-pressed", String(b.dataset.tab === debugTab));
    const options = { happened: [["all", "Everything"], ...Object.entries(KINDS).map(([id, [name]]) => [id, name])], work: [["all", "Running and finished"], ["open", "Running"], ["stuck", "Stuck or waiting"]],
      calls: [["useful", "Without the empty ones"], ["hidden", "Only what you never saw"], ["failed", "Only failed ones"], ["all", "Everything"]] }[debugTab];
    $("call-which").replaceChildren(...options.map(([value, name]) => el("option", { value }, name)));
    $("call-which").value = debugFilter[debugTab];
  }
  $("calls").classList.toggle("reading", !!chosen[debugTab]);
  const words = callSearch.trim().toLowerCase(), filter = debugFilter[debugTab], id = chosen[debugTab];
  const [found, nothing] = !debug ? [[], "Loading"] : { happened: happenings, work: orders, calls: aiCalls }[debugTab](filter, (text) => text.toLowerCase().includes(words));
  if (changed("debug", [debugTab, !debug, id, day(data.now), found, debug?.used])) {
    const list = $("call-list"), scroll = list.dataset.tab === debugTab ? list.scrollTop : 0;
    const focused = document.activeElement?.dataset?.call;
    $("call-count").textContent = debug ? `${found.length} ${found.length === 1 ? "item" : "items"}. ${number(debug.used)} of ${number(debug.limit)} AI calls used today.` : "";
    let last = null;
    list.replaceChildren(...(found.length ? found.flatMap((x) => {
      const heading = debugTab !== "work" && longDay(x.ts) !== last && el("h3", { class: "day" }, last = longDay(x.ts));
      return [heading, el("button", { class: "item", "data-call": x.id, "aria-current": String(x.id === id), onclick: () => pickDebug(x.id) }, { happened: happenedRow, work: orderRow, calls: callRow }[debugTab](x))].filter(Boolean);
    }) : [el("p", { class: "empty" }, nothing)]));
    list.dataset.tab = debugTab;
    list.scrollTop = scroll;
    if (focused) list.querySelector(`[data-call="${focused}"]`)?.focus();
  }
  const all = debug && { happened: debug.happened, work: debug.tasks, calls: debug.calls }[debugTab];
  const row = all?.find((x) => x.id === id);
  if (changed("debug-read", [debugTab, id, debugTab === "calls" ? [callText?.id, row?.shown] : row])) {
    const read = $("call-read"), same = read.dataset.of === debugTab + id, scroll = same ? read.scrollTop : 0;
    const hint = { happened: "Choose something to read all of it.", work: "Choose a piece of work to see who does what.", calls: "Choose something to see what was asked and what came back." }[debugTab];
    read.replaceChildren(...(debugTab === "calls" ? (callText ? readCall(callText, row?.shown ?? callText.shown) : [el("p", { class: "hint" }, id ? "Loading" : hint)])
      : row ? { happened: readHappened, work: readOrder }[debugTab](row) : [el("p", { class: "hint" }, hint)]));
    read.dataset.of = debugTab + id;
    read.scrollTop = scroll;
  }
}
function showTab(tab, id = undefined) {
  debugTab = tab;
  memory.set("debug-tab", tab);
  if (id !== undefined) pickDebug(id); else draw();
}
async function pickDebug(id) {
  chosen[debugTab] = id;
  if (debugTab !== "calls") return draw();
  callText = null;
  draw();
  if (!id) return;
  const got = await attempt(() => call(`/api/debug/${id}`));
  if (chosen.calls !== id) return; // you chose another one meanwhile
  if (got) callText = got; else chosen.calls = null;
  if (data) draw();
}

// what happened
function happenings(filter, has) {
  return [debug.happened.filter((x) => (filter === "all" || x.kind === filter) && has(`${x.who} ${x.text} ${x.detail}`)),
    debug.happened.length ? "Nothing matches." : "Nothing yet. What goes on in the background from now on appears here."];
}
const happenedRow = (x) => el("div", {}, el("div", { class: "top" }, tag(KINDS[x.kind] || [x.kind, "#52606f"]), el("time", {}, clock(x.ts))), el("div", { class: "lines" }, x.text));
// "Name: what they said" becomes a conversation
const talk = (text) => el("div", { class: "talk" }, ...text.split("\n").map((line) => {
  const said = /^([^:.!?]{2,60}): (.+)$/.exec(line);
  return line && (said ? el("p", {}, el("strong", {}, said[1]), el("span", {}, said[2])) : el("p", {}, line));
}).filter(Boolean));
function readHappened(x) {
  return [
    el("div", { class: "marks" }, tag(KINDS[x.kind] || [x.kind, "#52606f"]), el("span", { class: "hint" }, longTime(x.ts))),
    el("p", { class: "lead" }, x.text),
    x.who && el("p", { class: "hint" }, `Who: ${x.who}`),
    x.detail && talk(x.detail),
    debug.calls.some((c) => c.id === x.call) && el("button", { class: "plain", onclick: () => showTab("calls", x.call) }, "Show the AI call behind this"),
  ].filter(Boolean);
}

// work: what was asked, and who does which part
const everyTask = (t) => [t, ...t.tasks.flatMap(everyTask)];
function orders(filter, has) {
  const running = (t) => !["done", "dropped"].includes(t.status);
  return [debug.tasks.filter((t) => (filter === "all" || running(t) && (filter === "open" || everyTask(t).some((x) => ["stuck", "waiting"].includes(x.status)))) && has(everyTask(t).map((x) => `${x.owner} ${x.title} ${x.about}`).join(" "))),
    debug.tasks.length ? "Nothing matches." : "No work yet. Tell a supervisor what you want done, for example \u201cNova, get the hot-fire back on schedule\u201d. They divide it among their people and you can follow it here."];
}
const bar = (t) => el("progress", { max: 100, value: Math.round(t.progress), "aria-label": `${Math.round(t.progress)} percent done` });
const troubled = (t) => t.status === "active" && everyTask(t).some((x) => x.status === "stuck");
const stateOf = (t) => (troubled(t) ? ["Someone is stuck", STATES.stuck[1]] : STATES[t.status]);
const until = (t) => (t.ended ? `${t.status === "done" ? "Finished" : "Stopped"} ${longDay(t.ended).replace(/^[TY]/, (c) => c.toLowerCase())}` : t.due ? `Due ${format(t.due, { weekday: "short", day: "numeric", month: "short" })}` : "No date yet") + (t.late ? ", late" : "");
const orderRow = (t) => el("div", {}, el("div", { class: "top" }, tag(stateOf(t)), el("time", { class: t.late ? "failed" : "" }, until(t))), el("div", { class: "lines" }, t.title), el("div", { class: "sub" }, t.owner), bar(t));
function readOrder(t) {
  return [
    el("div", { class: "marks" }, tag(stateOf(t)), el("span", { class: t.late ? "failed" : "hint" }, until(t))),
    el("h3", {}, t.title),
    el("p", {}, t.about),
    el("p", { class: "hint" }, `${t.own ? `${t.owner} started this` : `${t.by} asked ${t.owner} for this`} on ${longTime(t.created)}. ${Math.round(t.progress)}% done.`),
    ...taskNotes(t),
    el("h4", {}, "Who does what"),
    t.tasks.length ? el("div", { class: "tree" }, ...t.tasks.map(taskCard)) : el("p", { class: "hint" }, t.status === "new" ? `${t.owner} still has to divide this among their people.` : `${t.owner} does this alone.`),
  ].flat();
}
const taskNotes = (t) => [
  t.problem && el("p", { class: "problem" }, (t.status === "waiting" ? "They need your decision: " : "Stuck on: ") + t.problem),
  t.wishes.length > 0 && el("p", { class: "hint" }, "Decided: " + t.wishes.join(" ")),
  t.log.length > 0 && el("details", {}, el("summary", {}, `Everything that happened (${t.log.length})`), el("ul", { class: "log" }, ...[...t.log].reverse().map((x) => el("li", {}, el("time", {}, longDay(x.ts) + " " + clock(x.ts)), x.text)))),
].filter(Boolean);
function taskCard(t) {
  return el("div", { class: "task" },
    el("div", { class: "marks" }, face(t.owner), el("div", {}, el("strong", {}, t.title), el("small", {}, `${t.owner}. ${until(t)}`)), tag(stateOf(t))),
    bar(t),
    t.last && !(t.problem && t.last.includes(t.problem)) && el("p", {}, t.last),
    ...taskNotes(t),
    t.tasks.length > 0 && el("div", { class: "tree" }, ...t.tasks.map(taskCard)));
}

// the AI calls themselves
function aiCalls(filter, has) {
  const fits = { all: () => true, useful: (c) => !c.idle, hidden: (c) => c.hidden && !c.idle, failed: (c) => c.error }[filter] || (() => true);
  return [debug.calls.filter((c) => fits(c) && has(`${c.who} ${c.what} ${c.place} ${c.answer} ${c.error}`)),
    debug.calls.length ? "Nothing matches." : "Nothing yet. Everything the AI is asked from now on appears here."];
}
const callRow = (c) => el("div", {}, el("div", { class: "top" }, el("span", {}, c.who || "The office"), el("time", {}, clock(c.ts))),
  el("div", { class: "sub" }, [c.what, c.place].filter(Boolean).join(", ")),
  el("div", { class: "lines said" + (c.error ? " failed" : "") }, c.error || c.answer));
// An answer in JSON, as a person would write it down
const label = (key) => (key.charAt(0).toUpperCase() + key.slice(1)).replace(/_/g, " ");
function readable(v) {
  if (Array.isArray(v)) return v.length ? el("ul", { class: "values" }, ...v.map((x) => el("li", {}, readable(x)))) : el("span", { class: "said" }, "nothing");
  if (v && typeof v === "object") {
    const rows = Object.entries(v).filter(([, x]) => x !== "" && x !== null);
    return rows.length ? el("dl", { class: "values" }, ...rows.flatMap(([k, x]) => [el("dt", {}, label(k)), el("dd", {}, readable(x))])) : el("span", { class: "said" }, "nothing");
  }
  return el("span", {}, v === true ? "yes" : v === false ? "no" : String(v));
}
function readCall(c, shown) {
  let made = null;
  try { made = JSON.parse(c.answer.replace(/^\s*```(?:json)?|```\s*$/g, "")); } catch { /* ordinary text */ }
  if (typeof made !== "object") made = null;
  const notes = made ? [] : [...c.answer.matchAll(/\[\[([\s\S]*?)\]\]/g)].map((m) => m[1].trim());
  const text = c.answer.replace(/\s*\[\[[\s\S]*?\]\]/g, "").trim();
  return [
    el("h3", {}, c.what),
    el("p", { class: "hint" }, [c.who, c.place, longTime(c.ts)].filter(Boolean).join(", ") + ". " + (shown ? "You saw this." : "You did not see this.")),
    c.error && el("p", { class: "failed" }, c.error),
    c.answer && el("h4", {}, made ? "What the AI decided" : "What they said"),
    made ? el("div", { class: "answer" }, readable(made)) : c.answer && el("div", { class: "answer text" }, c.idle ? "Nothing: they had no reason to speak." : text || "Only a note to the app, see below."),
    notes.length > 0 && el("h4", {}, "What the app had to do with it"),
    notes.length > 0 && el("ul", { class: "values" }, ...notes.map((n) => { const [kind, ...rest] = n.split(":"); return el("li", {}, el("strong", {}, label(kind.trim().toLowerCase()) + ": "), rest.join(":").split("|").map((x) => x.trim()).filter(Boolean).join(", ")); })),
    el("h4", {}, "Technical details"),
    el("details", {}, el("summary", {}, "What it was asked"), el("div", { class: "raw" }, c.prompt)),
    el("details", {}, el("summary", {}, "Who it had to be, and the rules"), el("div", { class: "raw" }, c.system)),
    c.answer && el("details", {}, el("summary", {}, "The exact answer"), el("div", { class: "raw" }, c.answer)),
    el("p", { class: "hint" }, `${c.seconds.toFixed(1)} seconds, ${c.model}`),
  ].filter(Boolean);
}

// --- writing
function mayDiscard() {
  const typed = draft && $("write-body") && (($("write-body").value.trim() && $("write-body").value !== draft.body) || draft.file?.data);
  return !typed || confirm("Throw away the mail you are writing?");
}
function write(next) {
  if (!mayDiscard()) return;
  draft = next;
  delete drawn.write;
  setOpen("write", true);
  $(draft.reply_to ? "write-body" : "write-to").focus();
  $("write-body").setSelectionRange(0, 0);
}
// A line of addresses: the chosen ones as buttons that remove them, and a list to add more.
function addresses(key) {
  const box = el("div", { class: "addresses" });
  const fill = (focus) => {
    const chosen = draft[key];
    const taken = new Set([...draft.to, ...draft.cc].map((x) => x.id));
    const option = (x, text) => !taken.has(x.id) && el("option", { value: x.id }, text);
    const select = el("select", { id: "write-" + key, onchange: () => {
      const found = [...data.groups, ...data.people, ...(data.contacts || [])].find((x) => x.id === select.value);
      if (found) { chosen.push({ id: found.id, name: found.name }); fill(true); }
    } },
    el("option", { value: "" }, chosen.length ? "Add more" : "Choose someone"),
    el("optgroup", { label: "Groups" }, ...data.groups.map((g) => option(g, `${g.email} (${g.size})`))),
    el("optgroup", { label: "People" }, ...data.people.map((p) => option(p, `${p.name} <${p.email}>`))),
    data.contacts?.length > 0 && el("optgroup", { label: "Outside the company" }, ...data.contacts.map((c) => option(c, `${c.name} <${c.email}>`))));
    const redraw = () => { for (const k of ["to", "cc"]) lines[k](); };
    const typed = el("input", { id: `write-${key}-new`, type: "text", inputmode: "email", autocapitalize: "off", "aria-label": `Type an address for ${key === "to" ? "To" : "CC"}`, placeholder: "Or type an address",
      onkeydown: (e) => { if (e.key === "Enter" || e.key === ",") { e.preventDefault(); if (take(key)) { redraw(); $(`write-${key}-new`).focus(); } } } });
    box.replaceChildren(...chosen.map((x, i) => el("button", { type: "button", class: "chip", "aria-label": `Remove ${x.name}`, onclick: () => { chosen.splice(i, 1); for (const k of ["to", "cc"]) lines[k](); } }, x.name + " \u00d7")), select, typed);
    if (focus) { lines[key === "to" ? "cc" : "to"](); $("write-" + key)?.focus(); }
  };
  lines[key] = () => fill(false);
  return box;
}
const lines = {}; // redraws each address line
// What was typed on a line becomes one of its addresses. False = it is not an address (yet).
function take(key) {
  const box = $(`write-${key}-new`), text = box?.value.trim().replace(/[,;]+$/, "").toLowerCase();
  if (!text || !/^[^\s@<>,;]+@[^\s@<>,;]+\.[a-z]{2,}$/.test(text)) return false;
  if (![...draft.to, ...draft.cc].some((x) => x.id === text)) draft[key].push({ id: text, name: text });
  box.value = "";
  return true;
}
// One file on a mail: a new one from your computer, or one that is in the Files window already.
const MAX_FILE = 10 * 1024 * 1024;
function attachment() {
  const box = el("div", { class: "addresses" });
  const chooser = el("input", { type: "file", id: "write-file", hidden: "", accept: ".docx,.xlsx,.xlsm,.pdf,.txt,.md,.csv,.tsv,.json,.xml,.html,.log", onchange: () => attach(chooser.files[0]) });
  lines.file = (focus) => {
    box.replaceChildren(chooser, draft.file
      ? el("button", { type: "button", class: "chip", id: "write-attach", "aria-label": `Remove ${draft.file.name}`, onclick: () => { draft.file = null; chooser.value = ""; lines.file(true); } }, draft.file.name + " \u00d7")
      : el("button", { type: "button", class: "plain", id: "write-attach", onclick: () => chooser.click() }, "Attach a file"));
    if (focus) $("write-attach").focus();
  };
  return box;
}
function attach(file) {
  const mail = draft, error = $("write-error");
  if (!file) return;
  error.textContent = "";
  if (file.size > MAX_FILE) { error.textContent = "That file is too big (at most 10 MB)."; return; }
  const reader = new FileReader();
  reader.onload = () => {
    if (mail !== draft) return; // you are writing another mail by now
    draft.file = { name: file.name, data: reader.result.split(",")[1] || "" };
    lines.file(true);
  };
  reader.onerror = () => { error.textContent = "That file could not be opened."; };
  reader.readAsDataURL(file);
}
function drawWrite(body) {
  if (!draft) { draft = { to: [], cc: [], subject: "", body: "" }; }
  if (!changed("write", true)) return; // never redraw while you type
  const to = addresses("to"), cc = addresses("cc");
  const file = attachment();
  const text = el("textarea", { id: "write-body", maxlength: 5000 });
  text.value = draft.body;
  const files = (e) => [...e.dataTransfer.types].includes("Files");
  body.replaceChildren(el("form", { class: "form", onsubmit: send,
    ondragover: (e) => { if (files(e)) e.preventDefault(); }, ondrop: (e) => { if (files(e)) { e.preventDefault(); attach(e.dataTransfer.files[0]); } } },
    el("label", { for: "write-to" }, "To"), to,
    el("label", { for: "write-cc" }, "CC"), cc,
    el("label", { for: "write-subject" }, "Subject"), el("input", { id: "write-subject", value: draft.subject, maxlength: 150 }),
    el("label", { for: "write-body" }, "Message"), text, file,
    el("p", { class: "error", id: "write-error", role: "alert" }),
    el("button", { class: "primary", id: "write-send" }, "Send")));
  lines.to();
  lines.cc();
  lines.file();
}
async function send(event) {
  event.preventDefault();
  const button = $("write-send");
  for (const key of ["to", "cc"]) {
    const left = $(`write-${key}-new`)?.value.trim();
    if (left && !take(key)) { $("write-error").textContent = `${left} is not an e-mail address.`; return; }
  }
  const mail = { subject: $("write-subject").value, body: $("write-body").value, to: draft.to.map((x) => x.id), cc: draft.cc.map((x) => x.id) };
  if (draft.reply_to) mail.reply_to = draft.reply_to;
  if (draft.file) mail.file = draft.file;
  if (!mail.to.length) { $("write-error").textContent = "Choose who it is for."; return; }
  if (!mail.body.trim() && !mail.file) { $("write-error").textContent = "Write something first."; return; }
  button.disabled = true;
  try {
    await call("/api/mail", mail);
  } catch (e) {
    if ($("write-error")) $("write-error").textContent = e.message;
    button.disabled = false;
    return;
  }
  setOpen("write", false);
  toast("Sent.");
  attempt(refresh);
}

// --- you are away: an automatic reply, and somebody who takes over
const awayDay = (iso) => new Date(iso + "T12:00").toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" });
function drawAway(body) {
  if (!changed("away", [data.key, data.away, data.days_off])) return; // not while you type
  const set = data.away, days = set || data.days_off;
  const start = el("input", { id: "away-start", type: "date", required: "", value: days?.start || isoDay(data.now) });
  const back = el("input", { id: "away-back", type: "date", required: "", value: days?.back || "" });
  const who = el("select", { id: "away-who" }, el("option", { value: "" }, "Nobody, mail waits for me"), ...data.people.map((p) => el("option", { value: p.id }, `${p.name}, ${p.role}`)));
  who.value = set?.who || "";
  const decide = el("input", { id: "away-decide", type: "checkbox" });
  decide.checked = !!set?.decide;
  const text = el("textarea", { id: "away-text", maxlength: 1000, placeholder: "Leave this empty for a standard message." });
  text.value = set?.text || "";
  const tick = () => { decide.disabled = !who.value; };
  who.onchange = tick;
  tick();
  body.replaceChildren(el("form", { class: "form", onsubmit: (event) => { event.preventDefault(); setAway({ on: true, start: start.value, back: back.value, who: who.value, decide: decide.checked, text: text.value }); } },
    el("p", { class: "hint" }, "People outside the company get this message when they mail you. They won't hold it against you that you don't answer."),
    !set && data.days_off && el("p", { class: "hint" }, "The dates are those of your own time off."),
    el("div", { class: "times" }, el("div", {}, el("label", { for: "away-start" }, "First day away"), start), el("div", {}, el("label", { for: "away-back" }, "First day back"), back)),
    el("label", { for: "away-who" }, "Who takes over"), who,
    el("label", { class: "tick" }, decide, "They may also decide about offers"),
    el("label", { for: "away-text" }, "Message"), text,
    el("p", { class: "error", id: "away-error", role: "alert" }),
    el("div", { class: "buttons" }, el("button", { class: "primary" }, set ? "Save" : "Turn on"), set && el("button", { type: "button", class: "plain", onclick: () => setAway({ on: false }) }, set.on ? "I'm back" : "Turn off"))));
}
async function setAway(change) {
  try {
    await call("/api/away", change);
  } catch (e) {
    if ($("away-error")) $("away-error").textContent = e.message;
    return;
  }
  setOpen("away", false);
  toast(change.on ? "Your away message is set." : "Your away message is off.");
  attempt(refresh);
}

// --- settings: what you change is only sent when you press Save, and counts at once
let savingSettings = false;
const settingChanged = (o) => o.name in settingsTyped && JSON.stringify(settingsTyped[o.name]) !== JSON.stringify(o.value);
const allSettings = () => (settings ? settings.groups.flatMap((g) => g.options) : []);
function markSettings() { // the bar at the bottom, and which ones can go back
  const n = allSettings().filter(settingChanged).length;
  $("settings-count").textContent = n ? `${n} ${n === 1 ? "change" : "changes"} not saved` : "Everything is saved";
  $("settings-save").disabled = $("settings-undo").disabled = !n || savingSettings;
}
function settingField(o) {
  const id = "set-" + o.name, value = o.name in settingsTyped ? settingsTyped[o.name] : o.value;
  const type = (v) => { settingsTyped[o.name] = v; $("settings-error").textContent = ""; markSettings(); };
  const about = o.hint || o.note || o.changed ? id + "-hint" : null;
  let input;
  if (o.kind === "switch") {
    input = el("input", { id, type: "checkbox", role: "switch", "aria-describedby": about, onchange: () => type(input.checked) });
    input.checked = value;
  } else if (o.kind === "choice") {
    input = el("select", { id, "aria-describedby": about, onchange: () => type(o.choices[input.selectedIndex][0]) }, ...o.choices.map(([, name]) => el("option", {}, name)));
    input.selectedIndex = o.choices.findIndex(([v]) => v === value);
  } else if (o.kind === "hours") {
    const [from, to] = ["Start", "End"].map((name, i) => {
      const time = el("input", { id: i ? id + "-end" : id, type: "time", "aria-label": `${o.label}: ${name}`, "aria-describedby": about, oninput: () => type([from.value, to.value]) });
      time.value = value[i];
      return time;
    });
    input = el("div", { class: "span" }, from, "to", to);
  } else if (o.kind === "lines") {
    input = el("textarea", { id, rows: 3, spellcheck: "false", "aria-describedby": about, oninput: () => type(input.value) });
    input.value = value;
  } else {
    const count = o.kind !== "text";
    input = el("input", { id, "aria-describedby": about, ...(count ? { type: "number", min: o.low, max: o.high, step: o.kind === "whole" ? 1 : "any" } : { maxlength: o.high, spellcheck: "false" }),
      oninput: () => type(count ? (input.value === "" ? "" : Number(input.value)) : input.value) });
    input.value = value;
  }
  const plain = (v) => (o.kind === "switch" ? (v ? "on" : "off") : o.kind === "choice" ? o.choices.find(([x]) => x === v)?.[1] : o.kind === "hours" ? v.join(" to ") : o.kind === "lines" ? (v ? v.split("\n").length + " lines" : "none") : v === "" ? "empty" : String(v));
  return el("div", { class: `setting for-${o.kind}` },
    el("div", {}, el("label", { for: id }, o.label),
      about && el("p", { class: "hint", id: about }, [o.hint, o.note].filter(Boolean).join(" "), (o.hint || o.note) && o.changed && " ",
        o.changed && el("button", { type: "button", class: "link", "aria-label": `${o.label}: back to ${plain(o.usual)}`, onclick: () => { settingsTyped[o.name] = o.usual; redrawSettings(id); } }, `Back to ${plain(o.usual)}`))),
    input);
}
function redrawSettings(focus) {
  delete drawn.settings;
  draw();
  if (focus) $(focus)?.focus();
}
function drawSettings(body) {
  if (!settings) { if (changed("settings", null)) body.replaceChildren(el("p", { class: "empty" }, "One moment...")); return; }
  if (changed("settings", [data.key, data.companies.length, settings.groups])) {
    const scroll = body.querySelector(".settings")?.scrollTop || 0, focused = document.activeElement?.id, error = $("settings-error")?.textContent || "";
    body.replaceChildren(el("form", { class: "settings-form", novalidate: "", onsubmit: (event) => { event.preventDefault(); saveSettings(); } },
      el("div", { class: "settings" },
        el("p", { class: "hint", id: "settings-used" }),
        ...settings.groups.map((g) => el("fieldset", {}, el("legend", {}, g.name), g.shared && data.companies.length > 1 && el("p", { class: "hint" }, "For all your companies together."), ...g.options.map(settingField))),
        el("p", { class: "hint" }, "Tokens, passwords and the kind of chat are not here: those stay in the .env file.")),
      el("div", { class: "savebar" }, el("p", { class: "error", id: "settings-error", role: "alert" }, error), el("span", { class: "hint", id: "settings-count" }),
        el("button", { type: "button", class: "plain", id: "settings-undo", onclick: () => { settingsTyped = {}; redrawSettings(); } }, "Undo"),
        el("button", { class: "primary", id: "settings-save" }, "Save"))));
    body.querySelector(".settings").scrollTop = scroll;
    if (focused?.startsWith("set-")) $(focused)?.focus();
    markSettings();
  }
  const u = settings.used;
  $("settings-used").textContent = `Today: ${number(u.messages)} of ${number(u.message_cap)} messages and ${number(u.calls)} of ${number(u.call_cap)} calls to Claude.`;
}
async function saveSettings() {
  const changes = Object.fromEntries(allSettings().filter(settingChanged).map((o) => [o.name, settingsTyped[o.name]]));
  if (!Object.keys(changes).length || savingSettings) return;
  const asked = data.key;
  savingSettings = true;
  markSettings();
  try {
    const got = await call("/api/settings", { changes });
    if (data?.key !== asked) return; // you went to another company in the meantime
    settings = got;
    for (const [name, value] of Object.entries(changes)) if (JSON.stringify(settingsTyped[name]) === JSON.stringify(value)) delete settingsTyped[name]; // not what you typed since
    toast("Saved. It counts from now on.");
  } catch (e) {
    if ($("settings-error")) $("settings-error").textContent = e.message;
    return;
  } finally {
    savingSettings = false;
    if ($("settings-count")) markSettings();
  }
  redrawSettings();
  attempt(refresh);
}

// --- a new company: questions, a proposal you can have changed, and then it opens
async function setUp(what, body = {}) {
  for (const button of $("w-setup").querySelectorAll(".content button")) button.disabled = true;
  try {
    setup = await call("/api/setup/" + what, body);
    if (setup.status !== "form") setupTyped = {};
  } catch (e) {
    if ($("setup-error")) $("setup-error").textContent = e.message;
    for (const button of $("w-setup")?.querySelectorAll(".content button") || []) button.disabled = false;
    return false;
  }
  draw();
  attempt(refresh);
  return true;
}
function drawSetup(body) {
  if (!changed("setup", setup)) return;
  body.replaceChildren(...(!setup ? [el("p", { class: "empty" }, "One moment...")] : setup.status === "form" ? [setupForm()] : setup.status === "ready" ? [setupProposal()] : [setupWait()]));
  body.scrollTop = 0;
}
const setupError = () => el("p", { class: "error", id: "setup-error", role: "alert" }, setup.error);
function setupForm() {
  const value = (key) => setupTyped[key] ?? setup.answers[key] ?? "";
  const field = (key, name, props = {}, tag = "input") => {
    const input = el(tag, { id: "setup-" + key, oninput: () => { setupTyped[key] = input.value; }, ...props });
    input.value = value(key);
    return el("div", {}, el("label", { for: "setup-" + key }, name), input);
  };
  const keys = ["company", "about", "language", "tone", "first", "last", "title", "wishes"];
  return el("form", { class: "form founding", onsubmit: (event) => {
    event.preventDefault();
    setUp("begin", { ...Object.fromEntries(keys.map((key) => [key, $("setup-" + key).value])), people: Number($("setup-people").value) });
  } },
    el("p", { class: "hint" }, "Answer in any language. The people and channels are invented for you, and you see them before anything is saved. Your other companies keep running."),
    field("company", "Company name", { required: "", maxlength: 60 }),
    field("about", "What does it do, and what is its situation?", { required: "", maxlength: 1000, rows: 3 }, "textarea"),
    el("div", { class: "times" }, field("language", "Language everyone speaks", { maxlength: 40 }), field("tone", "Mood", { maxlength: 100 })),
    el("div", { class: "times" }, field("first", "Your first name", { required: "", maxlength: 40 }), field("last", "Your last name (optional)", { maxlength: 60 })),
    el("div", { class: "times" }, field("title", "Your title", { maxlength: 60 }), field("people", `People who work directly with you (${setup.min}-${setup.max})`, { type: "number", min: setup.min, max: setup.max, required: "" })),
    field("wishes", "Anything you want to see? (optional)", { maxlength: 1000, rows: 3, placeholder: "Certain people, channels, conflicts" }, "textarea"),
    setupError(),
    el("button", { class: "primary" }, "Make a proposal"));
}
function setupWait() {
  if (setup.status === "done") {
    return el("div", { class: "pad" }, el("h3", {}, `${setup.draft.company} ${setup.error ? "is saved" : "is open"}`),
      setup.error ? setupError() : el("p", {}, "Its people are at work and its channels are in your chat."),
      el("p", {}, el("button", { class: "primary", onclick: async () => {
        const key = setup.key;
        if (!await setUp("cancel")) return;
        setOpen("setup", false);
        if (data.companies.some((c) => c.key === key)) switchTo(key);
      } }, setup.error ? "Close" : "Go to this company")));
  }
  const opening = setup.status === "opening";
  return el("div", { class: "pad" }, el("p", {}, opening ? `${setup.draft.company} is opening. Its people and channels are being made in the chat.` : "Your company is being invented. This can take a few minutes; you can close this window."),
    el("progress", {}), el("p", { class: "error", id: "setup-error", role: "alert" }),
    !opening && el("p", {}, el("button", { class: "plain", onclick: () => setUp("cancel") }, "Stop")));
}
function setupProposal() {
  const d = setup.draft;
  const change = el("textarea", { id: "setup-change", rows: 3, maxlength: 1000, required: "", placeholder: "Make the bookkeeper older, add a channel for customers..." });
  return el("div", { class: "read founding" },
    el("h3", {}, d.company), el("p", { class: "lead" }, d.tagline), el("div", { class: "text" }, d.setting),
    el("h4", {}, "People"),
    ...d.people.map((p) => el("div", { class: "earlier" }, el("strong", {}, p.name), `, ${p.role}`,
      el("small", { class: "hint" }, ` reports to ${p.manager}${p.team ? `, team of ${p.team}` : ""}${p.hr ? ", runs HR" : ""}`), el("p", {}, p.personality))),
    el("h4", {}, "Channels"),
    el("ul", { class: "values" }, ...d.channels.map((c) => el("li", {}, el("strong", {}, "#" + c.id), `: ${c.topic}${c.social ? " (off-topic)" : ""}`))),
    el("p", { class: "hint" }, `Money to start with: ${number(d.cash)}`),
    setupError(),
    el("div", { class: "buttons" }, el("button", { class: "primary", onclick: () => setUp("open") }, "Start this company"),
      el("button", { class: "plain", onclick: () => { if (confirm("Throw this proposal away?")) setUp("cancel"); } }, "Throw away")),
    el("form", { onsubmit: (event) => { event.preventDefault(); setUp("change", { change: change.value }); } },
      el("label", { for: "setup-change" }, "Or say what should be different"), change, el("button", { class: "plain" }, "Change it")));
}

// --- deleting a company: only after you typed its name
function drawRemove(body) {
  if (!changed("remove", [data.key, data.company, data.companies.length < 2, deleting])) return;
  const name = data.company;
  if (deleting) { body.replaceChildren(el("div", { class: "pad" }, el("p", {}, `${name} is being deleted. This can take a minute.`), el("progress", {}))); return; }
  if (data.companies.length < 2) {
    body.replaceChildren(el("div", { class: "pad" }, el("p", {}, `${name} is your only company, and the office needs one. Start another one first; then you can delete this one.`)));
    return;
  }
  const same = () => input.value.trim().replace(/\s+/g, " ") === name.trim().replace(/\s+/g, " ");
  const button = el("button", { class: "danger", disabled: "" }, "Delete for good");
  const input = el("input", { id: "remove-name", autocomplete: "off", spellcheck: "false", oninput: () => { button.disabled = !same(); } });
  body.replaceChildren(el("form", { class: "form founding", onsubmit: (event) => { event.preventDefault(); if (same()) removeCompany(input.value); } },
    el("h3", {}, `Delete ${name}?`),
    el("p", {}, "Everything of this company goes: its people and what they remember, mail, files, calendar and figures, its scenario folder, and its channels in the chat with all their messages. This can't be undone."),
    el("p", {}, "Your other companies keep running. To only silence this one, pause it from the start menu."),
    el("label", { for: "remove-name" }, `Type "${name}" to confirm`), input,
    el("div", { class: "buttons" }, button, el("button", { class: "plain", type: "button", onclick: () => setOpen("remove", false) }, "Keep it"))));
}
async function removeCompany(typed) {
  const { key, company: name, companies } = data;
  company = key; // never the first company by accident
  const request = call("/api/company/delete", { name: typed });
  deleting = true;
  draw();
  let answer;
  try {
    answer = await request;
  } catch (e) {
    deleting = false;
    if (e.status === 401) return;
    draw();
    toast(e.message);
    attempt(refresh); // it may be gone after all
    return;
  }
  deleting = false;
  open.remove = false;
  goToCompany(companies.find((c) => c.key !== key).key);
  toast(`${name} is deleted. ${answer.left}`.trim());
}

// --- the small windows
const number = (v) => new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 }).format(v);
function drawCompany(body) {
  if (!changed("company", [data.stats, data.out, data.ongoing, data.projects, data.projects.map((p) => p.deadline < data.now), data.holiday, data.paused, data.company_email])) return;
  body.replaceChildren(el("div", { class: "pad" },
    el("p", { class: "small" }, "Company: " + data.company_email, el("br"), "You: " + data.email),
    data.paused && el("p", {}, "The company is paused."),
    data.holiday && el("p", {}, `Today is ${data.holiday}. The office is closed.`),
    ...data.stats.map((s) => s.max === null
      ? el("div", { class: "stat" }, el("span", { class: "name" }, s.name), el("b", {}, number(s.value)))
      : el("div", {}, el("div", { class: "stat" }, el("span", { class: "name" }, s.name), el("span", {}, `${number(s.value)} of ${number(s.max)}`)), el("progress", { max: s.max, value: s.value, "aria-label": s.name }))),
    data.out.length > 0 && el("p", { class: "small" }, "Out: " + data.out.map((p) => `${p.name} (back ${p.back})`).join(", ")),
    data.projects.length > 0 && el("h3", {}, "Projects"),
    ...data.projects.map((p) => el("div", { class: "project" },
      el("div", { class: "stat" }, el("strong", {}, p.title), el("span", {}, `${p.progress}%`)),
      el("progress", { max: 100, value: p.progress, "aria-label": p.title }),
      el("p", { class: "small" }, `${p.owner}${p.customer ? `, for ${p.customer}` : ""}. ${p.deadline < data.now ? "Was due" : "Due"} ${format(p.deadline, { weekday: "short", day: "numeric", month: "short" })}.`),
      el("p", { class: "small" }, p.last),
      p.ask && el("p", { class: "waits" }, "Waiting for you: " + p.ask))),
    data.ongoing.length > 0 && el("h3", {}, "Going on now"),
    ...data.ongoing.map((x) => el("p", { class: "small" }, x))));
}
// People outside the company: who they are, what you agreed and what the press wrote. How they feel about you, you read in their mails.
let contact = null;
const DEALS = { offered: "Offered", agreed: "Agreed", delivered: "Delivered, not paid yet", done: "Done", declined: "Turned down", withdrawn: "Withdrawn", expired: "Ran out", broken: "Fell through" };
const dealTerms = (d) => [d.amount ? `${d.pays === "them" ? "Pays you" : "You pay"} ${number(d.amount)}${data.money ? " " + data.money : ""}` : "", d.status === "offered" ? `within ${d.days} days` : d.status === "agreed" ? `due ${fileDay(d.due)}` : d.status === "delivered" ? (d.unpaid ? "you stopped the payment" : `payment ${fileDay(d.pay_by)}`) : ""].filter(Boolean).join(", ");
const fileDay = (ts) => format(ts, { weekday: "short", day: "numeric", month: "short" });
function drawContacts(body) {
  const all = data.contacts || [], press = [...(data.press || [])].reverse();
  const chosen = all.find((c) => c.id === contact);
  if (!changed("contacts", [data.key, contact, all, press, data.money, data.mails.filter((m) => m.person === contact).map((m) => m.id)])) return;
  const focused = document.activeElement?.dataset?.contact, scroll = body.querySelector(".list")?.scrollTop || 0;
  const pick = (id) => { contact = id; draw(); };
  const item = (id, name, sub, side) => el("button", { class: "item", "data-contact": id, "aria-current": String(id === contact), onclick: () => pick(id) }, face(name),
    el("div", {}, el("div", { class: "top" }, el("span", {}, name), side && el("time", {}, side)), el("div", { class: "sub" }, sub)));
  const mails = chosen ? data.mails.filter((m) => m.person === chosen.id).slice(0, 8) : [];
  const read = contact === "press" ? [el("h3", {}, "In the news"), ...press.flatMap((p) => [el("div", { class: "earlier" }, el("strong", {}, p.headline), el("div", { class: "hint" }, `${p.by}, ${longTime(p.ts)}`), el("div", { class: "text" }, p.text))])]
    : chosen ? [
      el("h3", {}, chosen.name),
      el("p", { class: "hint" }, [chosen.what, chosen.org, chosen.email, chosen.gone && "no longer in touch"].filter(Boolean).join(", ")),
      el("p", {}, el("button", { class: "primary", onclick: () => write({ to: [{ id: chosen.id, name: chosen.name }], cc: [], subject: "", body: "" }) }, "Write mail")),
      ...(chosen.deals.length ? [el("h4", {}, "Deals"), ...chosen.deals.map((d) => el("div", { class: "ask" }, el("strong", {}, `${d.title}: ${DEALS[d.status]}`), el("span", {}, d.about), dealTerms(d) && el("span", {}, dealTerms(d))))] : []),
      ...(mails.length ? [el("h4", {}, "Mails"), ...mails.map((m) => el("p", {}, el("button", { class: "plain", onclick: () => showMail(m) }, `${m.direction === "out" ? "You" : chosen.name}: ${m.subject}`), " ", el("small", { class: "hint" }, shortTime(m.ts))))] : []),
    ] : [el("p", { class: "hint" }, all.length ? "Choose somebody to see what you agreed." : "")];
  body.replaceChildren(
    el("div", { class: "tools" }, el("button", { class: "plain back", onclick: () => pick(null) }, "Back"), el("span", { class: "hint" }, "People outside the company")),
    el("div", { class: "split" + (chosen || contact === "press" ? " reading" : "") },
      el("div", { class: "side" }, el("div", { class: "list" },
        ...(press.length ? [item("press", "In the news", press[0].headline, shortTime(press[0].ts))] : []),
        ...all.map((c) => item(c.id, c.name, c.org || c.what, shortTime(c.seen))),
        !all.length && !press.length && el("p", { class: "empty" }, "Nobody yet. People from outside will mail you by themselves, and you can ask a colleague to find somebody."))),
      el("article", { class: "read" }, ...read.filter(Boolean))));
  body.querySelector(".list").scrollTop = scroll;
  if (focused) [...body.querySelectorAll("[data-contact]")].find((x) => x.dataset.contact === focused)?.focus();
}
// The week view. Days are "2026-12-29" texts in the company's time zone; counting with them is done in UTC, which has no summer time.
const HOUR = 48; // pixels
let week = 0; // weeks from the current one
let chosenEvent = null;
// Whose calendars are shown, for each company: a list of ids ("player" is you), or "all".
const whose = memory.get("calendars", {});
const shownCalendars = () => whose[data.key] ?? ["player"];
const isShown = (id) => shownCalendars() === "all" || shownCalendars().includes(id);
const shownMeetings = () => (shownCalendars() === "all" ? data.calendar : data.calendar.filter((e) => e.ids.some(isShown)));
const PERSON_COLORS = ["#1c56bd", "#23744a", "#5b4a9c", "#8a5a12", "#1f6f86", "#a03a7a", "#52606f", "#5d7318", "#7a4a35", "#3d3fa8"]; // red is yours
const calendarColor = (id) => (id === "player" ? "#b5432a" : PERSON_COLORS[Math.max(0, data.people.findIndex((p) => p.id === id)) % PERSON_COLORS.length]);
function showCalendar(id, on) {
  const everyone = ["player", ...data.people.map((p) => p.id)];
  if (id === "all") whose[data.key] = on ? "all" : ["player"];
  else {
    const now = everyone.filter((x) => (x === id ? on : isShown(x)));
    whose[data.key] = now.length === everyone.length ? "all" : now;
  }
  memory.set("calendars", whose);
  draw();
}
// Who is off: vacation (asked for and approved), sick, or sent home to rest. For everybody, whichever calendars are ticked.
let showOff = memory.get("show-off", true);
const OFF_COLORS = { vacation: "#23744a", sick: "#a34a22", rest: "#1f6f86" };
const offText = (x) => (x.who === "player" ? "have time off" : x.kind === "sick" ? "sick" : x.open ? "asks for time off" : x.kind === "vacation" ? "on vacation" : "resting");
const offOn = (date) => (showOff && !data.holidays[date] && new Date(date).getUTCDay() % 6 !== 0 ? data.leave.filter((x) => x.first <= date && date <= x.last) : []);
function drawCalendars() { // the list of people beside the week
  if (changed("calendar-people", [data.key, data.people])) {
    const line = (id, name, role) => {
      const box = el("input", { type: "checkbox", "data-calendar": id, onchange: () => showCalendar(id, box.checked) });
      if (id !== "all") box.style.accentColor = calendarColor(id);
      return el("label", { title: role }, box, el("span", {}, name));
    };
    $("calendar-people").replaceChildren(line("player", "You"), line("all", "Everyone"),
      el("label", { title: "Vacation and sick days of everybody" }, el("input", { type: "checkbox", id: "show-off", onchange: (e) => { showOff = e.target.checked; memory.set("show-off", showOff); draw(); } }), el("span", {}, "Time off and sick")),
      el("h4", {}, "Colleagues"),
      ...[...data.people].sort((a, b) => a.name.localeCompare(b.name)).map((p) => line(p.id, p.name, p.role)));
  }
  for (const box of $("calendar-people").querySelectorAll("[data-calendar]")) box.checked = box.dataset.calendar === "all" ? shownCalendars() === "all" : isShown(box.dataset.calendar);
  $("show-off").checked = showOff;
}
const isoDay = (ts) => day(ts).split("/").reverse().join("-");
const addDays = (date, n) => new Date(Date.parse(date + "T00:00Z") + n * 86400000).toISOString().slice(0, 10);
const dateText = (date, options) => new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", ...options }).format(new Date(date + "T00:00Z"));
const minutes = (ts) => { const [h, m] = clock(ts).split(":").map(Number); return h * 60 + m; };
const weekNumber = (monday) => { const thursday = addDays(monday, 3); return 1 + Math.floor((Date.parse(thursday) - Date.parse(thursday.slice(0, 4) + "-01-01")) / (7 * 86400000)); };

// What falls on one day, with meetings at the same time next to each other.
function onDay(date) {
  const list = shownMeetings().filter((e) => !e.allday && isoDay(e.start) <= date && date <= isoDay(e.end - 1)).map((e) => {
    const from = isoDay(e.start) < date ? 0 : minutes(e.start);
    const to = isoDay(e.end - 1) > date ? 1440 : minutes(e.end) || 1440;
    return { e, from, to: Math.max(to, from + 30) }; // a very short one still has to be readable
  }).sort((a, b) => a.from - b.from || b.to - a.to);
  let group = [], ends = [], until = 0;
  const close = () => { for (const x of group) x.lanes = ends.length; group = []; ends = []; };
  for (const x of list) {
    if (x.from >= until) close();
    let lane = ends.findIndex((end) => end <= x.from);
    if (lane < 0) lane = ends.length;
    ends[lane] = x.to;
    x.lane = lane;
    until = Math.max(until, x.to);
    group.push(x);
  }
  close();
  return list;
}

// Your own entries: a form in front of everything, for a new one or to change one.
function closeEntry() { $("entry")?.remove(); }
function editEntry(e, date, from = 9 * 60) {
  closeEntry();
  const hhmm = (m) => `${String(Math.floor(m / 60) % 24).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
  const field = (id, name, props) => el("div", {}, el("label", { for: id }, name), el("input", { id, ...props }));
  const chosen = new Set(e ? e.ids : []);
  const people = [...data.people].sort((a, b) => a.name.localeCompare(b.name)).map((p) => {
    const box = el("input", { type: "checkbox", value: p.id });
    box.checked = chosen.has(p.id);
    return el("label", { title: p.role }, box, el("span", {}, p.name));
  });
  const whole = el("input", { type: "checkbox", id: "entry-allday", onchange: () => show() });
  whole.checked = !!e?.allday;
  const timed = e && !e.allday;
  const times = el("div", { class: "times" },
    field("entry-start", "From", { type: "time", value: timed ? clock(e.start) : hhmm(from) }),
    field("entry-end", "To", { type: "time", value: timed ? clock(e.end) : hhmm(Math.min(from + 60, 1440)) }));
  const show = () => { times.hidden = whole.checked; for (const x of times.querySelectorAll("input")) x.required = !whole.checked; };
  const box = el("dialog", { id: "entry", "aria-labelledby": "entry-name", onclose: closeEntry }, el("form", { class: "form", onsubmit: (event) => saveEntry(event, e, people) },
    el("h2", { id: "entry-name" }, e ? "Change entry" : "New entry"),
    field("entry-title", "Title", { value: e ? e.title : "", maxlength: 80, required: "" }),
    field("entry-date", "Day", { type: "date", value: e ? isoDay(e.start) : date, required: "" }),
    el("label", { class: "tick" }, whole, "All day"),
    times,
    data.people.length > 0 && el("fieldset", {}, el("legend", {}, "With colleagues (optional)"), el("div", { class: "invite" }, ...people)),
    el("p", { class: "error", id: "entry-error", role: "alert" }),
    el("div", { class: "buttons" }, el("button", { class: "primary", id: "entry-save" }, "Save"), el("button", { class: "plain", type: "button", onclick: closeEntry }, "Cancel"))));
  show();
  document.body.append(box);
  box.showModal();
  $("entry-title").focus();
}
async function saveEntry(event, e, people) {
  event.preventDefault();
  const date = $("entry-date").value, allday = $("entry-allday").checked;
  const entry = { title: $("entry-title").value, date, allday, start: $("entry-start").value, end: $("entry-end").value, people: people.map((x) => x.firstChild).filter((x) => x.checked).map((x) => x.value) };
  if (e) entry.id = e.id;
  $("entry-save").disabled = true;
  let saved;
  try {
    saved = await call("/api/calendar", entry);
  } catch (problem) {
    if ($("entry-error")) { $("entry-error").textContent = problem.message; $("entry-save").disabled = false; }
    return;
  }
  closeEntry();
  week = Math.round((Date.parse(mondayOf(date)) - Date.parse(mondayOf(isoDay(data.now)))) / (7 * 86400000)); // where it can be seen
  chosenEvent = saved.id;
  if (!isShown("player")) showCalendar("player", true);
  toast(saved.busy.length ? `Saved. Already busy at that time: ${saved.busy.join(", ")}.` : "Saved.");
  attempt(refresh);
}
async function removeEntry(e) {
  if (!confirm(`Remove "${e.title}" from the calendar?`)) return;
  if (await attempt(() => call(`/api/calendar/${e.id}/delete`, {}))) { chosenEvent = null; await attempt(refresh); }
}

// What came of a meeting: the outcome of an ordinary one, or the notes of one that was really held, with how far the to-dos are.
const meetingNotes = new Map();
const TODO_TEXT = { open: "To do", late: "Late", done: "Done", missed: "Not done", dropped: "No longer needed", cancelled: "Cancelled" };
function outcome(e) {
  const out = [];
  if (e.result) out.push(el("p", {}, e.result));
  if (e.action) out.push(el("p", {}, el("b", {}, "To do: "), e.action));
  if (e.todo) out.push(el("h4", {}, "To do"), el("ul", { class: "todo" }, ...e.todo.map((t) => el("li", {}, el("span", { class: "state " + t.status }, TODO_TEXT[t.status] || t.status), ` ${t.who}: ${t.what}`,
    (t.status === "open" || t.status === "late") && t.by && el("small", {}, ` by ${longTime(t.by)}`)))));
  if (e.held) {
    const key = `${data.key}/${e.id}/${e.end}`;
    if (!meetingNotes.has(key)) {
      meetingNotes.set(key, null);
      call(`/api/calendar/${e.id}/notes`).then((x) => meetingNotes.set(key, x.notes), () => meetingNotes.delete(key)).then(() => { if (meetingNotes.has(key)) { delete drawn.calendar; draw(); } });
    }
    const notes = meetingNotes.get(key);
    let list = null, skip = false;
    for (const line of (notes || "").split("\n").slice(1)) { // the first line is the title
      const head = line.match(/^\*\*(.+)\*\*$/);
      if (head) skip = head[1] === "To do" && !!e.todo; // shown above, as they are now
      if (skip) continue;
      if (line.startsWith("- ")) {
        if (!list) out.push(list = el("ul", {}));
        list.append(el("li", {}, line.slice(2)));
      } else {
        list = null;
        if (line.trim()) out.push(head ? el("h4", {}, head[1]) : el("p", {}, line.replaceAll("**", "")));
      }
    }
    if (notes === null) out.push(el("p", { class: "quiet" }, "Getting the notes..."));
    if (notes === "") out.push(el("p", { class: "quiet" }, "There are no notes of this meeting."));
  }
  return out.length ? [el("div", { class: "outcome" }, ...out)] : [];
}
const mondayOf = (date) => addDays(date, -((new Date(date).getUTCDay() + 6) % 7));

function turnWeek(n) {
  week = n === 0 ? 0 : week + n;
  chosenEvent = null;
  draw();
}
function drawCalendar(body) {
  if (!body.firstChild) {
    body.append(
      el("div", { class: "tools" },
        el("button", { class: "plain", "aria-label": "Previous week", onclick: () => turnWeek(-1) }, icon("M15 5l-7 7 7 7", 18)),
        el("button", { class: "plain", onclick: () => turnWeek(0) }, "Today"),
        el("button", { class: "plain", "aria-label": "Next week", onclick: () => turnWeek(1) }, icon("M9 5l7 7-7 7", 18)),
        el("h3", { id: "week-name", "aria-live": "polite" }),
        data.plans && el("button", { class: "primary", id: "calendar-new", onclick: () => editEntry(null, week === 0 ? isoDay(data.now) : addDays(mondayOf(isoDay(data.now)), 7 * week)) }, "New entry"),
        el("button", { class: "plain", id: "calendar-pick", "aria-expanded": "false", onclick: () => $("calendar-pick").setAttribute("aria-expanded", String($("calendar-split").classList.toggle("picking"))) }, "Calendars")),
      el("div", { class: "split", id: "calendar-split" },
        el("div", { class: "calendars", id: "calendar-people", role: "group", "aria-label": "Whose calendars to show" }),
        el("div", { class: "weekview", id: "weekview" })),
      el("p", { class: "picked", id: "picked", hidden: "" }));
    delete drawn.calendar;
    delete drawn["calendar-people"];
  }
  drawCalendars();
  const today = isoDay(data.now);
  const monday = addDays(mondayOf(today), 7 * week);
  const days = Array.from({ length: 7 }, (_, i) => addDays(monday, i));
  if (!changed("calendar", [monday, today, clock(data.now), data.calendar, data.holidays, data.leave, showOff, chosenEvent, shownCalendars(), data.people])) return;

  const year = dateText(days[6], { year: "numeric" });
  $("week-name").textContent = `${dateText(monday, { day: "numeric", month: "short" })} – ${dateText(days[6], { day: "numeric", month: "short" })} ${year}, week ${weekNumber(monday)}`;
  const columns = days.map((date) => {
    const column = el("div", { class: "daycol" + (date === today ? " today" : "") + (data.holidays[date] || new Date(date).getUTCDay() % 6 === 0 ? " free" : ""),
      onclick: (c) => { if (c.target === column && data.plans) editEntry(null, date, Math.min(47, Math.floor(c.offsetY / HOUR * 2)) * 30); } });
    for (const x of onDay(date)) {
      const block = el("button", { class: "meet" + (x.e.end <= data.now ? " past" : ""), "data-event": x.e.id, "aria-current": String(x.e.id === chosenEvent),
        title: `${clock(x.e.start)}–${clock(x.e.end)} ${x.e.title}\n${x.e.who.join(", ")}`, onclick: () => { chosenEvent = chosenEvent === x.e.id ? null : x.e.id; draw(); } },
        el("b", {}, x.e.title), el("span", {}, `${clock(x.e.start)}–${clock(x.e.end)}`), el("span", {}, x.e.who.join(", ")));
      block.style.setProperty("--whose", calendarColor(x.e.ids.find(isShown) ?? x.e.ids[0]));
      Object.assign(block.style, { top: x.from / 60 * HOUR + "px", height: (x.to - x.from) / 60 * HOUR - 2 + "px", left: x.lane / x.lanes * 100 + "%", width: `calc(${100 / x.lanes}% - 3px)` });
      column.append(block);
    }
    if (date === today) {
      const line = el("div", { class: "nowline" });
      line.style.top = minutes(data.now) / 60 * HOUR + "px";
      column.append(line);
    }
    return column;
  });
  const hours = el("div", { class: "hours", "aria-hidden": "true" }, ...Array.from({ length: 24 }, (_, h) => el("span", {}, `${String(h).padStart(2, "0")}:00`)));
  const heads = days.map((date) => el("div", { class: "dayhead" + (date === today ? " today" : "") },
    el("span", {}, dateText(date, { weekday: "short" })), el("b", {}, dateText(date, { day: "numeric" })), data.holidays[date] && el("small", { title: data.holidays[date] }, data.holidays[date]),
    ...shownMeetings().filter((e) => e.allday && isoDay(e.start) === date).map((e) => {
      const entry = el("button", { class: "allday", "data-event": e.id, "aria-current": String(e.id === chosenEvent), title: `${e.title}\n${e.who.join(", ")}`,
        onclick: () => { chosenEvent = chosenEvent === e.id ? null : e.id; draw(); } }, e.title);
      entry.style.setProperty("--whose", calendarColor(e.ids.find(isShown) ?? e.ids[0]));
      return entry;
    }),
    offOn(date).length > 0 && el("div", { class: "offs" }, ...offOn(date).map((x) => {
      const entry = el("button", { class: "off" + (x.open ? " open" : ""), "data-event": x.id, "aria-current": String(x.id === chosenEvent), title: `${x.name} ${offText(x)}`,
        onclick: () => { chosenEvent = chosenEvent === x.id ? null : x.id; draw(); } }, x.kind === "sick" ? `Sick: ${x.name}` : x.open ? `${x.name}?` : x.name);
      entry.style.setProperty("--whose", OFF_COLORS[x.kind]);
      return entry;
    }))));
  const view = $("weekview");
  const first = !view.firstChild;
  const scroll = view.scrollTop;
  const focused = document.activeElement?.dataset?.event;
  view.replaceChildren(el("div", { class: "weekhead" }, el("div", {}), ...heads), el("div", { class: "weekgrid" }, hours, ...columns));
  // It opens at the start of the morning, or earlier if something is on before that.
  view.scrollTop = first ? Math.max(0, Math.min(8, ...days.flatMap((d) => onDay(d).map((x) => Math.floor(x.from / 60)))) * HOUR - 8) : scroll;
  if (focused) view.querySelector(`[data-event="${focused}"]`)?.focus();

  const picked = shownMeetings().find((e) => e.id === chosenEvent);
  const off = showOff && data.leave.find((x) => x.id === chosenEvent);
  $("picked").hidden = !picked && !off;
  if ($("picked").dataset.id !== String(chosenEvent)) { $("picked").dataset.id = chosenEvent; $("picked").scrollTop = 0; }
  if (off) {
    const long = (date) => dateText(date, { weekday: "long", day: "numeric", month: "long" });
    $("picked").replaceChildren(el("strong", {}, `${off.name} ${offText(off)}`), ` ${long(off.first)}${off.last === off.first ? "" : ` to ${long(off.last)}`}`
      + (off.kind === "vacation" ? `, ${off.days} ${off.days === 1 ? "day" : "days"}` : "") + (off.why ? `: ${off.why}` : "") + "." + (off.state ? ` ${off.state}.` : ""),
      ...(off.yours ? [el("span", { class: "buttons" }, el("button", { class: "plain", onclick: () => removeEntry({ id: off.id, title: "Your time off" }) }, "Remove"))] : []));
  }
  if (picked) $("picked").replaceChildren(el("strong", {}, picked.title), ` ${picked.allday ? dateText(isoDay(picked.start), { weekday: "long", day: "numeric", month: "long" }) : `${longTime(picked.start)} – ${clock(picked.end)}`}.` + (picked.who.join() === "You" ? "" : ` With ${picked.who.join(", ")}.`),
    ...outcome(picked),
    ...(picked.yours ? [el("span", { class: "buttons" }, el("button", { class: "plain", onclick: () => editEntry(picked) }, "Change"), el("button", { class: "plain", onclick: () => removeEntry(picked) }, "Remove"))] : []));
}

// --- start
$("start").addEventListener("click", () => menu($("start-menu").hidden));
document.addEventListener("pointerdown", (e) => { if (!e.target.closest("#start-menu, #start")) menu(false); });
// A click inside the chat happens in Element's page, which this one only notices by losing the focus to it.
addEventListener("blur", () => {
  if (document.activeElement?.closest("#w-chat")) { front("chat"); menu(false); }
});
document.addEventListener("keydown", (e) => { if (e.key === "Escape") { menu(false); closeFileMenu(); closeFlyout(); } });
document.addEventListener("pointerdown", (e) => { if (!e.target.closest("#flyout, #bell, #net, #sound")) closeFlyout(); });
$("bell").addEventListener("click", () => openFlyout("bell"));
$("net").addEventListener("click", () => openFlyout("net"));
$("sound").addEventListener("click", () => openFlyout("sound"));
$("clock").addEventListener("click", () => setOpen("calendar", true));
$("login").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await call("/api/login", { password: $("password").value });
    $("password").value = $("login-error").textContent = "";
    await refresh();
  } catch (error) { $("login-error").textContent = error.message; }
});
attempt(refresh);
setInterval(() => { if (data && !document.hidden) refresh().catch(() => {}); }, 10000);
setInterval(() => { drawClock(); drawLock(); idle(); if (data && !document.hidden) lookOut(); }, 5000);
document.addEventListener("visibilitychange", () => { if (data && !document.hidden) refresh().catch(() => {}); });
