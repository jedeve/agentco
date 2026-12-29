"use strict";
const $ = (id) => document.getElementById(id);
const COLORS = ["#9a3f5c", "#8a5a12", "#23744a", "#5b4a9c", "#1f6f86", "#a34a22", "#52606f"];
const APPS = {
  mail: { name: "Mail", color: "#1c56bd", icon: "M3 6h18v13H3zM3 7l9 7 9-7" },
  employees: { name: "Employees", color: "#5b4a9c", icon: "M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM2 21v-1a6 6 0 0 1 6-6h2a6 6 0 0 1 6 6v1M16 3.5a4 4 0 0 1 0 7M18.500 14.500a6 6 0 0 1 3.500 5.500v1" },
  calendar: { name: "Calendar", color: "#b5432a", icon: "M4 6h16v14H4zM4 11h16M8 3v5M16 3v5" },
  company: { name: "Company", color: "#23744a", icon: "M4 20V10M10 20V4M16 20v-7M22 20H2" },
  write: { name: "Write mail", icon: "M4 20l4-1L20 7l-3-3L5 16zM14 7l3 3", hidden: true },
};
const memory = { // this browser only: which company, which windows
  get(key, other) { try { return JSON.parse(localStorage.getItem("pc:" + key)) ?? other; } catch { return other; } },
  set(key, value) { try { localStorage.setItem("pc:" + key, JSON.stringify(value)); } catch { /* fine without */ } },
};

let data = null;
let company = memory.get("company", null);
let open = memory.get("open", { mail: true, company: true, calendar: true });
let order = ["company", "calendar", "mail", "employees", "write"]; // back to front
let folder = "in";
let current = null; // the mail being read
let person = null; // the employee being looked at
let search = "";
let draft = null; // { reply_to, to, subject, body }
let newest = 0;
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
  try {
    response = await fetch(url, options);
  } catch {
    throw new Error("The office can't be reached. Is the bot running?");
  }
  if (response.status === 401 && path !== "/api/login") { showLogin(); throw Object.assign(new Error("Please log in again."), { status: 401 }); }
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) throw Object.assign(new Error(answer.error || "That didn't work. Try again."), { status: response.status });
  return answer;
}
let toastTimer;
function toast(text) {
  $("toast").textContent = text.replace(/\*\*/g, "");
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
  const asked = company;
  let got;
  try {
    got = await call("/api/state");
  } catch (e) {
    if (e.status === 404 && company) { company = null; memory.set("company", null); again = true; return; } // that company is gone
    throw e;
  }
  if (asked !== company) { again = true; return; } // you switched while it was loading
  const top = Math.max(0, ...got.mails.filter((m) => m.direction === "in").map((m) => m.id));
  if (data && data.key === got.key && top > newest) {
    const mail = got.mails.find((m) => m.id === top);
    toast(`New mail from ${mail.name}: ${mail.subject}`);
  }
  newest = top;
  data = got;
  $("login").hidden = true;
  $("desktop").hidden = false;
  draw();
}
function showLogin() {
  data = null;
  draft = null;
  open.write = false;
  $("desktop").hidden = true;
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
function setOpen(id, value) {
  open[id] = value;
  if (id === "write" && !value) draft = null;
  memory.set("open", { ...open, write: false });
  if (value) front(id);
  draw();
}
function front(id) {
  order = [...order.filter((x) => x !== id), id];
  order.forEach((x, i) => { if ($("w-" + x)) $("w-" + x).style.zIndex = i + 1; });
}
function makeWindow(id) {
  const head = el("header", {}, el("h2", {}, APPS[id].name), el("button", { class: "close", "aria-label": `Close ${APPS[id].name}`, onclick: () => { if (id !== "write" || mayDiscard()) setOpen(id, false); } }, icon("M5 5l14 14M19 5L5 19", 18)));
  const win = el("section", { class: "window", id: "w-" + id, "aria-label": APPS[id].name }, head, el("div", { class: "content" }));
  win.addEventListener("pointerdown", () => front(id), true);
  head.addEventListener("pointerdown", (e) => {
    if (e.target.closest("button") || innerWidth <= 760) return;
    const box = win.getBoundingClientRect();
    const dx = e.clientX - box.left, dy = e.clientY - box.top;
    head.setPointerCapture(e.pointerId);
    const move = (m) => {
      win.style.right = "auto";
      win.style.left = Math.min(innerWidth - 100, Math.max(100 - box.width, m.clientX - dx)) + "px";
      win.style.top = Math.min(innerHeight - 110, Math.max(0, m.clientY - dy)) + "px";
    };
    const stop = () => { head.removeEventListener("pointermove", move); head.removeEventListener("pointerup", stop); head.removeEventListener("pointercancel", stop); };
    head.addEventListener("pointermove", move);
    head.addEventListener("pointerup", stop);
    head.addEventListener("pointercancel", stop);
  });
  return win;
}

function draw() {
  if (!data) return;
  const unread = data.mails.filter((m) => m.direction === "in" && !m.seen).length;
  document.title = (unread ? `(${unread}) ` : "") + data.company;
  for (const id of Object.keys(APPS)) {
    if (!open[id]) { $("w-" + id)?.remove(); delete drawn[id]; delete drawn[id + "-read"]; continue; }
    if (!$("w-" + id)) { $("windows").append(makeWindow(id)); front(order.at(-1)); }
    const body = $("w-" + id).querySelector(".content");
    ({ mail: drawMail, employees: drawEmployees, company: drawCompany, calendar: drawCalendar, write: drawWrite })[id](body);
  }
  if (open.mail) $("w-mail").querySelector("h2").textContent = unread ? `Mail, ${unread} unread` : "Mail";
  if (changed("tasks", [open, unread])) {
    $("tasks").replaceChildren(...Object.entries(APPS).filter(([id, app]) => !app.hidden || open[id]).map(([id, app]) =>
      el("button", { "aria-pressed": String(!!open[id]), "aria-label": app.name, onclick: () => taskClick(id) }, icon(app.icon), app.name)));
  }
  if (changed("menu", [data.companies, data.key, data.paused])) drawMenu();
  drawClock();
}
function taskClick(id) {
  if (open[id] && order.at(-1) !== id) front(id); // behind another window: bring it forward first, as on any PC
  else if (id === "write" && open[id]) front(id); // closing it here would throw away what you typed
  else setOpen(id, !open[id]);
}
function drawClock() {
  if (data) $("clock").textContent = format(Date.now() / 1000, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}
function drawMenu() {
  const others = data.companies.length > 1 ? [el("h2", {}, "Companies"), ...data.companies.map((c) => el("button", { "aria-current": String(c.key === data.key), onclick: () => switchTo(c.key) }, c.name))] : [];
  $("start-menu").replaceChildren(
    el("h2", {}, data.company),
    ...Object.entries(APPS).filter(([, app]) => !app.hidden).map(([id, app]) => el("button", { onclick: () => { menu(false); setOpen(id, true); } }, app.name)),
    ...others,
    el("h2", {}, "Office"),
    el("button", { onclick: () => { menu(false); attempt(async () => { const paused = !data.paused; await call("/api/pause", { paused }); await refresh(); toast(paused ? "The company is paused. Everyone goes quiet." : "Back to work, everyone."); }); } }, data.paused ? "Resume the company" : "Pause the company"),
    el("button", { onclick: () => { menu(false); attempt(async () => { await call("/api/logout", {}); showLogin(); }); } }, "Log out"),
  );
}
function menu(show) {
  $("start-menu").hidden = !show;
  $("start").setAttribute("aria-expanded", String(show));
}
function switchTo(key) {
  menu(false);
  if (key === data.key || !mayDiscard()) return;
  company = key;
  memory.set("company", key);
  current = null;
  person = null;
  draft = null;
  open.write = false;
  attempt(refresh);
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
        el("button", { class: "plain", id: "do-delete", onclick: remove }, "Delete")),
      el("p", { class: "notice", id: "notice", hidden: "" }),
      el("div", { class: "split", id: "split" },
        el("div", { class: "side" }, el("div", { class: "tabs", id: "tabs" }), el("div", { class: "list", id: "list" })),
        el("article", { class: "read", id: "read" })));
  }
  const mails = data.mails.filter((m) => m.direction === folder);
  if (current && !mails.some((m) => m.id === current)) current = null;
  $("notice").textContent = data.notice;
  $("notice").hidden = !data.notice;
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
      !mine && (m.to.length > 1 || m.cc.length > 0) && el("small", {}, "To " + names(m.to)),
      m.cc.length > 0 && el("small", {}, "CC " + names(m.cc)))),
    el("div", { class: "text" }, m.body),
    m.file && el("a", { class: "file", href: `/api/mail/${m.id}/file?c=${encodeURIComponent(data.key)}` }, "Download " + m.file),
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
  write({ to: [], cc: [], subject: "Fwd: " + m.subject, body: `\n\n--- Forwarded mail from ${who}, ${longTime(m.ts)} ---\n${m.file ? `(attached: ${m.file})\n` : ""}${m.body}` });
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
    ["Salary", p.salary && `${number(p.salary)} a year`],
    ["Here since", p.hired && date(p.hired)],
    ["Last raise", "raised" in p && (p.raised ? date(p.raised) : "None yet")],
    ["Hours today", p.hours?.join(" to ")],
    ["Channels", p.channels.join(", ")],
  ].filter(([, value]) => value);
  return [
    el("div", { class: "from" }, face(p.name), el("div", {}, el("h3", {}, p.name), el("small", {}, p.role))),
    p.mail && el("p", {}, el("button", { class: "primary", onclick: () => write({ to: [{ id: p.id, name: p.name }], cc: [], subject: "", body: "" }) }, "Write mail")),
    el("dl", {}, ...facts.flatMap(([name, value]) => [el("dt", {}, name), el("dd", {}, value)])),
    ...(p.proposals || []).map((summary) => el("div", { class: "ask" }, el("strong", {}, summary), el("span", {}, "Waiting for your answer. Reply to HR by mail."))),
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

// --- writing
function mayDiscard() {
  const typed = draft && $("write-body") && $("write-body").value.trim() && $("write-body").value !== draft.body;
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
      const found = [...data.groups, ...data.people].find((x) => x.id === select.value);
      if (found) { chosen.push({ id: found.id, name: found.name }); fill(true); }
    } },
    el("option", { value: "" }, chosen.length ? "Add more" : "Choose someone"),
    el("optgroup", { label: "Groups" }, ...data.groups.map((g) => option(g, `${g.name} (${g.size})`))),
    el("optgroup", { label: "People" }, ...data.people.map((p) => option(p, `${p.name}, ${p.role}`))));
    box.replaceChildren(...chosen.map((x, i) => el("button", { type: "button", class: "chip", "aria-label": `Remove ${x.name}`, onclick: () => { chosen.splice(i, 1); for (const k of ["to", "cc"]) lines[k](); } }, x.name + " \u00d7")), select);
    if (focus) { lines[key === "to" ? "cc" : "to"](); $("write-" + key)?.focus(); }
  };
  lines[key] = () => fill(false);
  return box;
}
const lines = {}; // redraws each address line
function drawWrite(body) {
  if (!draft) { draft = { to: [], cc: [], subject: "", body: "" }; }
  if (!changed("write", true)) return; // never redraw while you type
  const to = addresses("to"), cc = addresses("cc");
  const text = el("textarea", { id: "write-body", required: "", maxlength: 5000 });
  text.value = draft.body;
  body.replaceChildren(el("form", { class: "form", onsubmit: send },
    el("label", { for: "write-to" }, "To"), to,
    el("label", { for: "write-cc" }, "CC"), cc,
    el("label", { for: "write-subject" }, "Subject"), el("input", { id: "write-subject", value: draft.subject, maxlength: 150 }),
    el("label", { for: "write-body" }, "Message"), text,
    el("p", { class: "error", id: "write-error", role: "alert" }),
    el("button", { class: "primary", id: "write-send" }, "Send")));
  lines.to();
  lines.cc();
}
async function send(event) {
  event.preventDefault();
  const button = $("write-send");
  const mail = { subject: $("write-subject").value, body: $("write-body").value, to: draft.to.map((x) => x.id), cc: draft.cc.map((x) => x.id) };
  if (draft.reply_to) mail.reply_to = draft.reply_to;
  if (!mail.to.length) { $("write-error").textContent = "Choose who it is for."; return; }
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

// --- the small windows
const number = (v) => new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 }).format(v);
function drawCompany(body) {
  if (!changed("company", [data.stats, data.out, data.ongoing, data.holiday, data.paused])) return;
  body.replaceChildren(el("div", { class: "pad" },
    data.paused && el("p", {}, "The company is paused."),
    data.holiday && el("p", {}, `Today is ${data.holiday}. The office is closed.`),
    ...data.stats.map((s) => s.max === null
      ? el("div", { class: "stat" }, el("span", { class: "name" }, s.name), el("b", {}, number(s.value)))
      : el("div", {}, el("div", { class: "stat" }, el("span", { class: "name" }, s.name), el("span", {}, `${number(s.value)} of ${number(s.max)}`)), el("progress", { max: s.max, value: s.value, "aria-label": s.name }))),
    data.out.length > 0 && el("p", { class: "small" }, "Out: " + data.out.map((p) => `${p.name} (back ${p.back})`).join(", ")),
    data.ongoing.length > 0 && el("h3", {}, "Going on now"),
    ...data.ongoing.map((x) => el("p", { class: "small" }, x))));
}
function drawCalendar(body) {
  const now = Math.floor(data.now / 60);
  if (!changed("calendar", [data.calendar.map((e) => [e, e.end / 60 <= now, e.start / 60 <= now]), day(data.now)])) return;
  const line = (e) => el("div", { class: "event" + (e.end <= data.now ? " past" : "") }, el("b", {}, clock(e.start)),
    el("div", {}, e.title + (e.start <= data.now && data.now < e.end ? " (now)" : ""), el("div", { class: "small" }, (e.today ? "" : format(e.start, { weekday: "long" }) + ". ") + e.who.join(", "))));
  const today = data.calendar.filter((e) => e.today), later = data.calendar.filter((e) => !e.today);
  body.replaceChildren(el("div", { class: "pad" }, el("h3", {}, "Today"),
    ...(today.length ? today.map(line) : [el("p", { class: "small" }, "Nothing planned.")]),
    later.length > 0 && el("h3", {}, "Coming up"), ...later.map(line)));
}

// --- start
$("icons").append(...Object.entries(APPS).filter(([, app]) => !app.hidden).map(([id, app]) =>
  el("button", { onclick: () => setOpen(id, true) }, el("span", { class: "tile", color: app.color }, icon(app.icon, 30)), el("span", { class: "label" }, app.name))));
$("start").addEventListener("click", () => menu($("start-menu").hidden));
document.addEventListener("pointerdown", (e) => { if (!e.target.closest("#start-menu, #start")) menu(false); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") menu(false); });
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
setInterval(drawClock, 5000);
document.addEventListener("visibilitychange", () => { if (data && !document.hidden) refresh().catch(() => {}); });
