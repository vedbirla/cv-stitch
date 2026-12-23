// rdb ui - plain JavaScript, no build step. Talks to the local server's /api/*.
"use strict";

// ------------------------------------------------------------------ helpers
const $ = (s) => document.querySelector(s);
function el(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "checked" || k === "selected" || k === "disabled") e[k] = !!v;
    else if (k === "value") e.value = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat()) if (c !== null && c !== undefined && c !== false) e.append(c.nodeType ? c : String(c));
  return e;
}
async function api(path, body) {
  const opt = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const r = await fetch(path, opt);
  const j = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}
function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }
const short = (s, n = 110) => (s && s.length > n ? s.slice(0, n - 1) + "…" : s || "");
function status(msg) { $("#status").textContent = msg; }
function msgBox(kind, text) { return el("div", { class: `msg ${kind}` }, text); }
function checkBox(res) {
  const box = el("div");
  if (!res) return box;
  if (res.errors && res.errors.length) box.append(msgBox("err", `check: ${res.errors.length} error(s)`), el("pre", {}, res.errors.join("\n")));
  else box.append(msgBox("ok", "check: no errors"));
  if (res.warnings && res.warnings.length) box.append(msgBox("warn", `${res.warnings.length} warning(s)`), el("pre", {}, res.warnings.join("\n")));
  return box;
}

// ------------------------------------------------------------------ state
const S = {
  tree: null, sections: {}, entries: {}, bullets: {},
  sel: { name: "", contact: { phone: true }, sections: {} },
  tagsOn: new Set(), search: "",
};

async function loadTree() {
  S.tree = await api("/api/tree");
  S.sections = {}; S.entries = {}; S.bullets = {};
  for (const sec of S.tree.sections) {
    S.sections[sec.name] = sec;
    for (const e of sec.entries) {
      e.section = sec.name; S.entries[e.id] = e;
      for (const b of e.bullets) { b.entry = e.id; S.bullets[b.id] = b; }
    }
  }
  const n = S.tree.sections.reduce((a, s) => a + s.entries.reduce((x, e) => x + e.conflicts.length, 0), 0);
  $("#conflict-count").textContent = n || "";
  status(`${S.tree.root} · TeX: ${S.tree.engine || "none found"}${S.tree.pdftoppm ? "" : " · no pdftoppm (PDF shown embedded)"}`);
}

// ------------------------------------------------------------------ tabs
document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
function showTab(name) {
  if (location.hash !== `#${name}`) history.replaceState(null, "", `#${name}`);
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll("main > .tab").forEach((t) => t.classList.toggle("hidden", t.id !== `tab-${name}`));
  if (name === "conflicts") renderConflicts();
  if (name === "template") loadTemplate();
  if (name === "letters") initLetters();
  if (name === "edit") initEdit();
}

// ------------------------------------------------------------------ left: tree
function matches(e) {
  const q = S.search.trim().toLowerCase();
  const tags = new Set([...e.tags, ...e.bullets.flatMap((b) => b.tags)]);
  if (S.tagsOn.size && ![...S.tagsOn].some((t) => tags.has(t))) return false;
  if (!q) return true;
  const hay = [e.id, e.title, e.role, ...e.bullets.flatMap((b) => [b.id, b.label, b.text, ...b.variants.map((v) => v.text)])]
    .join(" ").toLowerCase();
  return hay.includes(q);
}
function renderTagFilter() {
  const box = $("#tagfilter"); box.innerHTML = "";
  for (const t of S.tree.filter_tags) {
    box.append(el("span", { class: "chip" + (S.tagsOn.has(t) ? " on" : ""), onclick: () => {
      S.tagsOn.has(t) ? S.tagsOn.delete(t) : S.tagsOn.add(t); renderTagFilter(); renderTree(); } }, t));
  }
}
function renderTree() {
  const box = $("#tree"); box.innerHTML = "";
  const q = S.search.trim();
  for (const sec of S.tree.sections) {
    const ents = sec.entries.filter(matches);
    if (!ents.length) continue;
    const d = el("details", { class: "t-sec", open: !!(q || S.tagsOn.size) || null },
      el("summary", {}, `${sec.title} `, el("span", { class: "muted" }, `(${ents.length})`)));
    for (const e of ents) {
      const ed = el("details", { class: "t-ent", open: !!q || null },
        el("summary", {}, e.title, " ",
          e.conflicts.length ? el("span", { class: "warn", title: e.conflicts.map((c) => c.id).join(", ") }, `⚠${e.conflicts.length}`) : null,
          el("a", { onclick: (ev) => { ev.preventDefault(); openEdit(e.id); } }, "edit"),
          sec.style !== "letter" ? el("a", { onclick: (ev) => { ev.preventDefault(); scrollToEntry(e.id); } }, "show") : null));
      for (const b of e.bullets) {
        ed.append(el("div", { class: "t-bul", title: b.id }, b.label ? el("b", {}, b.label + ": ") : null, short(b.text, 140),
          b.conflict ? el("span", { class: "warn" }, " ⚠") : null));
      }
      d.append(ed);
    }
    box.append(d);
  }
}
$("#search").addEventListener("input", debounce((ev) => { S.search = ev.target.value; renderTree(); }, 150));

// ------------------------------------------------------------------ middle: selection
function selItems(sec) { return (S.sel.sections[sec] = S.sel.sections[sec] || []); }
function selItem(eid) {
  const e = S.entries[eid]; return selItems(e.section).find((it) => it.id === eid);
}
function defaultBullets(e) {
  return e.bullets.filter((b) => !b.tags.includes("hidden") && !(S.sections[e.section].style !== "lines" && b.tags.includes("bio")))
    .map((b) => ({ id: b.id, inline: false }));
}
function bulletOf(id) { // bullet id or variant id -> base bullet
  return S.bullets[id.split("~")[0]] || null;
}
function changed() { renderSelection(); schedulePreview(); }

function renderSelection() {
  const box = $("#selection"); box.innerHTML = "";
  for (const sec of S.tree.sections) {
    if (sec.style === "letter" || sec.name === "contact") continue;
    const items = selItems(sec.name);
    const chosen = items.map((it) => it.id).filter((id) => S.entries[id]);
    const others = sec.entries.map((e) => e.id).filter((id) => !chosen.includes(id));
    const sb = el("div", { class: "s-sec" }, el("h3", {}, sec.title, " ", el("span", { class: "muted" }, `${chosen.length}/${sec.entries.length}`)));
    for (const eid of [...chosen, ...others]) sb.append(entryRow(sec, S.entries[eid], items));
    box.append(sb);
  }
}
function entryRow(sec, e, items) {
  const it = items.find((x) => x.id === e.id);
  const on = !!it;
  const row = el("div", { class: "s-ent" + (on ? " on" : ""), id: `sel-${e.id}`, draggable: on ? "true" : null });
  const toggle = el("input", { type: "checkbox", checked: on, onchange: () => {
    if (toggle.checked) items.push({ id: e.id, bullets: null }); else items.splice(items.indexOf(it), 1);
    changed(); } });
  const move = (d) => { const i = items.indexOf(it), j = i + d; if (j < 0 || j >= items.length) return;
    [items[i], items[j]] = [items[j], items[i]]; changed(); };
  row.append(el("div", { class: "head" },
    on ? el("span", { class: "grip", title: "drag to reorder" }, "⋮⋮") : null, toggle,
    el("span", { class: "title" }, e.title, e.conflicts.length ? el("span", { class: "warn" }, ` ⚠${e.conflicts.length}`) : null,
      " ", el("span", { class: "tag" }, e.dates || "")),
    on ? el("button", { title: "move up", onclick: () => move(-1) }, "↑") : null,
    on ? el("button", { title: "move down", onclick: () => move(1) }, "↓") : null));
  if (on) {
    row.addEventListener("dragstart", (ev) => { ev.dataTransfer.setData("text/plain", JSON.stringify({ sec: sec.name, id: e.id })); });
    row.addEventListener("dragover", (ev) => { ev.preventDefault(); row.classList.add("dragover"); });
    row.addEventListener("dragleave", () => row.classList.remove("dragover"));
    row.addEventListener("drop", (ev) => {
      ev.preventDefault(); row.classList.remove("dragover");
      let d; try { d = JSON.parse(ev.dataTransfer.getData("text/plain")); } catch { return; }
      if (d.sec !== sec.name || d.id === e.id) return;
      const from = items.findIndex((x) => x.id === d.id); if (from < 0) return;
      const [moved] = items.splice(from, 1);
      items.splice(items.findIndex((x) => x.id === e.id), 0, moved); changed();
    });
    // bullets: chosen ones in selection order, then the rest
    const list = it.bullets === null ? defaultBullets(e) : it.bullets;
    const chosenBase = list.map((x) => (bulletOf(x.id) || {}).id);
    const ordered = [...list.map((x) => ({ sel: x, b: bulletOf(x.id) })).filter((x) => x.b),
      ...e.bullets.filter((b) => !chosenBase.includes(b.id)).map((b) => ({ sel: null, b }))];
    for (const { sel, b } of ordered) {
      const cb = el("input", { type: "checkbox", checked: !!sel, onchange: () => {
        const cur = it.bullets === null ? defaultBullets(e) : it.bullets.slice();
        if (cb.checked) cur.push({ id: b.id, inline: false });
        else cur.splice(cur.findIndex((x) => x.id === sel.id), 1);
        it.bullets = cur; changed(); } });
      const opts = [el("option", { value: b.id, selected: sel && sel.id === b.id }, "primary" + (b.conflict ? " (conflict default)" : ""))];
      for (const v of b.variants) opts.push(el("option", { value: v.id, selected: sel && sel.id === v.id },
        `${v.id.split("~")[1]}${v.used_in.length ? " [" + v.used_in.join(",") + "]" : ""}${v.verbatim ? "" : " (not verbatim)"}`));
      const shown = sel && sel.id.includes("~") ? (b.variants.find((v) => v.id === sel.id) || b) : b;
      const dd = b.variants.length ? el("select", { disabled: !sel, onchange: (ev) => {
        const cur = it.bullets === null ? defaultBullets(e) : it.bullets.slice();
        const k = cur.findIndex((x) => x.id === sel.id); cur[k] = { id: ev.target.value, inline: sel.inline };
        it.bullets = cur; changed(); } }, opts) : null;
      row.append(el("div", { class: "s-bul" + (sel ? "" : " off") }, cb,
        el("span", { class: "txt", title: b.id }, (shown.label || b.label) ? el("b", {}, (shown.label || b.label) + ": ") : null,
          short(shown.text, 220), b.conflict ? el("span", { class: "warn", title: "open conflict: the default candidate is used" }, " ⚠") : null,
          sel && sel.inline ? el("span", { class: "tag" }, " (same line)") : null),
        dd));
    }
  }
  return row;
}
function scrollToEntry(id) { showTab("resume"); const n = document.getElementById(`sel-${id}`); if (n) n.scrollIntoView({ behavior: "smooth", block: "center" }); }

async function loadPresets(select) {
  const ps = await api("/api/presets");
  const dd = $("#preset"); dd.innerHTML = "";
  dd.append(el("option", { value: "" }, "(empty)"));
  for (const p of ps) dd.append(el("option", { value: p.name, title: p.description, selected: p.name === select }, p.name));
  return ps;
}
$("#preset").addEventListener("change", async (ev) => { await loadPreset(ev.target.value); });
async function loadPreset(name) {
  if (!name) { S.sel = { name: "", contact: { phone: true }, sections: {} }; }
  else S.sel = await api(`/api/select?preset=${encodeURIComponent(name)}`);
  S.sel.contact = S.sel.contact || { phone: true };
  $("#phone").checked = S.sel.contact.phone !== false;
  changed();
}
$("#phone").addEventListener("change", (ev) => { S.sel.contact = { phone: ev.target.checked }; schedulePreview(); });
$("#save-sel").addEventListener("click", async () => {
  const name = prompt("Save selection as (selections/<name>.yaml). Lowercase letters, digits and '-':", S.sel.name ? S.sel.name + "-copy" : "my-job");
  if (!name) return;
  const body = { name, selection: S.sel, overwrite: false };
  try { await api("/api/selection/save", body); }
  catch (err) {
    if (!/exists/.test(err.message) || !confirm(`${err.message}\nOverwrite?`)) { alert(err.message); return; }
    body.overwrite = true; await api("/api/selection/save", body);
  }
  S.sel.name = name; await loadPresets(name); status(`saved selections/${name}.yaml`);
});

// ------------------------------------------------------------------ right: preview
let previewSeq = 0;
const schedulePreview = debounce(runPreview, 700);
async function runPreview() {
  const seq = ++previewSeq, box = $("#resume-preview");
  box.classList.add("busy");
  try {
    const r = await api("/api/preview", { selection: S.sel, name: S.sel.name || "resume" });
    if (seq === previewSeq) showPreview(box, r);
  } catch (err) { if (seq === previewSeq) { box.innerHTML = ""; box.append(msgBox("err", err.message)); } }
  finally { if (seq === previewSeq) box.classList.remove("busy"); }
}
function showPreview(box, r, extra) {
  box.innerHTML = "";
  const fname = r.filename || "resume";
  const pages = r.pages ? `${r.pages} page${r.pages === 1 ? "" : "s"}` : "no PDF";
  const fill = r.fill !== null && r.fill !== undefined ? Math.round(r.fill * 100) : null;
  box.append(el("div", { class: "stats" },
    el("b", { class: r.pages > 1 ? "warn" : "" }, pages),
    fill !== null ? el("span", { title: "how full the last page is" }, "last page ", el("span", { class: "fill" }, el("span", { style: `width:${fill}%` })), ` ${fill}%`) : null,
    r.overfull ? el("span", { class: "warn" }, `${r.overfull} overfull line(s)`) : null,
    el("span", { class: "muted" }, r.engine || "no TeX engine"),
    el("a", { href: `${r.tex_url}?download=${encodeURIComponent(fname)}` }, el("button", {}, "Download .tex")),
    r.pdf_url ? el("a", { href: `${r.pdf_url}?download=${encodeURIComponent(fname)}` }, el("button", {}, "Download .pdf")) : null,
    r.pdf_url ? el("a", { href: r.pdf_url, target: "_blank" }, "open PDF") : null));
  for (const w of (extra || [])) box.append(msgBox("warn", w));
  if (r.message) box.append(msgBox(r.engine ? "err" : "warn", r.message));
  if (r.error) box.append(el("pre", {}, r.error));
  if (r.pngs && r.pngs.length) for (const p of r.pngs) box.append(el("img", { src: p, alt: "page preview" }));
  else if (r.pdf_url) box.append(el("object", { data: r.pdf_url, type: "application/pdf" }, el("a", { href: r.pdf_url }, "PDF")));
  if (!r.pdf_url) box.append(el("pre", {}, r.tex || ""));
}

// ------------------------------------------------------------------ edit
let editLoaded = false;
async function initEdit() {
  const dd = $("#edit-entry");
  const cur = dd.value;
  dd.innerHTML = "";
  for (const sec of S.tree.sections) {
    const g = el("optgroup", { label: sec.title });
    for (const e of sec.entries) g.append(el("option", { value: e.id, selected: e.id === cur }, `${e.title}  (${e.id})`));
    dd.append(g);
  }
  const ns = $("#new-entry select[name=section]"); ns.innerHTML = "";
  for (const sec of S.tree.sections) ns.append(el("option", { value: sec.name }, sec.name));
  if (!editLoaded || cur !== dd.value) { editLoaded = true; await loadEntry(dd.value); }
}
function openEdit(id) { showTab("edit"); $("#edit-entry").value = id; loadEntry(id); }
$("#edit-entry").addEventListener("change", (ev) => loadEntry(ev.target.value));
$("#edit-reload").addEventListener("click", () => loadEntry($("#edit-entry").value));
$("#show-new-entry").addEventListener("click", () => $("#new-entry").classList.toggle("hidden"));
$("#show-new-section").addEventListener("click", () => $("#new-section").classList.toggle("hidden"));

const FIELDS = ["title", "org", "role", "location", "start", "end", "dates_display", "as_of", "source"];
let editState = null;
async function loadEntry(id) {
  if (!id) return;
  const r = await api(`/api/entry?id=${encodeURIComponent(id)}`);
  editState = r;
  $("#edit-yaml").textContent = r.yaml;
  $("#edit-result").innerHTML = "";
  const f = $("#edit-form"); f.innerHTML = "";
  const d = r.data;
  const grid = el("div", { class: "grid" });
  grid.append(el("label", {}, "id"), el("code", {}, `${d.id}   (${r.file})`));
  for (const k of FIELDS) {
    const conflict = r.conflict_fields.includes(k);
    let val = d[k];
    if (Array.isArray(val)) val = val.join("\n");
    const input = k === "source" ? el("textarea", { name: k, rows: 2, title: "one source per line" }, val || "")
      : el("input", { name: k, value: conflict ? "(conflict: resolve it in the Conflicts tab)" : (val ?? ""), disabled: conflict });
    grid.append(el("label", {}, k), input);
  }
  grid.append(el("label", {}, "tags"), el("input", { name: "tags", value: (d.tags || []).join(", ") }));
  f.append(grid, el("h3", {}, "Bullets"));
  const bl = el("div", { id: "edit-bullets" });
  for (const b of d.bullets || []) bl.append(bulletForm(b, r.letter, false));
  f.append(bl,
    el("button", { type: "button", onclick: () => bl.append(bulletForm({ id: `${d.id}.`, text: "", source: "" }, r.letter, true)) }, "+ Add bullet"),
    " ", el("button", { type: "submit", class: "primary" }, "Save"));
  if (d.facts && d.facts.length) {
    f.append(el("h3", {}, "Facts (read-only here)"),
      el("ul", {}, d.facts.map((x) => el("li", {}, el("b", {}, x.key + ": "), typeof x.value === "object" ? JSON.stringify(x.value) : String(x.value), el("span", { class: "tag" }, `  (${x.source})`)))));
  }
}
function bulletForm(b, isLetter, isNew) {
  const conflict = b.text && typeof b.text === "object";
  const box = el("div", { class: "bul", "data-id": b.id, "data-new": isNew ? "1" : null });
  box.append(el("label", {}, "id"), isNew ? el("input", { name: "id", value: b.id }) : el("code", {}, b.id));
  box.append(el("label", {}, "label"), el("input", { name: "label", value: b.label || "" }));
  box.append(el("label", {}, "text"), conflict ? el("div", { class: "warn" }, "text is a conflict: resolve it in the Conflicts tab")
    : el("textarea", { name: "text", rows: 3 }, b.text || ""));
  box.append(el("label", {}, "source"), el("textarea", { name: "source", rows: 1 }, Array.isArray(b.source) ? b.source.join("\n") : (b.source || "")));
  if (!isLetter) {
    const fmts = (S.tree.formats || []).slice();
    if (b.format && !fmts.includes(b.format)) fmts.push(b.format);
    box.append(el("label", {}, "Format"), el("select", { name: "format", title: "LaTeX command from templates/resume-base.tex that prints this bullet (takes the text only; not with a label)" },
      el("option", { value: "default", selected: !b.format }, "default"),
      fmts.map((f) => el("option", { value: f, selected: b.format === f }, S.tree.formats.includes(f) ? f : `${f} (not defined in the template)`))));
  }
  if (isLetter) box.append(el("label", {}, "block"), el("select", { name: "block" },
    ["opening", "why-company", "experience", "closing"].map((t) => el("option", { selected: b.block === t }, t))));
  if (b.variants && b.variants.length) box.append(el("span"), el("div", { class: "variants" },
    `variants (edit in the file): ${b.variants.map((v) => v.id).join(", ")}`));
  if (!isNew) {
    const del = el("input", { type: "checkbox", name: "delete", onchange: () => box.classList.toggle("deleted", del.checked) });
    box.append(el("span"), el("label", {}, del, " delete this bullet (presets that use it will fail check)"));
  }
  return box;
}
const val = (root, name) => { const n = root.querySelector(`[name=${name}]`); return n ? n.value : undefined; };
$("#edit-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const d = editState.data, f = ev.target, changes = { fields: {}, bullets: [], deleted: [] };
  for (const k of FIELDS) {
    if (editState.conflict_fields.includes(k)) continue;
    const old = Array.isArray(d[k]) ? d[k].join("\n") : (d[k] ?? "");
    const nv = val(f, k);
    if (String(old) !== nv) changes.fields[k] = nv;
  }
  const tags = val(f, "tags").split(",").map((t) => t.trim()).filter(Boolean);
  if (tags.join(",") !== (d.tags || []).join(",")) changes.tags = tags;
  for (const box of f.querySelectorAll(".bul")) {
    if (box.dataset.new) {
      const nb = { new: true, id: val(box, "id").trim(), label: val(box, "label"), text: val(box, "text"), source: val(box, "source") };
      if (editState.letter) nb.block = val(box, "block");
      const nf = val(box, "format"); if (nf && nf !== "default") nb.format = nf;
      if (nb.text.trim()) changes.bullets.push(nb);
      continue;
    }
    const b = (d.bullets || []).find((x) => x.id === box.dataset.id);
    if (box.querySelector("[name=delete]").checked) { changes.deleted.push(b.id); continue; }
    const c = { id: b.id }; let any = false;
    for (const k of ["label", "text", "source", "block", "format"]) {
      const nv = val(box, k); if (nv === undefined) continue;
      const old = Array.isArray(b[k]) ? b[k].join("\n") : (b[k] ?? (k === "format" ? "default" : ""));
      if (String(old) !== nv) { c[k] = nv; any = true; }
    }
    if (any) changes.bullets.push(c);
  }
  const out = $("#edit-result"); out.innerHTML = "";
  try {
    const r = await api("/api/entry/save", { id: d.id, changes });
    out.append(msgBox(r.result.changed ? "ok" : "warn", r.result.changed ? `saved ${r.result.file}${r.result.rewritten ? " (file rewritten whole: comments inside it were lost)" : " (line edits; comments kept)"}` : "nothing changed"), checkBox(r.check));
    await loadTree(); renderTree(); renderSelection(); schedulePreview();
    const keep = out.innerHTML; await loadEntry(d.id); $("#edit-result").innerHTML = keep;
  } catch (err) { out.append(msgBox("err", err.message)); }
});
$("#new-entry").addEventListener("submit", async (ev) => {
  ev.preventDefault(); const f = ev.target, out = $("#edit-result"); out.innerHTML = "";
  try {
    const r = await api("/api/entry/new", { section: val(f, "section"), id: val(f, "id"), title: val(f, "title"), source: val(f, "source"), tags: val(f, "tags") });
    out.append(msgBox("ok", `created ${r.result.file}`), checkBox(r.check));
    await loadTree(); renderTree(); renderSelection(); f.classList.add("hidden");
    await initEdit(); $("#edit-entry").value = val(f, "id"); await loadEntry(val(f, "id"));
    $("#edit-result").append(msgBox("ok", `created ${r.result.file}`), checkBox(r.check));
  } catch (err) { out.append(msgBox("err", err.message)); }
});
$("#new-section").addEventListener("submit", async (ev) => {
  ev.preventDefault(); const f = ev.target, out = $("#edit-result"); out.innerHTML = "";
  try {
    const r = await api("/api/section/new", { name: val(f, "name"), title: val(f, "title"), style: val(f, "style") });
    out.append(msgBox("ok", `created ${r.result.folder}/${r.result.meta_updated ? " and added it to meta.yaml" : " (meta.yaml left as is: add it to section_order by hand)"}. Now add an entry to it.`), checkBox(r.check));
    await loadTree(); f.classList.add("hidden"); await initEdit();
    $("#new-entry").classList.remove("hidden"); $("#new-entry select[name=section]").value = val(f, "name");
  } catch (err) { out.append(msgBox("err", err.message)); }
});

// ------------------------------------------------------------------ conflicts
$("#conf-all").addEventListener("change", renderConflicts);
async function renderConflicts() {
  const box = $("#conflicts"); box.innerHTML = "";
  const list = await api(`/api/conflicts${$("#conf-all").checked ? "?all=1" : ""}`);
  if (!list.length) box.append(msgBox("ok", "No open conflicts."));
  for (const c of list) {
    const note = el("input", { placeholder: "note (optional): why you chose it", style: "width:100%" });
    const card = el("div", { class: "conf" },
      el("h4", {}, c.id, " ", el("span", { class: c.status === "open" ? "warn" : "muted" }, `[${c.status}]`)),
      el("div", { class: "muted" }, `${c.file} → ${c.path}`),
      c.note ? el("p", {}, c.note) : null);
    for (const cand of c.candidates) {
      const marks = [cand.n === c.default ? "default" : null, c.status === "resolved" && cand.n === c.chosen ? "CHOSEN" : null].filter(Boolean);
      card.append(el("div", { class: "cand" }, el("b", {}, `${cand.n}.`),
        el("div", {}, typeof cand.value === "object" ? JSON.stringify(cand.value) : String(cand.value),
          marks.length ? el("span", { class: "tag" }, `  <${marks.join(", ")}>`) : null,
          el("div", { class: "src" }, `source: ${Array.isArray(cand.source) ? cand.source.join("; ") : cand.source}${cand.verbatim ? "" : " (not verbatim)"}`)),
        el("button", { onclick: async (ev) => {
          ev.target.disabled = true;
          try {
            const r = await api("/api/resolve", { id: c.id, candidate: cand.n, note: note.value });
            await loadTree(); renderTree(); renderSelection(); schedulePreview(); await renderConflicts();
            $("#conflicts").prepend(msgBox("ok", `${c.id}: chose candidate ${cand.n} (edited ${r.result.file})`), checkBox(r.check));
          } catch (err) { alert(err.message); ev.target.disabled = false; }
        } }, "Choose")));
    }
    card.append(note);
    const own = el("input", { placeholder: "or write my own answer (a date such as 2026-08, a link, or text)", style: "width:100%" });
    const ownBtn = el("button", { onclick: async (ev) => {
      if (!own.value.trim()) { alert("Type your own answer first."); return; }
      ev.target.disabled = true;
      try {
        const r = await api("/api/resolve", { id: c.id, custom: own.value, note: note.value });
        await loadTree(); renderTree(); renderSelection(); schedulePreview(); await renderConflicts();
        $("#conflicts").prepend(msgBox("ok", `${c.id}: added your own answer as a new candidate and chose it (edited ${r.result.file})`), checkBox(r.check));
      } catch (err) { alert(err.message); ev.target.disabled = false; }
    } }, "Use my own");
    card.append(el("div", { class: "own" }, own, ownBtn));
    box.append(card);
  }
}

// ------------------------------------------------------------------ template
async function loadTemplate(name) {
  const dd = $("#tpl-name");
  if (!dd.options.length) for (const t of await api("/api/templates")) dd.append(el("option", { value: t, selected: t === "resume-base.tex" }, t));
  const r = await api(`/api/template?name=${encodeURIComponent(name || dd.value)}`);
  $("#tpl-text").value = r.text; $("#tpl-msg").textContent = `templates/${r.name}`;
}
$("#tpl-name").addEventListener("change", () => loadTemplate());
$("#tpl-reload").addEventListener("click", () => loadTemplate());
$("#tpl-save").addEventListener("click", async () => {
  try {
    const r = await api("/api/template", { name: $("#tpl-name").value, text: $("#tpl-text").value });
    $("#tpl-msg").textContent = `saved ${r.file}${r.warnings.length ? " — " + r.warnings.join("; ") : ""}`;
    schedulePreview();
  } catch (err) { $("#tpl-msg").textContent = err.message; }
});

// ------------------------------------------------------------------ cover letters
const L = { data: null, chosen: [], letter: null };
async function initLetters() {
  if (L.data) return;
  L.data = await api("/api/letters");
  const dd = $("#cl-letter"); dd.innerHTML = "";
  dd.append(el("option", { value: "" }, "(pick blocks yourself)"));
  for (const l of L.data.letters) if (l.blocks.length) dd.append(el("option", { value: l.id }, l.title));
  const tags = new Set(L.data.blocks.flatMap((b) => b.tags));
  for (const t of [...tags].sort()) $("#cl-tag").append(el("option", { value: t }, t));
  $("#cl-rules").textContent = L.data.rules || "(no RULES.md)";
  if (dd.options.length > 1) { dd.selectedIndex = 1; pickLetter(dd.value); }
  renderBlocks();
}
function pickLetter(id) {
  const l = L.data.letters.find((x) => x.id === id);
  L.letter = l || null;
  if (l) {
    L.chosen = l.blocks.slice();
    $("#cl-company").value = l.job.company || ""; $("#cl-role").value = l.job.role || "";
  }
  const facts = $("#cl-facts"); facts.innerHTML = "";
  const prefs = L.data.letters.filter((x) => !x.blocks.length);
  for (const src of [l, ...prefs].filter(Boolean)) {
    if (!src.facts.length) continue;
    facts.append(el("b", {}, src.title), el("ul", {}, src.facts.map((x) => el("li", {}, el("b", {}, x.key + ": "), String(x.value), el("span", { class: "tag" }, `  (${x.source})`)))));
  }
  renderBlocks(); scheduleLetter();
}
$("#cl-letter").addEventListener("change", (ev) => pickLetter(ev.target.value));
$("#cl-tag").addEventListener("change", renderBlocks);
for (const id of ["#cl-company", "#cl-role", "#cl-date"]) $(id).addEventListener("input", () => scheduleLetter());
function blockById(id) { return L.data.blocks.find((b) => b.id === id); }
function renderBlocks() {
  const ol = $("#cl-chosen"); ol.innerHTML = "";
  L.chosen.forEach((id, i) => {
    const b = blockById(id); if (!b) return;
    const mv = (d) => { const j = i + d; if (j < 0 || j >= L.chosen.length) return; [L.chosen[i], L.chosen[j]] = [L.chosen[j], L.chosen[i]]; renderBlocks(); scheduleLetter(); };
    ol.append(el("li", {}, el("span", { class: "ctl" }, el("button", { onclick: () => mv(-1) }, "↑"), el("button", { onclick: () => mv(1) }, "↓"),
      el("button", { onclick: () => { L.chosen.splice(i, 1); renderBlocks(); scheduleLetter(); } }, "✕")),
      el("b", {}, b.block), ` · ${b.company}: `, short(b.text.replace(/\\ /g, " "), 120)));
  });
  const box = $("#cl-blocks"); box.innerHTML = "";
  const tag = $("#cl-tag").value;
  for (const type of L.data.block_types) {
    const bs = L.data.blocks.filter((b) => b.block === type && (!tag || b.tags.includes(tag)));
    if (!bs.length) { box.append(el("div", { class: "muted" }, `${type}: no blocks yet`)); continue; }
    box.append(el("h4", {}, type));
    for (const b of bs) {
      const cb = el("input", { type: "checkbox", checked: L.chosen.includes(b.id), onchange: () => {
        if (cb.checked) L.chosen.push(b.id); else L.chosen.splice(L.chosen.indexOf(b.id), 1);
        renderBlocks(); scheduleLetter(); } });
      box.append(el("label", { class: "blk" }, cb, " ", short(b.text.replace(/\\ /g, " "), 260),
        el("div", { class: "meta" }, `${b.id} · ${b.company}, ${b.role} · tags: ${b.tags.join(", ")} · ${b.source}`)));
    }
  }
}
let letterSeq = 0;
const scheduleLetter = debounce(async () => {
  const seq = ++letterSeq, box = $("#letter-preview");
  if (!L.chosen.length) { box.innerHTML = ""; box.append(msgBox("warn", "Choose a letter or some blocks.")); return; }
  box.classList.add("busy");
  try {
    const r = await api("/api/letter/preview", { blocks: L.chosen, company: $("#cl-company").value, role: $("#cl-role").value, date: $("#cl-date").value });
    if (seq === letterSeq) showPreview(box, r, r.warnings);
  } catch (err) { if (seq === letterSeq) { box.innerHTML = ""; box.append(msgBox("err", err.message)); } }
  finally { if (seq === letterSeq) box.classList.remove("busy"); }
}, 700);

// ------------------------------------------------------------------ start
(async function start() {
  try {
    await loadTree();
    renderTagFilter(); renderTree();
    const ps = await loadPresets();
    const first = ps.length ? ps[0].name : "";
    $("#preset").value = first;
    await loadPreset(first);
    const tab = location.hash.replace("#", "");
    if (["resume", "edit", "conflicts", "template", "letters"].includes(tab)) showTab(tab);
  } catch (err) { document.body.prepend(msgBox("err", `Could not load: ${err.message}`)); }
})();
