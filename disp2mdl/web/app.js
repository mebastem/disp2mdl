import { View, add, sub, len, norm } from "/web/view.js";

const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
const KEY = $("meta[name=key]").content;
const el = (tag, props = {}, ...kids) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) k in n && k !== "list" ? n[k] = v : n.setAttribute(k, v);
  n.append(...kids.filter(k => k != null)); return n;
};
const count = (n, one, many = one + "s") => `${n.toLocaleString("en")} ${n === 1 ? one : many}`;
const mb = b => b >= 1e8 ? `${Math.round(b / 1e6)} MB` : b >= 1e5 ? `${(b / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1e3))} KB`;
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const later = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(fn, ms, ...a); }; };

async function api(path, { body, method, headers, raw, signal } = {}) {
  const r = await fetch("/api/" + path, { method: method || (body !== undefined ? "POST" : "GET"), signal,
    headers: { "X-Key": KEY, ...(body !== undefined && !(body instanceof Blob) ? { "Content-Type": "application/json" } : {}), ...headers },
    body: body === undefined ? undefined : body instanceof Blob ? body : JSON.stringify(body) });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || `The app returned an error (${r.status}).`);
  return raw ? r : r.json();
}
function say(title, text) { const d = $("#message"); d.querySelector("h2").textContent = title; d.querySelector("p").textContent = text; if (!d.open) d.showModal(); }

// ================================================================ choosing a map
let maps = [], chosen = null, sort = { key: "opened", dir: -1 };
const ago = t => { if (!t) return ""; const d = (Date.now() / 1000 - t) / 86400; return d < 1 / 24 ? "Just now" : d < 1 ? "Today" : d < 2 ? "Yesterday" : new Date(t * 1000).toLocaleDateString(); };

async function loadMaps() { try { maps = await api("maps"); } catch (e) { say("Could not list your maps", e.message); } drawMaps(); }
function shownMaps() {
  const q = $("#map-search").value.trim().toLowerCase(), flat = $("#show-flat").checked;
  const rows = maps.filter(m => (flat || m.displacements) && (!q || `${m.name} ${m.game}`.toLowerCase().includes(q)));
  const { key, dir } = sort;
  return rows.sort((a, b) => (typeof a[key] === "string" ? a[key].localeCompare(b[key]) : a[key] - b[key]) * dir || b.displacements - a.displacements || a.name.localeCompare(b.name));
}
function drawMaps() {
  const rows = shownMaps();
  if (!rows.some(m => m.path === chosen)) chosen = null;
  $("#maps tbody").replaceChildren(...rows.map(m => {
    const tr = el("tr", { title: m.path }, el("td", { textContent: m.name }), el("td", { textContent: m.game }),
      el("td", { className: "num", textContent: m.displacements.toLocaleString("en") }), el("td", { className: "num", textContent: mb(m.size) }), el("td", { textContent: ago(m.opened) }));
    tr.classList.toggle("on", m.path === chosen);
    tr.onclick = () => { chosen = m.path; markMap(); }; tr.ondblclick = () => openMap(m.path); tr.dataset.path = m.path; return tr;
  }));
  $$("#maps th").forEach(th => { if (th.dataset.sort === sort.key) th.setAttribute("aria-sort", sort.dir > 0 ? "ascending" : "descending"); else th.removeAttribute("aria-sort"); });
  const none = $("#maps-empty"); none.hidden = rows.length > 0;
  none.textContent = maps.length ? "No map matches. Try another word, or use Browse to pick a file." : "No Source games were found on this PC. Use Browse to pick a .bsp file, or drop one here.";
  markMap();
}
function markMap() { $$("#maps tbody tr").forEach(tr => tr.classList.toggle("on", tr.dataset.path === chosen)); $("#open").disabled = !chosen; }
$$("#maps th").forEach(th => th.firstElementChild.onclick = () => { const k = th.dataset.sort; sort = { key: k, dir: sort.key === k ? -sort.dir : k === "name" || k === "game" ? 1 : -1 }; drawMaps(); });
$("#map-search").oninput = drawMaps; $("#show-flat").onchange = drawMaps;
$("#open").onclick = () => openMap(chosen);
$("#browse").onclick = async () => { const { path } = await api("browse", { body: {} }); if (path) openMap(path); };
$("#chooser").onkeydown = e => {
  if (!["ArrowDown", "ArrowUp", "Enter"].includes(e.key) || e.target.tagName === "BUTTON") return;
  if (e.key === "Enter") { if (chosen) openMap(chosen); return; }
  const rows = shownMaps(), i = rows.findIndex(m => m.path === chosen);
  chosen = rows[clamp(i + (e.key === "ArrowDown" ? 1 : -1), 0, rows.length - 1)]?.path ?? null; markMap(); e.preventDefault();
  $("#maps tr.on")?.scrollIntoView({ block: "nearest" });
};

let dragDepth = 0;
addEventListener("dragenter", e => { e.preventDefault(); dragDepth++; $("#drop").hidden = false; });
addEventListener("dragleave", () => { if (--dragDepth <= 0) { dragDepth = 0; $("#drop").hidden = true; } });
addEventListener("dragover", e => e.preventDefault());
addEventListener("drop", async e => {
  e.preventDefault(); dragDepth = 0; $("#drop").hidden = true;
  const f = e.dataTransfer.files[0]; if (!f) return;
  if (!/\.bsp$/i.test(f.name)) return say("That isn't a map", `${f.name} isn't a .bsp file.`);
  showLoading(f.name, "Copying the map");
  try { const { path } = await api("upload", { body: f, headers: { "X-Name": encodeURIComponent(f.name) } }); await openMap(path); }
  catch (err) { $("#loading").hidden = true; say("Could not open the map", err.message); }
});

function showLoading(name, stage) { $("#loading").hidden = false; $("#loading-name").textContent = name; $("#loading-stage").textContent = stage; }
async function openMap(path, folders) {
  if (!path) return;
  showLoading(path.split(/[\\/]/).pop().replace(/\.bsp$/i, ""), "Starting");
  try {
    await api("open", { body: { path, folders } });
    for (;;) {
      const p = await api("progress"); $("#loading-stage").textContent = p.stage;
      if (p.error) throw new Error(p.error);
      if (!p.busy) break;
      await new Promise(r => setTimeout(r, 90));
    }
    $("#loading-stage").textContent = "Drawing the terrain";
    await showMap(await (await api("map", { raw: true })).arrayBuffer());
  } catch (e) { say("Could not open this map", e.message); }
  $("#loading").hidden = true;
}

// ================================================================ the open map
let view, head = null, gen = 0;
const DEFAULTS = { sharp: 4, max: 512, light: 1, per: 64, reach: 8192, tiles: {}, materials: {} };
let edit = structuredClone(DEFAULTS), undo = [], redo = [];
let groups = [], models = [], sizes = [], selected = new Set(), hovered = -1, matTiles = [];

function parse(buf) {
  const n = new DataView(buf).getUint32(0, true), h = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, n))), base = 4 + n, out = {};
  const kind = { verts: Float32Array, normals: Float32Array, index: Uint32Array, lightmap: Uint16Array, worldPos: Float32Array, worldColor: Uint8Array, worldIndex: Uint32Array };
  for (const [k, [o, len]] of Object.entries(h.arrays)) out[k] = new kind[k](buf, base + o, len / kind[k].BYTES_PER_ELEMENT);
  return [h, out];
}
async function layers(info) {
  const out = {};
  await Promise.all(["base", "base2", "modulate", "detail"].map(async k => {
    const l = info[k]; if (!l) return;
    const srgb = k.startsWith("base") || (k === "detail" && info.detailMode !== 0), id = `${l.key}|${srgb}`;
    if (!cache.has(id)) cache.set(id, (async () => {
      const r = await api("texture?key=" + encodeURIComponent(l.key), { raw: true });
      return view.layerTexture(new Uint8Array(await r.arrayBuffer()), +r.headers.get("X-Width"), +r.headers.get("X-Height"), srgb);
    })());
    out[k] = await cache.get(id);
  }));
  return { info, tex: out };
}
let cache = new Map();

async function showMap(buf) {
  const mine = ++gen, [h, arrays] = parse(buf);
  $("#chooser").hidden = true; $("#editor").hidden = false;
  await view.ready(); if (mine !== gen) return;
  head = h; cache = new Map(); selected = new Set(); hovered = -1; undo = []; redo = []; sizes = []; groups = h.tiles.map(() => -1); models = []; thumbs.clear();
  matTiles = h.materials.map(() => []); h.tiles.forEach((t, i) => matTiles[t.mat].push(i));
  view.load(h, arrays); stopBaking();
  document.title = `${h.name} · disp2mdl`; $("#map-name").textContent = h.name;
  $("#map-info").textContent = [h.game, count(h.tiles.length, "displacement")].filter(Boolean).join(" · ");
  const saved = await api("project").catch(() => null);
  edit = { ...structuredClone(DEFAULTS), ...(saved || {}) };
  $("#saved").textContent = saved ? "Your earlier changes are back" : "";
  const loaded = await Promise.all(h.materials.map(layers)); if (mine !== gen) return;
  loaded.forEach((m, i) => view.setMaterial(i, m.info, m.tex)); view.map.originals = loaded;
  await applyMaterials(); drawMaterials(); overview(false); setTab("materials"); refresh(true);
  $("#hint").classList.remove("gone"); $("#gl").focus({ preventScroll: true });
}
async function applyMaterials() {
  await Promise.all(head.materials.map(async (_, i) => {
    const name = edit.materials[i], now = view.map.materials[i];
    if ((name || head.materials[i].name) === now.info.name) return;
    const m = name ? await layers(await api("material?name=" + encodeURIComponent(name))) : view.map.originals[i];
    view.setMaterial(i, m.info, m.tex);
  }));
}

// ---------------------------------------------------------------- sizes, same rules as the baker
const pow2 = (x, lo, hi) => Math.min(hi, Math.max(lo, 2 ** Math.round(Math.log2(Math.max(x, 1)))));
const isOut = i => edit.tiles[i]?.out ?? head.tiles[i].sky;
const boost = i => edit.tiles[i]?.x ?? 1;
function skinSize(i, sharp = edit.sharp) { const t = head.tiles[i], s = sharp / boost(i); return t.len.map(l => Math.max(pow2(l / s, 16, edit.max), t.n)); }
const skinBytes = ([w, h]) => w * h + 848;
const TRI_BYTES = 18.1, MODEL_BYTES = 1200;             // measured on exported models
function total(sharp) { let b = models.length * MODEL_BYTES; head.tiles.forEach((t, i) => { if (!isOut(i)) b += skinBytes(skinSize(i, sharp)) + t.count / 3 * TRI_BYTES; }); return b; }
const perPixel = (i, [w, h] = sizes[i]) => Math.max(head.tiles[i].len[0] / (w - 2 * Math.min(8, w >> 3)), head.tiles[i].len[1] / (h - 2 * Math.min(8, h >> 3)));
const capped = i => head.tiles[i].len.some((l, k) => l / (edit.sharp / boost(i)) > edit.max * 1.45 && sizes[i][k] >= edit.max);

function hue(k) { const h = (k * .61803 + .11) % 1 * 6, f = n => { const v = (n + h) % 6; return .92 - .62 * clamp(Math.min(v, 4 - v), 0, 1); }; return [f(5), f(3), f(1)]; }
const css = c => `rgb(${c.map(v => Math.round(v * 255)).join(" ")})`;

function refresh(regroup) {
  if (!head) return;
  sizes = head.tiles.map((_, i) => skinSize(i));
  pushTiles(); drawControls(); drawTotals(); drawSelection(); drawIssues();
  if (regroup) askGroups(); else { drawModels(); }
  wantBakes(); save();
}
function pushTiles() {
  head.tiles.forEach((_, i) => view.setTile(i, { w: sizes[i][0], h: sizes[i][1], upp: perPixel(i), color: groups[i] < 0 ? [.4, .45, .36] : hue(groups[i]),
    flags: (selected.has(i) ? 1 : 0) | (hoverSet.has(i) || i === hovered ? 2 : 0) | (isOut(i) ? 4 : 0) }));
  view.commitTiles();
}
let grouping = false, regroupAgain = false;
async function askGroups() {
  if (grouping) { regroupAgain = true; return; }        // one request at a time; a dragged slider only needs the last
  grouping = true; const mine = gen, leftOut = head.tiles.flatMap((_, i) => isOut(i) ? [i] : []);
  const g = await api("group", { body: { leftOut, maxTiles: edit.per, maxExtent: edit.reach } }).catch(() => null);
  grouping = false;
  if (regroupAgain) { regroupAgain = false; askGroups(); }
  if (!g || mine !== gen) return;
  groups = g; models = []; g.forEach((k, i) => { if (k >= 0) (models[k] ??= []).push(i); });
  pushTiles(); drawModels(); drawTotals(); drawSelection();
}

// ---------------------------------------------------------------- edits, undo, saving
function change(fn, regroup = false) { undo.push(JSON.stringify(edit)); if (undo.length > 200) undo.shift(); redo = []; fn(edit); after(regroup); }
async function after(regroup) { await applyMaterials(); drawMaterials(); refresh(regroup); }
function step(from, to) { if (!from.length) return; to.push(JSON.stringify(edit)); edit = JSON.parse(from.pop()); after(true); }
const tileEdit = (e, i, v) => { const t = { ...e.tiles[i], ...v }; if (t.x === 1) delete t.x; if (t.out === head.tiles[i].sky) delete t.out; if (Object.keys(t).length) e.tiles[i] = t; else delete e.tiles[i]; };
const store = later(async () => {
  try { await api("project", { method: "PUT", body: edit }); if (undo.length) $("#saved").textContent = "Saved"; } catch { $("#saved").textContent = "Not saved"; }
}, 500);
function save() { $("#undo").disabled = !undo.length; $("#redo").disabled = !redo.length; if (undo.length || redo.length) { $("#saved").textContent = "Saving…"; store(); } }
$("#undo").onclick = () => step(undo, redo); $("#redo").onclick = () => step(redo, undo);
$("#back").onclick = () => { gen++; stopBaking(); $("#editor").hidden = true; $("#chooser").hidden = false; document.title = "disp2mdl"; loadMaps(); };

// ---------------------------------------------------------------- baking the visible skins, biggest on screen first
const LANES = 4,            // the browser allows six requests at once: keep two free for everything else
   SKIN_MEMORY = 700e6;
let running = new Map(), failed = new Map(), queueTimer = 0;
const skinKey = i => `${sizes[i]}|${edit.light}|${edit.materials[head.tiles[i].mat] || ""}`;
function stopBaking() { running.forEach(r => r.abort.abort()); running.clear(); failed.clear(); $("#baking").hidden = true; }
const wantBakes = later(() => {
  if (!sizes.length || $("#editor").hidden) return;
  view.map.skins.forEach((s, i) => { if (s) s.stale = s.key !== skinKey(i); });
  running.forEach((r, i) => { if (r.key !== skinKey(i)) { r.abort.abort(); running.delete(i); } });
  view.dirty = true; pump();
}, 160);
function pump() {
  if (!sizes.length || exporting) return;
  const fresh = i => { const s = view.map.skins[i]; return s && s.key === skinKey(i); };
  const seen = view.mode === "source" ? [] : view.visible().filter(i => !isOut(i)), want = [...new Set([...selected, ...seen])];
  const todo = want.filter(i => !fresh(i) && !running.has(i) && failed.get(i) !== skinKey(i));
  while (running.size < LANES && todo.length) bakeOne(todo.shift());
  const done = want.filter(fresh).length, box = $("#baking");
  box.hidden = !running.size;
  if (running.size) { box.firstElementChild.textContent = `Baking what you see: ${done} of ${want.length}`; box.querySelector("i").style.width = `${100 * done / want.length}%`; }
}
async function bakeOne(i) {
  const key = skinKey(i), [w, h] = sizes[i], abort = new AbortController(), mine = gen, job = { key, abort }; running.set(i, job);
  const mat = edit.materials[head.tiles[i].mat];
  try {
    const r = await api(`skin?tile=${i}&w=${w}&h=${h}&light=${edit.light}${mat ? "&material=" + encodeURIComponent(mat) : ""}`, { raw: true, signal: abort.signal });
    const raw = new Uint8Array(await r.arrayBuffer()); if (mine !== gen || running.get(i) !== job) return;
    view.setSkin(i, key, new Uint8Array(unpack(raw, w * h).buffer), w, h, raw); trim();
    if (selected.size === 1 && selected.has(i)) drawPreview(view.map.skins[i]);
  } catch (e) { if (e.name !== "AbortError") failed.set(i, key); }
  finally { if (running.get(i) === job) running.delete(i); if (mine === gen) pump(); }
}
// [masked, 0, 0, 0] [palette 256 x RGB] [one palette index per pixel], exactly what goes into the model
function unpack(raw, n) {
  const pal = new Uint32Array(256), px = new Uint32Array(n);
  for (let k = 0; k < 256; k++) pal[k] = (0xff000000 | raw[4 + k * 3] | raw[5 + k * 3] << 8 | raw[6 + k * 3] << 16) >>> 0;
  if (raw[0]) pal[255] = 0;
  for (let k = 0; k < n; k++) px[k] = pal[raw[772 + k]];
  return px;
}
function trim() {
  const s = view.map.skins; let sum = 0; s.forEach(k => sum += k ? k.bytes : 0);
  if (sum < SKIN_MEMORY) return;
  for (const [k, i] of s.map((k, i) => [k, i]).filter(([k]) => k).sort((a, b) => a[0].used - b[0].used)) { if (sum < SKIN_MEMORY * .8) break; sum -= k.bytes; view.dropSkin(i); }
}

// ================================================================ panels
function setTab(name) { $$(".tabs button").forEach(b => b.setAttribute("aria-selected", b.dataset.tab === name)); for (const t of ["materials", "models", "issues"]) $("#" + t).hidden = t !== name; }
$$(".tabs button").forEach(b => b.onclick = () => setTab(b.dataset.tab));

const thumbs = new Map();
function thumb(name) {
  const img = el("img", { alt: "", loading: "lazy" });
  if (!thumbs.has(name)) thumbs.set(name, api("thumb?name=" + encodeURIComponent(name), { raw: true }).then(r => r.blob()).then(b => URL.createObjectURL(b)));
  thumbs.get(name).then(u => img.src = u, () => {}); return img;
}
const short = n => n.split("/").pop();
let hoverSet = new Set(), rowTiles = [];
const hoverable = (node, tiles) => { node.onmouseenter = () => { hoverSet = new Set(tiles); pushTiles(); }; node.onmouseleave = () => { hoverSet = new Set(); pushTiles(); }; return node; };
const pickAll = tiles => e => select(e.ctrlKey ? [...selected, ...tiles] : tiles);

function drawMaterials() {
  if (!head) return;
  // one row per material: the per-cube-map copies a compiled map carries belong together
  const rows = new Map(); head.materials.forEach((m, i) => { const k = m.title + "|" + (edit.materials[i] || ""); rows.has(k) ? rows.get(k).push(i) : rows.set(k, [i]); });
  rowTiles = [...rows.values()].map(mats => ({ i: mats[0], changed: mats.some(m => edit.materials[m]), tiles: mats.flatMap(m => matTiles[m]) })).sort((a, b) => b.tiles.length - a.tiles.length);
  $("#materials").replaceChildren(...rowTiles.map(({ i, tiles, changed }, k) => {
    const m = view.map.materials[i].info, b = el("button", { className: "item", title: m.title }, thumb(m.name),
      el("div", {}, el("strong", { textContent: short(m.title) }), el("span", { className: "dim", textContent: `${count(tiles.length, "displacement")}${changed ? ", changed" : m.base2 ? ", blend" : ""}` })),
      m.status !== "ok" ? el("span", { className: "warn", textContent: "!", title: m.note }) : null);
    b.onclick = pickAll(tiles); b.ondblclick = () => flyTo(tiles); b.dataset.row = k; return hoverable(b, tiles);
  }));
  markLists();
}
const bytesOf = tiles => tiles.reduce((b, i) => b + skinBytes(sizes[i]) + head.tiles[i].count / 3 * TRI_BYTES, MODEL_BYTES);
function drawModels() {
  $("#models").replaceChildren(...models.map((tiles, k) => {
    const s = el("span", { className: "swatch" }); s.style.background = css(hue(k));
    const b = el("button", { className: "item" }, s, el("div", {}, el("strong", { textContent: `Model ${k + 1}` }), el("span", { className: "dim", textContent: `${count(tiles.length, "skin")}, ${mb(bytesOf(tiles))}` })));
    b.onclick = pickAll(tiles); b.ondblclick = () => flyTo(tiles); b.dataset.model = k; return hoverable(b, tiles);
  }));
  if (!models.length) $("#models").replaceChildren(el("p", { className: "nothing", textContent: "Every displacement is left out, so there are no models." }));
  markLists();
}
function markLists() {
  const all = t => t.length > 0 && t.every(i => selected.has(i));
  $$("#materials .item").forEach(b => b.classList.toggle("on", all(rowTiles[b.dataset.row].tiles)));
  $$("#models .item").forEach(b => b.classList.toggle("on", all(models[b.dataset.model] || [])));
}

function drawIssues() {
  const out = [], T = head.tiles, all = T.map((_, i) => i);
  const card = (title, text, tiles, actions = [], bad = false) => {
    const show = el("button", { className: "btn small", textContent: "Show" }); show.onclick = () => { select(tiles); flyTo(tiles); };
    out.push(hoverable(el("div", { className: "issue" + (bad ? " bad" : "") }, el("strong", { textContent: title }), el("p", { textContent: text }), tiles.length ? show : null,
      ...actions.map(([label, fn]) => { const b = el("button", { className: "btn small", textContent: label }); b.onclick = fn; return b; })), tiles));
  };
  const byName = new Map();
  head.materials.forEach((m, i) => { if (m.status !== "ok" && !edit.materials[i]) { const k = m.title + m.status; byName.has(k) ? byName.get(k).push(i) : byName.set(k, [i]); } });
  for (const mats of [...byName.values()].sort((a, b) => (head.materials[b[0]].status === "missing") - (head.materials[a[0]].status === "missing"))) {
    const m = head.materials[mats[0]], tiles = mats.flatMap(i => matTiles[i]), acts = [["Change material…", () => pickMaterial(mats)]];
    if (m.status === "missing") acts.push(["Add game folder…", addFolder]);
    card(`${short(m.title)}, ${count(tiles.length, "displacement")}`, m.note, tiles, acts, m.status === "missing");
  }
  const sky = all.filter(i => T[i].sky);
  if (sky.length) {
    const out_ = sky.every(isOut);
    card(`${count(sky.length, "displacement")} in the 3D skybox`, out_ ? "GoldSrc has no 3D skybox, so they are left out." : "These are included, at their small skybox size.", sky,
      [[out_ ? "Include them" : "Leave them out", () => change(e => sky.forEach(i => tileEdit(e, i, { out: !out_ })), true)]]);
  }
  const cap = all.filter(i => !isOut(i) && capped(i));
  if (cap.length) card(`${count(cap.length, "skin")} at the ${edit.max}-pixel limit`, "These displacements are too large for the sharpness you chose, so they look softer than the rest.", cap);
  const lights = all.filter(i => T[i].styles > 1);
  if (lights.length) card(`${count(lights.length, "displacement")} with switching lights`, "Flickering or switchable lights reach these. Only the steady light is baked.", lights);
  if (head.hdrOnly) card("This map only has HDR lighting", "Its brightness was set automatically. Use the Light slider if it looks too dark or too bright.", []);
  $("#issues").replaceChildren(...out); $("#issue-count").textContent = out.length || "";
  if (!out.length) $("#issues").append(el("p", { className: "nothing", textContent: "Nothing to fix. Every material and light in this map can be baked as it is." }));
}
async function addFolder() {
  const { path } = await api("browse", { body: { folder: true } }); if (!path) return;
  const have = await api("folders"); openMap(head.path, [...have, path]);
}

function drawTotals() {
  $("#export-open").disabled = !models.length;
  const kept = head.tiles.filter((_, i) => !isOut(i)), row = (v, k, main) => el("div", { className: main ? "main" : "" }, el("dt", { textContent: k }), el("dd", { textContent: v }));
  $("#totals").replaceChildren(row(mb(total()), "in total", true), row(models.length.toLocaleString("en"), models.length === 1 ? "model" : "models"),
    row(kept.length.toLocaleString("en"), kept.length === 1 ? "skin" : "skins"), row(Math.round(kept.reduce((n, t) => n + t.count / 3, 0)).toLocaleString("en"), "triangles"));
}
const units = v => v < 10 ? v.toFixed(1) : Math.round(v);
function drawControls() {
  const t = Math.round((4 - Math.log2(edit.sharp)) / 5 * 100);
  $("#sharp").value = t; $("#sharp-out").textContent = `1 pixel per ${units(edit.sharp)} units`;
  $("#light").value = edit.light * 100; $("#light-out").textContent = `${Math.round(edit.light * 100)}%`;
  $("#per").value = edit.per; $("#per-out").textContent = edit.per; $("#reach").value = Math.log2(edit.reach); $("#reach-out").textContent = `${edit.reach.toLocaleString("en")} units`;
  $$("#cap button").forEach(b => b.setAttribute("aria-checked", +b.dataset.v === edit.max));
}
// dragging a slider is one undo step
function slider(id, apply, regroup) {
  let before = null; const n = $(id);
  n.oninput = () => { before ??= JSON.stringify(edit); apply(+n.value); refresh(regroup); };
  n.onchange = () => { if (before && before !== JSON.stringify(edit)) { undo.push(before); redo = []; } before = null; view.light = edit.light; refresh(regroup); };
}
slider("#sharp", v => edit.sharp = +(2 ** (4 - v / 20)).toFixed(3));
slider("#light", v => { edit.light = v / 100; view.light = edit.light; });
slider("#per", v => edit.per = v, true); slider("#reach", v => edit.reach = Math.round(2 ** v), true);
$$("#cap button").forEach(b => b.onclick = () => change(e => e.max = +b.dataset.v));
$("#fit").onsubmit = ev => {
  ev.preventDefault(); const goal = +$("#target").value * 1e6; let lo = -1, hi = 6;             // log2 units per pixel
  for (let k = 0; k < 24; k++) { const m = (lo + hi) / 2; total(2 ** m) > goal ? lo = m : hi = m; }
  const sharp = Math.ceil(2 ** hi * 1000) / 1000;
  if (total(sharp) > goal) return say("That size is too small", `Even the softest setting needs ${mb(total(sharp))}. Leave some displacements out, or allow more.`);
  change(e => e.sharp = clamp(sharp, .5, 64));
};

// ---------------------------------------------------------------- selection
function select(tiles) { selected = new Set(tiles); pushTiles(); drawSelection(); markLists(); pump(); }
function drawPreview({ raw, w, h }) {
  const box = $("#preview"), px = unpack(raw, w * h); if (!box) return;
  const c = el("canvas", { width: w, height: h }); c.getContext("2d").putImageData(new ImageData(new Uint8ClampedArray(px.buffer), w, h), 0, 0);
  const k = Math.min((box.clientWidth - 4) / w, 146 / h); c.style.width = `${w * k}px`; c.style.height = `${h * k}px`; box.replaceChildren(c);
}
function drawSelection() {
  const box = $("#selection"), ids = [...selected], title = el("h2", { textContent: "Selection" });
  if (!ids.length) return box.replaceChildren(title, el("p", { className: "dim", textContent: "Click a displacement to change its sharpness or material, or to leave it out." }));
  const one = ids.length === 1 ? ids[0] : null, mats = [...new Set(ids.map(i => head.tiles[i].mat))], out = [title];
  const row = (k, v) => el("div", { className: "row" }, el("span", { textContent: k }), v instanceof Node ? v : el("output", { textContent: v }));
  const button = (label, fn) => { const b = el("button", { className: "btn small", textContent: label }); b.onclick = fn; return b; };
  if (one !== null) {
    const m = view.map.materials[head.tiles[one].mat].info;
    out.push(el("div", { id: "preview", className: "sunk" }, el("span", { className: "dim", textContent: isOut(one) ? "Left out" : "Baking…" })), el("p", { className: "name", textContent: m.title }));
    if (m.note) out.push(el("p", { className: "dim", textContent: m.note }));
    out.push(row("Skin", `${sizes[one].join(" × ")} pixels`), row("Detail", `1 pixel per ${units(perPixel(one))} units`));
  } else {
    out.push(el("p", { className: "name", textContent: count(ids.length, "displacement") }), row("Size", mb(ids.reduce((b, i) => b + skinBytes(sizes[i]), 0))));
  }
  const seg = el("div", { className: "seg small", role: "radiogroup", "aria-label": "Sharpness of the selection" }), same = new Set(ids.map(boost));
  for (const [v, label] of [[.25, "¼"], [.5, "½"], [1, "1×"], [2, "2×"], [4, "4×"]]) {
    const b = el("button", { textContent: label, role: "radio", "aria-checked": same.size === 1 && same.has(v) }); b.onclick = () => change(e => ids.forEach(i => tileEdit(e, i, { x: v }))); seg.append(b);
  }
  out.push(row("Sharpness", seg));
  const gone = ids.every(isOut), links = el("div", { className: "links" }, button(gone ? "Bring back" : "Leave out", toggleOut), button("Change material…", () => pickMaterial(mats)));
  if (ids.length < mats.reduce((n, m) => n + matTiles[m].length, 0)) links.append(button("Select same material", () => select(mats.flatMap(m => matTiles[m]))));
  const g = [...new Set(ids.map(i => groups[i]).filter(k => k >= 0))];
  if (g.length === 1 && models[g[0]] && models[g[0]].length > ids.length) links.append(button("Select whole model", () => select(models[g[0]])));
  links.append(button("Go to", () => flyTo(ids))); out.push(links); box.replaceChildren(...out);
  if (one !== null) { const s = view.map.skins[one]; if (s && s.key === skinKey(one)) drawPreview(s); }
}
function toggleOut() { const ids = [...selected]; if (!ids.length) return; const gone = ids.every(isOut); change(e => ids.forEach(i => tileEdit(e, i, { out: !gone })), true); }

// ---------------------------------------------------------------- material picker
let picking = [];
function pickMaterial(mats) {
  picking = mats; $("#picker-what").textContent = `For ${count(mats.flatMap(m => matTiles[m]).length, "displacement")} that use ${mats.length === 1 ? short(head.materials[mats[0]].title) : count(mats.length, "material")}.`;
  $("#picker-reset").disabled = !mats.some(m => edit.materials[m]); $("#picker").showModal(); $("#picker-search").select(); findMaterials();
}
let searchTurn = 0;
async function findMaterials() {
  const q = $("#picker-search").value.trim(), turn = ++searchTurn, list = $("#picker-list");
  const names = q ? await api("materials?q=" + encodeURIComponent(q)) : [...new Set(head.materials.filter(m => m.status === "ok").map(m => m.name))];
  if (turn !== searchTurn) return;
  list.replaceChildren(...names.map(n => { const b = el("button", { type: "button", title: n }, thumb(n), el("span", { textContent: short(n) })); b.onclick = () => { $("#picker").close(); change(e => picking.forEach(m => e.materials[m] = n)); }; return b; }));
  if (!names.length) list.replaceChildren(el("p", { className: "nothing", textContent: "No material has that name. Try a shorter word." }));
}
$("#picker-search").oninput = later(findMaterials, 180);
$("#picker-search").onkeydown = e => { if (e.key === "Enter") e.preventDefault(); };
$("#picker-reset").onclick = () => { $("#picker").close(); change(e => picking.forEach(m => delete e.materials[m])); };

// ================================================================ export
let exporting = false, exportTo = { entity: "remec" };
const exportPage = id => { for (const p of ["export-form", "export-run", "export-done"]) $("#" + p).hidden = p !== id; };
const ENTITY_NOTE = {
  remec: "For ports that run remec before CSG. Each model also gets a light probe, textured lprobe_HIDDEN from the exported lprobe.wad.",
  sprite: "Works with any compiler. No light probe: the skins hold the light already and are marked fullbright.",
};
function setEntity(v) { exportTo.entity = v; $$("#ex-entity button").forEach(b => b.setAttribute("aria-checked", b.dataset.v === v)); $("#ex-note").textContent = ENTITY_NOTE[v]; freeAgain(); }
function freeAgain() { $("#ex-taken").hidden = true; $("#ex-go").textContent = "Export"; exportTo.replace = false; }
async function openExport() {
  if (!models.length || $("dialog[open]")) return;
  try { exportTo = await api("export/options"); } catch (e) { return say("Could not start the export", e.message); }
  const kept = head.tiles.filter((_, i) => !isOut(i)).length;
  $("#export-what").textContent = `${count(models.length, "model")} with ${count(kept, "skin")}, about ${mb(total())}.`;
  $("#ex-folder").value = exportTo.folder; $("#ex-name").value = exportTo.name;
  $("#ex-game").replaceChildren(el("option", { value: "", textContent: "Nowhere else" }), ...exportTo.games.map(g => el("option", { value: g.path, textContent: `${g.title} (${g.path.split(/[\\/]/).pop()})`, title: g.path })));
  $("#ex-game").value = exportTo.game || ""; $("#ex-game").disabled = !exportTo.games.length;
  setEntity(exportTo.entity); exportPage("export-form"); $("#export").showModal(); $("#ex-go").focus();
}
$("#export-open").onclick = openExport; $("#ex-cancel").onclick = $("#ex-close").onclick = () => $("#export").close();
$$("#ex-entity button").forEach(b => b.onclick = () => setEntity(b.dataset.v));
for (const id of ["#ex-folder", "#ex-name", "#ex-game"]) $(id).addEventListener("input", freeAgain);
$("#ex-browse").onclick = async () => { const { path } = await api("browse", { body: { folder: true, title: "Choose the export folder" } }); if (path) { $("#ex-folder").value = path; freeAgain(); } };
$("#ex-show").onclick = () => api("export/show", { body: {} }).catch(e => say("Could not open the folder", e.message));
$("#ex-stop").onclick = () => { $("#ex-stop").disabled = true; $("#ex-stop").textContent = "Cancelling…"; api("export/cancel", { body: {} }); };
$("#export").addEventListener("cancel", e => { if (exporting) e.preventDefault(); });
$("#export-form").onsubmit = async ev => {
  ev.preventDefault(); if (exporting) return; exporting = true; $("#ex-go").disabled = true;
  try {
    const r = await api("export", { body: { folder: $("#ex-folder").value, name: $("#ex-name").value, entity: exportTo.entity, game: $("#ex-game").value, replace: exportTo.replace,
      sizes, leftOut: head.tiles.flatMap((_, i) => isOut(i) ? [i] : []), maxTiles: edit.per, maxExtent: edit.reach, light: edit.light, materials: head.materials.map((_, i) => edit.materials[i] || null) } });
    if (r.taken) {
      $("#ex-taken").replaceChildren(...r.taken.map(t => el("p", { textContent: `${t.folder} already has ${count(t.files, "file")} with the same ${t.files === 1 ? "name" : "names"} that didn't come from this app.` })),
        el("p", { textContent: "Change the model folder to keep both. If you replace them, the old files move to a “replaced” folder inside the export folder." }));
      $("#ex-taken").hidden = false; $("#ex-go").textContent = "Replace and export"; exportTo.replace = true; return;
    }
    await followExport();
  } catch (e) { $("#export").close(); say("The export didn't finish", e.message); }
  finally { exporting = false; $("#ex-go").disabled = false; wantBakes(); }
};
async function followExport() {
  stopBaking(); exportPage("export-run"); $("#ex-stop").disabled = false; $("#ex-stop").textContent = "Cancel"; $("#ex-stop").focus();
  for (;;) {
    const s = await api("export"), part = s.total ? s.done / s.total : 0;
    $("#ex-stage").textContent = s.total && s.stage !== "Saving the files" ? `${s.stage}: ${s.done.toLocaleString("en")} of ${s.total.toLocaleString("en")}` : s.stage; $("#export-run i").style.width = `${100 * part}%`;
    if (s.error) throw new Error(s.error);
    if (s.cancelled) return exportPage("export-form");
    if (!s.busy) return showExported(s.result);
    await new Promise(r => setTimeout(r, 150));
  }
}
function showExported(r) {
  const line = (title, text, warn) => el("li", { className: warn ? "warn" : "" }, el("strong", { textContent: title }), el("span", { textContent: text }));
  $("#ex-summary").textContent = `${count(r.models, "model")}, ${count(r.skins, "skin")}, ${mb(r.bytes)}, in ${r.seconds < 90 ? count(Math.round(r.seconds), "second") : count(Math.round(r.seconds / 60), "minute")}.`;
  $("#ex-files").replaceChildren(...[line(r.folder, `The models, and ${r.map} with one entity per model. Copy those entities into your map; they are already in the right place.`),
    r.wad && line(r.wad, "Add it to your map's texture WADs. It holds the light probe texture."),
    r.game && line(r.game, "The models were copied here too."),
    r.replaced && line("Older files were moved", r.replaced),
    r.unsafe.length && line(`Check the position of ${r.unsafe.join(", ")}`, "No open spot was found near this terrain. Move the entity inside the map if the compiler reports a leak.", true),
    line("No collision yet", "Players fall through these models unless your map has clip brushes under them.")].filter(Boolean));
  exportPage("export-done"); $("#ex-close").focus();
}

// ================================================================ the 3D view
const calm = matchMedia("(prefers-reduced-motion: reduce)");
let flight = null;
function go(eye, yaw, pitch, animate = true) {
  if (!animate || calm.matches) { Object.assign(view, { eye, yaw, pitch }); flight = null; view.dirty = true; return wantBakes(); }
  const turn = ((yaw - view.yaw) % 360 + 540) % 360 - 180; flight = { t0: performance.now(), a: [view.eye, view.yaw, view.pitch], b: [eye, view.yaw + turn, pitch] };
}
const aim = (from, to) => { const d = norm(sub(to, from)); return [Math.atan2(d[1], d[0]) * 180 / Math.PI, -Math.asin(clamp(d[2], -1, 1)) * 180 / Math.PI]; };
function bounds(tiles) {
  const lo = [1e9, 1e9, 1e9], hi = [-1e9, -1e9, -1e9]; let n = [0, 0, 0];
  for (const i of tiles) { const t = head.tiles[i]; t.lo.forEach((v, k) => lo[k] = Math.min(lo[k], v)); t.hi.forEach((v, k) => hi[k] = Math.max(hi[k], v)); n = add(n, t.normal); }
  return { c: lo.map((v, k) => (v + hi[k]) / 2), r: len(sub(hi, lo)) / 2, n: norm(n) };
}
function flyTo(tiles, animate = true) { if (!tiles.length) return; const b = bounds(tiles), n = norm(add(b.n, [0, 0, .35])); go(...bestView(b, tiles, [Math.atan2(n[1], n[0]), Math.asin(n[2])], [1.35, .8]), animate); }
// Try a ring of cameras and keep the one that really sees the most of these displacements.
function bestView({ c, r }, tiles, [yaw, up], far) {
  const want = new Set(tiles), full = .5 / Math.sqrt(tiles.length); let best = null, most = -1;
  for (const k of far) for (const [y, u] of [[0, up], ...[0, 1, 2, 3, 4, 5, 6, 7].flatMap(q => [[q * .785, .45], [q * .785, .95]]), [0, -.4], [3.14, -.4]]) {
    const a = yaw + y, d = [Math.cos(a) * Math.cos(u), Math.sin(a) * Math.cos(u), Math.sin(u)], eye = add(c, d, Math.max(r * k, 96)), look = aim(eye, c); let s = 0;
    for (const [i, share] of view.survey(eye, ...look)) if (want.has(i)) s += Math.min(share, full);
    if (y === 0 && u === up) s *= 1.15;
    if (s > most) { most = s; best = [eye, ...look]; }
  }
  return best;
}
function overview(animate = true) {
  // the densest part of the terrain, not the whole (often mostly empty) map
  const keep = head.tiles.map((_, i) => i).filter(i => !head.tiles[i].sky), ids = keep.length ? keep : head.tiles.map((_, i) => i);
  const mid = i => head.tiles[i].lo.map((v, k) => (v + head.tiles[i].hi[k]) / 2), pts = ids.map(mid), all = bounds(ids), reach = Math.max(all.r * .35, 1200);
  let best = pts[0], most = -1;
  for (const p of pts.filter((_, k) => k % Math.ceil(pts.length / 200) === 0)) { let s = 0; for (const q of pts) if (len(sub(p, q)) < reach) s++; if (s > most) { most = s; best = p; } }
  const near = ids.filter((_, k) => len(sub(pts[k], best)) < reach), b = bounds(near); go(...bestView(b, near, [-2.4, .6], [.75, 1.1]), animate);
}

function startView() {
  const canvas = $("#gl"), v = new View(canvas), keys = new Set(); let speed = 900, drag = null, last = performance.now(), hoverAt = null, moved = 0;
  view = v;
  const place = () => { const s = $("#split"); s.hidden = v.mode !== "compare"; s.style.left = `${v.split * 100}%`; s.setAttribute("aria-valuenow", Math.round(v.split * 100)); };
  const setMode = m => { v.mode = m; $$("#mode button").forEach(b => b.setAttribute("aria-checked", b.dataset.v === m)); place(); v.dirty = true; wantBakes(); };
  const setPaint = p => { v.paint = p; $$("#paint button").forEach(b => b.setAttribute("aria-checked", b.dataset.v === p)); $("#legend").hidden = p !== "sharpness"; if (p !== "textures" && v.mode === "source") setMode("goldsrc"); v.dirty = true; };
  const flip = (id, key) => { v[key] = !v[key]; $(id).setAttribute("aria-pressed", v[key]); v.dirty = true; };
  $$("#mode button").forEach(b => b.onclick = () => setMode(b.dataset.v)); $$("#paint button").forEach(b => b.onclick = () => setPaint(b.dataset.v));
  $("#wire").onclick = () => flip("#wire", "wire"); $("#world").onclick = () => flip("#world", "showWorld"); setMode("compare"); setPaint("textures");

  const split = $("#split"), setSplit = x => { v.split = clamp(x, .02, .98); place(); v.dirty = true; };
  split.onpointerdown = e => { split.setPointerCapture(e.pointerId); split.onpointermove = m => { const r = canvas.getBoundingClientRect(); setSplit((m.clientX - r.left) / r.width); }; };
  split.onpointerup = split.onpointercancel = () => split.onpointermove = null; split.ondblclick = () => setSplit(.5);
  split.onkeydown = e => { const d = { ArrowLeft: -.02, ArrowRight: .02 }[e.key]; if (d) { setSplit(v.split + d); e.preventDefault(); } };

  canvas.onpointerdown = e => { canvas.focus({ preventScroll: true }); canvas.setPointerCapture(e.pointerId); drag = { x: e.clientX, y: e.clientY, button: e.button }; moved = 0; flight = null; };
  canvas.onpointermove = e => {
    const r = canvas.getBoundingClientRect(); hoverAt = [e.clientX - r.left, e.clientY - r.top]; if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y; moved += Math.abs(dx) + Math.abs(dy); if (moved < 4) return;
    canvas.classList.add("looking"); gone(); drag.x = e.clientX; drag.y = e.clientY; v.yaw -= dx * .16; v.pitch = clamp(v.pitch + dy * .16, -89, 89); v.dirty = true;
  };
  canvas.onpointerup = e => {
    const click = drag && moved < 4 && drag.button === 0, r = canvas.getBoundingClientRect(); drag = null; canvas.classList.remove("looking");
    if (!click) return wantBakes();
    const i = v.pick(e.clientX - r.left, e.clientY - r.top);
    if (e.ctrlKey && i >= 0) { const s = new Set(selected); s.has(i) ? s.delete(i) : s.add(i); select(s); } else select(i >= 0 ? [i] : []);
  };
  canvas.onpointercancel = () => { drag = null; canvas.classList.remove("looking"); };
  canvas.onpointerleave = () => { hoverAt = null; hover(-1); };
  canvas.ondblclick = () => flyTo([...selected]); canvas.oncontextmenu = e => e.preventDefault();
  canvas.onwheel = e => { e.preventDefault(); flight = null; if (drag) { speed = clamp(speed * (e.deltaY < 0 ? 1.25 : .8), 60, 12000); return; } v.eye = add(v.eye, v.basis().f, -Math.sign(e.deltaY) * speed * .22); v.dirty = true; gone(); wantBakes(); };
  const gone = () => $("#hint").classList.add("gone");
  const hover = i => {
    const tip = $("#tip"); if (i !== hovered) { hovered = i; pushTiles(); }
    tip.hidden = i < 0; if (i < 0) return;
    const t = head.tiles[i]; tip.replaceChildren(short(v.map.materials[t.mat].info.title), el("span", { textContent: isOut(i) ? "Left out" : `${sizes[i].join(" × ")}${groups[i] >= 0 ? `, model ${groups[i] + 1}` : ""}` }));
    tip.style.left = `${Math.min(hoverAt[0] + 16, canvas.clientWidth - tip.offsetWidth - 8)}px`; tip.style.top = `${Math.min(hoverAt[1] + 18, canvas.clientHeight - tip.offsetHeight - 8)}px`;
  };

  const editing = e => /^(INPUT|TEXTAREA)$/.test(e.target.tagName) && e.target.type !== "range" || $("dialog[open]");
  addEventListener("keydown", e => {
    if ($("#editor").hidden || !head || editing(e)) return;
    const k = e.key.toLowerCase();
    if (e.ctrlKey) { if (k === "e") { openExport(); e.preventDefault(); } else if (k === "z") { e.shiftKey ? step(redo, undo) : step(undo, redo); e.preventDefault(); } else if (k === "y") { step(redo, undo); e.preventDefault(); } return; }
    if ("wasdqe".includes(k) && k.length === 1) { keys.add(k); flight = null; gone(); }
    else if (k === "f") flyTo(selected.size ? [...selected] : hovered >= 0 ? [hovered] : []); else if (k === "h") overview();
    else if (k === "delete" || k === "backspace") toggleOut(); else if (k === "escape") select([]);
    else if (k === "1") setMode("compare"); else if (k === "2") setMode("source"); else if (k === "3") setMode("goldsrc");
    else if (k === "t") flip("#wire", "wire"); else if (k === "b") flip("#world", "showWorld"); else if (k === "?") $("#shortcuts").showModal();
    fast = e.shiftKey;
  });
  let fast = false;
  addEventListener("keyup", e => { keys.delete(e.key.toLowerCase()); fast = e.shiftKey; if (!keys.size) wantBakes(); });
  addEventListener("blur", () => keys.clear());
  $("#keys").onclick = () => $("#shortcuts").showModal();

  let pickedFor = "";
  const frame = now => {
    requestAnimationFrame(frame); const dt = Math.min(.05, (now - last) / 1000); last = now;
    if ($("#editor").hidden || !v.map) return;
    if (keys.size) {
      const { f, r } = v.basis(), s = speed * dt * (fast ? 3.5 : 1), on = k => keys.has(k) ? 1 : 0;
      v.eye = add(add(add(v.eye, f, (on("w") - on("s")) * s), r, (on("d") - on("a")) * s), [0, 0, 1], (on("e") - on("q")) * s); v.dirty = true;
    }
    if (flight) {
      const t = clamp((now - flight.t0) / 480, 0, 1), k = 1 - (1 - t) ** 3, mix = (a, b) => a + (b - a) * k;
      v.eye = flight.a[0].map((q, i) => mix(q, flight.b[0][i])); v.yaw = mix(flight.a[1], flight.b[1]); v.pitch = mix(flight.a[2], flight.b[2]); v.dirty = true;
      if (t === 1) { flight = null; wantBakes(); }
    }
    if (hoverAt && !drag && !flight) { const at = `${hoverAt}|${v.eye}|${v.yaw}|${v.pitch}|${v.showWorld}`; if (at !== pickedFor) { pickedFor = at; hover(v.pick(...hoverAt)); } }
    v.draw();
  };
  requestAnimationFrame(frame); return v;
}

window.disp2mdl = { get view() { return view; }, get head() { return head; }, get edit() { return edit; }, get running() { return running.size; }, get models() { return models; }, get exporting() { return exporting; }, openExport, openMap, select, flyTo, overview, total };
loadMaps();
try { startView(); } catch (e) { say("The 3D view could not start", e.message); }
const start = decodeURIComponent((location.hash.match(/open=([^&]+)/) || [])[1] || ""); if (start) openMap(start);
