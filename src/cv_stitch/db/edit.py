"""Write changes back to the YAML files with small line edits, so comments and layout survive (like `resolve`).

Every edit is verified: the edited text is parsed again and must equal the intended data. If a line edit cannot
produce that (unusual hand formatting), the file is rewritten whole; then only the header comments are kept and
the result says so (`rewritten: true`).
"""
from __future__ import annotations

import copy
import datetime as _dt
import re
from pathlib import Path

import yaml

from .core import DB, FORMAT_RE, ID_RE, Flow, dump_yaml, is_conflict, load_yaml

ENTRY_FIELD_ORDER = ["id", "title", "org", "role", "location", "start", "end", "dates_display", "order", "tags",
                     "used_in", "source", "as_of", "inferred", "job", "bullets", "facts", "links", "notes"]
EDITABLE_FIELDS = ["title", "org", "role", "location", "start", "end", "dates_display", "as_of", "source"]
REQUIRED_FIELDS = {"id", "title", "source"}
BULLET_FIELDS = ["label", "text", "source", "block", "format"]
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


class EditError(ValueError):
    pass


# ----------------------------------------------------------------------------- line helpers

def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _is_meta(line: str) -> bool:
    s = line.strip()
    return not s or s.startswith("#")


def _dump_kv(key, value, indent: int) -> list[str]:
    if isinstance(value, list) and value and all(isinstance(x, str) and len(x) < 40 for x in value) and key == "tags":
        value = Flow(value)
    text = dump_yaml({key: value})
    return [(" " * indent + ln if ln.strip() else ln) for ln in text.splitlines(keepends=True)]


def _block_end(lines: list[str], start: int, level: int, stop: int) -> int:
    """End (exclusive) of the key at lines[start] whose key sits at indent `level`; trailing comments stay out."""
    end = start + 1
    j = start + 1
    while j < stop:
        ln = lines[j]
        if _is_meta(ln):
            j += 1
            continue
        ind = _indent(ln)
        # deeper lines, or a "- " list item at the same indent (PyYAML writes "key:\n- a"), belong to the key
        if ind > level or (ind == level and ln.lstrip().startswith("- ") and level == _key_indent(lines[start])):
            end = j + 1
            j += 1
            continue
        break
    return end


def _key_indent(line: str) -> int:
    s = line.lstrip(" ")
    return _indent(line) + (2 if s.startswith("- ") else 0)


def _find_key(lines, key, level, lo, hi):
    pat = re.compile(r"^(\s*)(- )?" + re.escape(key) + r":(\s|$)")
    for i in range(lo, hi):
        m = pat.match(lines[i].rstrip("\n"))
        if m and _key_indent(lines[i]) == level:
            return i
    return None


def _set_key(lines, key, value, level, lo, hi, order, item_first_line=None):
    """Replace / insert / delete (value None) `key` at indent `level` within lines[lo:hi]. Returns new hi."""
    i = _find_key(lines, key, level, lo, hi)
    if i is not None:
        end = _block_end(lines, i, level, hi)
        dash = lines[i].lstrip(" ").startswith("- ")
        if value is None:
            if dash:
                raise EditError(f"cannot delete {key!r}: it is the first key of its list item")
            del lines[i:end]
            return hi - (end - i)
        new = _dump_kv(key, value, level)
        if dash:  # "- key: v" (first key of a list item)
            new[0] = " " * (level - 2) + "- " + new[0].lstrip(" ")
        lines[i:end] = new
        return hi + len(new) - (end - i)
    if value is None:
        return hi
    new = _dump_kv(key, value, level)
    # insert before the first existing key that comes after `key` in the canonical order
    after = order[order.index(key) + 1:] if key in order else []
    pos = None
    for k in after:
        j = _find_key(lines, k, level, lo, hi)
        if j is not None and not lines[j].lstrip(" ").startswith("- "):
            pos = j if pos is None else min(pos, j)
    if pos is None:
        pos = hi
        while pos > lo and _is_meta(lines[pos - 1]):
            pos -= 1
    lines[pos:pos] = new
    return hi + len(new)


def _list_items(lines, lo, hi):
    """(start, end) of each '- ' item directly inside lines[lo:hi] (the body of a list-valued key)."""
    items, ind = [], None
    for i in range(lo, hi):
        ln = lines[i]
        if _is_meta(ln):
            continue
        if ln.lstrip(" ").startswith("- "):
            if ind is None:
                ind = _indent(ln)
            if _indent(ln) == ind:
                items.append(i)
    out = []
    for n, s in enumerate(items):
        e = items[n + 1] if n + 1 < len(items) else hi
        while e > s + 1 and _is_meta(lines[e - 1]):
            e -= 1
        out.append((s, e))
    return out, (ind if ind is not None else 0)


def _item_id(line: str):
    m = re.match(r"^\s*- id:\s*['\"]?([^'\"#\s]+)", line)
    return m.group(1) if m else None


# ----------------------------------------------------------------------------- entries

def _header_comments(text: str) -> str:
    out = []
    for ln in text.splitlines(keepends=True):
        if ln.startswith("#") or not ln.strip():
            out.append(ln)
        else:
            break
    return "".join(out)


def _clean(v):
    if isinstance(v, str):
        v = v.replace("\r\n", "\n").strip()
        return v or None
    return v


def _source_value(v):
    if isinstance(v, list):
        v = [s.strip() for s in v if s and s.strip()]
        return v if len(v) > 1 else (v[0] if v else None)
    if isinstance(v, str) and "\n" in v:
        return _source_value(v.split("\n"))
    return _clean(v)


def _norm(o):
    """Normalise parsed YAML for comparison (dates -> iso strings, Flow -> list)."""
    if isinstance(o, dict):
        return {k: _norm(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_norm(v) for v in o]
    if isinstance(o, (_dt.date, _dt.datetime)):
        return o.isoformat()
    return o


def apply_entry_changes(data: dict, changes: dict) -> dict:
    """The intended new data (used to verify the line edits)."""
    new = copy.deepcopy(data)
    for k, v in (changes.get("fields") or {}).items():
        if k not in EDITABLE_FIELDS:
            raise EditError(f"field {k!r} cannot be edited here")
        if is_conflict(data.get(k)):
            if v is not None:
                raise EditError(f"{k} is a conflict: resolve it in the Conflicts tab (or edit the file)")
            continue
        v = _source_value(v) if k == "source" else _clean(v)
        if v is None:
            if k in REQUIRED_FIELDS:
                raise EditError(f"{k} is required")
            new.pop(k, None)
        else:
            new[k] = v
    if "tags" in changes and changes["tags"] is not None:
        tags = [t.strip() for t in changes["tags"] if t and t.strip()]
        if tags or "tags" in new:
            new["tags"] = tags
    bullets = new.get("bullets") or []
    byid = {b.get("id"): b for b in bullets}
    for bc in changes.get("bullets") or []:
        bid = bc.get("id")
        if not bid or not ID_RE.match(bid):
            raise EditError(f"bad bullet id {bid!r}")
        if bc.get("new"):
            if bid in byid:
                raise EditError(f"bullet id {bid!r} already exists")
            if not str(bid).startswith(str(data.get("id")) + "."):
                raise EditError(f"new bullet ids must start with '{data.get('id')}.'")
            b = {"id": bid}
            for k in BULLET_FIELDS:
                v = _source_value(bc.get(k)) if k == "source" else _clean(bc.get(k))
                if k == "format" and v == "default":
                    v = None
                if v is not None:
                    b[k] = v
            if not b.get("text"):
                raise EditError(f"{bid}: text is required")
            bullets.append(b)
            byid[bid] = b
            continue
        if bid not in byid:
            raise EditError(f"unknown bullet {bid!r}")
        b = byid[bid]
        for k in BULLET_FIELDS:
            if k not in bc:
                continue
            if is_conflict(b.get(k)):
                if bc[k] is not None:
                    raise EditError(f"{bid}.{k} is a conflict: resolve it in the Conflicts tab")
                continue
            v = _source_value(bc[k]) if k == "source" else _clean(bc[k])
            if k == "format" and v == "default":
                v = None  # the UI's "default" choice removes the line
            if v is None:
                if k in ("text", "source"):
                    raise EditError(f"{bid}: {k} is required")
                b.pop(k, None)
            else:
                b[k] = v
    for b in bullets:
        if b.get("format") is not None and not (isinstance(b["format"], str) and FORMAT_RE.match(b["format"])):
            raise EditError(f"{b.get('id')}: format must be a command name of letters only (or default)")
    deleted = set(changes.get("deleted") or [])
    if deleted - set(byid):
        raise EditError(f"unknown bullet(s) to delete: {sorted(deleted - set(byid))}")
    bullets = [b for b in bullets if b.get("id") not in deleted]
    if bullets or "bullets" in new:
        new["bullets"] = bullets
    return new


def edit_entry_text(text: str, data: dict, new: dict) -> str:
    """Line-edit `text` (the file) from `data` (parsed) to `new`."""
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    hi = len(lines)
    for k in EDITABLE_FIELDS + ["tags"]:
        if _norm(data.get(k)) != _norm(new.get(k)):
            hi = _set_key(lines, k, new.get(k), 0, 0, hi, ENTRY_FIELD_ORDER)
    old_b = {b.get("id"): b for b in data.get("bullets") or []}
    new_b = {b.get("id"): b for b in new.get("bullets") or []}
    if _norm(old_b) == _norm(new_b):
        return "".join(lines)
    bi = _find_key(lines, "bullets", 0, 0, hi)
    if bi is None or lines[bi].strip() in ("bullets: []", "bullets:[]"):
        blist = [b for b in new.get("bullets") or []]
        new_lines = _dump_kv("bullets", blist, 0) if blist else ["bullets: []\n"]
        if bi is None:
            hi = _set_key(lines, "bullets", blist or [], 0, 0, hi, ENTRY_FIELD_ORDER)
        else:
            lines[bi:bi + 1] = new_lines
        return "".join(lines)
    bend = _block_end(lines, bi, 0, hi)
    items, ind = _list_items(lines, bi + 1, bend)
    spans = {_item_id(lines[s]): (s, e) for s, e in items}
    # edit / delete existing items, bottom-up so earlier spans stay valid
    for s, e in sorted(spans.values(), reverse=True):
        bid = _item_id(lines[s])
        if bid not in new_b:
            del lines[s:e]
            continue
        ob, nb = old_b.get(bid), new_b[bid]
        if _norm(ob) == _norm(nb):
            continue
        sub_hi = e
        for k in BULLET_FIELDS + ["tags"]:
            if _norm(ob.get(k)) != _norm(nb.get(k)):
                sub_hi = _set_key(lines, k, nb.get(k), ind + 2, s, sub_hi,
                                  ["id", "block", "format", "label", "text", "source", "as_of", "tags", "links", "verbatim",
                                   "inferred", "used_in", "notes", "variants"])
    # append new items at the end of the bullets block
    added = [b for bid, b in new_b.items() if bid not in old_b]
    if added:
        bi = _find_key(lines, "bullets", 0, 0, len(lines))
        bend = _block_end(lines, bi, 0, len(lines))
        dumped = dump_yaml(added).splitlines(keepends=True)
        lines[bend:bend] = [(" " * ind + ln if ln.strip() else ln) for ln in dumped]
    return "".join(lines)


def save_entry(db: DB, entry_id: str, changes: dict) -> dict:
    found = [(p, e) for _s, p, e in db.entries() if e.get("id") == entry_id]
    if not found:
        raise EditError(f"unknown entry {entry_id!r}")
    path = found[0][0]
    text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    new = apply_entry_changes(data, changes)
    rewritten = False
    try:
        out = edit_entry_text(text, data, new)
        ok = _norm(yaml.safe_load(out)) == _norm(new)
    except (EditError, yaml.YAMLError, IndexError, TypeError):
        ok = False
    if not ok:
        out = _header_comments(text) + dump_yaml(new)
        rewritten = True
        if _norm(yaml.safe_load(out)) != _norm(new):
            raise EditError("could not write the change safely; the file was not modified")
    if out != text:
        path.write_text(out, encoding="utf-8")
    return {"file": str(path.relative_to(db.root)), "changed": out != text, "rewritten": rewritten}


def new_entry(db: DB, section: str, entry_id: str, title: str, source: str | None = None,
              tags: list[str] | None = None, today: str | None = None) -> dict:
    if section not in db.sections:
        raise EditError(f"unknown section {section!r} (add it first)")
    if not entry_id or not ID_RE.match(entry_id) or "~" in entry_id or "." in entry_id:
        raise EditError("entry id: lowercase letters, digits and '-' only")
    if entry_id in db.entry_map():
        raise EditError(f"id {entry_id!r} already exists")
    if not (title or "").strip():
        raise EditError("title is required")
    today = today or _dt.date.today().isoformat()
    path = db.root / section / f"{entry_id}.yaml"
    data = {"id": entry_id, "title": title.strip()}
    data["tags"] = Flow([t for t in (tags or []) if t])
    data["source"] = (source or "").strip() or f"owner ({today})"
    data["bullets"] = []
    head = (f"# {section}/{entry_id}.yaml - {title.strip()}\n"
            "# Edit freely, then run: rdb check   (format: schema.md; how-to: README.md)\n")
    path.write_text(head + dump_yaml(data), encoding="utf-8")
    return {"file": str(path.relative_to(db.root))}


def new_section(db: DB, name: str, title: str | None = None, style: str = "entries") -> dict:
    """Make the folder and register it in meta.yaml (section_order + sections), with line edits."""
    if not name or not NAME_RE.match(name):
        raise EditError("section name: lowercase letters, digits and '-' only")
    if style not in ("entries", "lines", "letter"):
        raise EditError("style must be entries, lines or letter")
    d = db.root / name
    if d.exists():
        raise EditError(f"{name}/ already exists")
    from .core import NON_SECTION_DIRS
    if name in NON_SECTION_DIRS:
        raise EditError(f"{name!r} is reserved")
    meta_p = db.root / "meta.yaml"
    text = meta_p.read_text(encoding="utf-8")
    meta = yaml.safe_load(text)
    title = (title or "").strip() or name.replace("-", " ").title()
    new_text = text
    m = re.search(r"(?ms)^section_order:\s*\[(.*?)\]", new_text)
    if m:
        inner = m.group(1).rstrip()
        new_text = new_text[:m.start(1)] + inner + f", {name}" + new_text[m.end(1):]
    entry = f"  {name}: {{title: {json_str(title)}, style: {style}}}\n"
    lines = new_text.splitlines(keepends=True)
    si = _find_key(lines, "sections", 0, 0, len(lines))
    if si is not None:
        end = _block_end(lines, si, 0, len(lines))
        lines[end:end] = [entry]
        new_text = "".join(lines)
    parsed = yaml.safe_load(new_text)
    expect = copy.deepcopy(meta)
    expect["section_order"] = list(meta.get("section_order") or []) + [name]
    expect.setdefault("sections", {})[name] = {"title": title, "style": style}
    if parsed != expect:  # unusual meta.yaml layout: leave meta alone, the folder still works (shown last)
        new_text = None
    d.mkdir()
    (d / ".gitkeep").write_text("", encoding="utf-8")
    if new_text is not None:
        meta_p.write_text(new_text, encoding="utf-8")
    return {"folder": name, "meta_updated": new_text is not None}


def json_str(s: str) -> str:
    """A YAML flow-safe scalar."""
    return yaml.safe_dump(s, default_flow_style=True, width=4096).strip().removesuffix("...").strip()


# ----------------------------------------------------------------------------- selections / templates

def save_selection(db: DB, name: str, sel: dict, overwrite: bool = False, today: str | None = None) -> dict:
    if not name or not NAME_RE.match(name):
        raise EditError("selection name: lowercase letters, digits and '-' only")
    path = db.root / "selections" / f"{name}.yaml"
    if path.exists() and not overwrite:
        raise EditError(f"selections/{name}.yaml exists (tick overwrite to replace it)")
    emap = db.entry_map()
    out = {"name": name}
    for k in ("description", "based_on", "template"):
        if sel.get(k):
            out[k] = sel[k]
    out["contact"] = {"phone": bool((sel.get("contact") or {}).get("phone", True))}
    if sel.get("titles"):
        out["titles"] = dict(sel["titles"])
    secs = {}
    for sec, items in (sel.get("sections") or {}).items():
        lst = []
        for it in items or []:
            eid = it.get("id") if isinstance(it, dict) else it
            if eid not in emap:
                raise EditError(f"unknown entry {eid!r}")
            row = {"id": eid}
            if isinstance(it, dict) and it.get("bullets") is not None:
                row["bullets"] = [({"id": b["id"], "inline": True} if isinstance(b, dict) and b.get("inline")
                                   else (b["id"] if isinstance(b, dict) else b)) for b in it["bullets"]]
            lst.append(row)
        if lst:
            secs[sec] = lst
    out["sections"] = secs
    today = today or _dt.date.today().isoformat()
    head = (f"# selections/{name}.yaml - saved from `rdb ui` on {today}\n"
            f"# Build:  rdb build-tex --db . --select selections/{name}.yaml --out build/{name}.tex --pdf\n")
    path.parent.mkdir(exist_ok=True)
    path.write_text(head + dump_yaml(out), encoding="utf-8")
    return {"file": str(path.relative_to(db.root))}


def template_path(db: DB, name: str) -> Path:
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.tex$", name or ""):
        raise EditError("template name must be a .tex file name in templates/")
    return db.root / "templates" / name


def save_template(db: DB, name: str, text: str) -> dict:
    p = template_path(db, name)
    if not p.exists():
        raise EditError(f"templates/{name} does not exist")
    text = text.replace("\r\n", "\n")
    missing = [m for m in ("<<BODY>>", "<<NAME>>") if m not in text]
    p.write_text(text, encoding="utf-8")
    return {"file": f"templates/{name}",
            "warnings": [f"marker {m} is missing: the tools fill it in, so the output will lack it" for m in missing]}


def load_selection(db: DB, name: str) -> dict:
    if not NAME_RE.match(name or ""):
        raise EditError("bad selection name")
    p = db.root / "selections" / f"{name}.yaml"
    if not p.exists():
        raise EditError(f"no selections/{name}.yaml")
    return load_yaml(p) or {}
