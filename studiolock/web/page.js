"use strict";
// What is shown comes from other programs: it goes on the page as text, never as HTML.

const KEY = location.hash.slice(1) || sessionStorage.getItem("key") || "";
sessionStorage.setItem("key", KEY);
history.replaceState(null, "", "/");                    // the key doesn't stay in the address
const COLORS = ["#2bb3a9", "#f07b5a", "#8f87ee", "#5dbb85", "#6aa9e9", "#e68bc9", "#a9c24f", "#b83280"];
const YES = "Studio Lock asks on your screen. Click Yes there.";
const byId = id => document.getElementById(id);
let grant = "", dragged = null, asking = false;         // grant: from the person's Yes, for as long as this page is open

function make(tag, words, name, ...inside) {
  const made = document.createElement(tag);
  if (words) made.textContent = words;
  if (name) made.className = name;
  made.append(...inside);
  return made;
}

const given = [];                                       // which project has which color: no two the same until all are used
function color(text) {
  if (!given.includes(text)) given.push(text);
  return COLORS[given.indexOf(text) % COLORS.length];
}

const gb = number => number === null || number === undefined ? "?" : number.toFixed(1) + " GB";
const time = count => count < 1 ? "under 1 min" : count < 90 ? Math.round(count) + " min" : (count / 60).toFixed(1) + " h";

function say(words) {
  byId("message").textContent = words;
  byId("message").hidden = !words;
  clearTimeout(say.timer);
  say.timer = setTimeout(() => say(""), 6000);
}

async function call(path, body, more) {
  const headers = { "X-Studio-Lock-Key": KEY, "X-Studio-Lock-Grant": grant };
  const answer = await fetch(path, body ? { method: "POST", headers, body: JSON.stringify(body), ...more } : { headers });
  const said = await answer.json();
  if (!answer.ok) throw new Error(said.error);
  return said;
}

async function act(body, meanwhile) {
  const emergency = body.do === "break";                // never held back by another question
  if (asking && !emergency) return;
  asking = asking || !emergency;
  say(meanwhile);
  let said = null;
  try {
    said = await call("act", body);
    grant = said.grant || grant;
    say(said.said);
  } catch (error) { say(error.message); }
  if (!emergency) asking = false;
  look();
  return said;
}

function button(words, label, pressed, off) {
  const made = make("button", words);
  made.setAttribute("aria-label", label);
  made.disabled = !!off;
  made.onclick = pressed;
  return made;
}

function row(one, end, ...lines) {
  const dot = make("span", "", "dot");
  dot.style.setProperty("--color", color(one.project || one.owner));
  return make("li", "", "", make("div", "", "top", dot, make("b", one.agent || one.project || one.owner), make("span", one.job), end), ...lines);
}

const where = one => one.agent ? (one.project || one.owner) + ", " : "";   // else the row starts with it

function runs(one) {
  const things = one.resources.length ? "with " + one.resources.join(", ") + ", " : "";
  const made = row(one, make("span", time(one.minutes), "end"), make("p", where(one) + things + "using " + gb(one.memory_now_gb), "more"));
  if (one.paused) made.append(make("p", "Paused: " + one.paused_why, "warn", button("Resume", "Resume " + one.job, () =>
    act({ do: "resume", job: one.hold }, grant ? "" : YES))));
  return made;
}

function waits(one, place, all) {
  const move = (job, before) => act({ do: "move", job, before }, grant ? "" : YES);
  const made = row(one, make("span", "", "",
    button("↑", "Move up: " + one.job, () => move(one.name, all[place - 1].name), place === 0),
    button("↓", "Move down: " + one.job, () => move(all[place + 1].name, one.name), place === all.length - 1)),
  make("p", one.why + "."), make("p", where(one) + "waiting " + time(one.minutes), "more"));
  made.draggable = true;
  made.ondragstart = () => { dragged = one.name; };
  made.ondragend = () => { dragged = null; };
  made.ondragover = event => { event.preventDefault(); made.className = "over"; };
  made.ondragleave = () => { made.className = ""; };
  made.ondrop = event => { event.preventDefault(); if (dragged && dragged !== one.name) move(dragged, one.name); };
  return made;
}

function thing(one) {
  const [words, name] = one.down ? ["down", "bad"] : one.held_by ? ["in use", "warn"] : ["free", "good"];
  const about = one.down || (one.held_by ? one.held_by.job + " (" + one.held_by.owner + ")" : one.note);
  return make("li", "", "", make("div", "", "top", make("b", one.name), make("span", words, name)), make("p", about, "more"));
}

function ended(one) {
  const when = new Date(one.time).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const waited = one.waited_minutes >= 1 ? ", waited " + time(one.waited_minutes) : "";
  const most = one.peak_mem_gb === null || one.peak_mem_gb === undefined ? "" : ", " + gb(one.peak_mem_gb) + " at most";
  return row(one, make("span", one.outcome, one.outcome === "ok" ? "good" : "bad"),
    make("p", where(one) + when + ", ran " + time(one.held_minutes) + waited + most, "more"));
}

function part(size, total, words, shade, name) {
  const made = make("i", "", name);
  made.style.width = 100 * Math.max(0, size) / total + "%";
  made.style.setProperty("--color", shade || "var(--soft)");
  made.title = words;
  return made;
}

function show(now) {
  const total = now.machine.memory_gb || 1, free = now.live.free_memory_gb, busy = now.live.cpu_percent;
  const others = total - free - now.running.reduce((sum, one) => sum + (one.memory_now_gb || 0), 0);
  const list = (id, rows, none) => byId(id).replaceChildren(...(rows.length ? rows : [make("li", none, "empty")]));
  const phone = now.mode.mode !== "normal" && now.turned_by.startsWith("phone: ") ? now.turned_by.slice(7) : "";
  byId("state").textContent = now.machine.name + ", live" + (phone && ". Your phone " + phone + " turned the switch");
  const broken = now.lockdown !== null;
  byId("glass").hidden = broken;
  byId("restore").hidden = !broken;
  for (const one of document.querySelectorAll("[data-mode]")) {
    one.setAttribute("aria-pressed", one.dataset.mode === now.mode.mode);
    one.disabled = broken;
  }
  byId("memory").replaceChildren(
    ...now.running.map(one => part(one.memory_now_gb, total, one.job + ": " + gb(one.memory_now_gb), color(one.project || one.owner))),
    part(others, total, "everything else: " + gb(others)),
    part(Math.min(now.machine.floor_gb, free), total, gb(now.machine.floor_gb) + " always stays free", "", "kept"));
  byId("memory-words").textContent = gb(free) + " free of " + gb(total);
  byId("processor").replaceChildren(part(busy || 0, 100, "processor"));
  byId("processor-words").textContent = busy === null ? "?" : Math.round(busy) + "% busy";
  byId("graphics").textContent = now.graphics.words || "";
  list("running", now.running.map(runs), "Nothing runs.");
  if (!dragged) list("waiting", now.waiting.map(waits), "Nothing waits. When jobs do, you can change their order here.");
  list("things", now.resources.map(thing), "Phones, ports and other named things show here when a job uses one.");
  list("finished", now.finished.map(ended), "Jobs that ended show here.");
  if (now.phone_link) showPhones(now.phone_link);
}

async function look() {
  clearTimeout(look.timer);
  try { show(await call("status")); } catch (error) {
    byId("state").textContent = error instanceof TypeError ? "Not connected. Open Studio Lock again." : error.message;
  }
  look.timer = setTimeout(look, document.hidden ? 20000 : 2000);
}

for (const one of document.querySelectorAll("[data-mode]"))
  one.onclick = () => act({ do: "switch", mode: one.dataset.mode }, one.dataset.mode === "paused" ? "" : YES);
byId("glass").onclick = () => act({ do: "break" }, YES);
byId("restore").onclick = () => act({ do: "restore" }, YES);
look();
