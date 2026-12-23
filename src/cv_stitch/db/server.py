"""`rdb ui`: a small local web app for the resume database (Python stdlib http.server + static files).

Binds to 127.0.0.1 only. The database is re-read on every request, so edits made in an editor show up on reload.
Writes go through core.resolve_in_file and edit.py (line edits that keep comments), then `check` runs.

API (JSON unless noted):
  GET  /api/tree                      sections -> entries -> bullets (+ variants, tags, open-conflict counts)
  GET  /api/presets                   selections/*.yaml names
  GET  /api/select?preset=NAME        one selection, normalised
  POST /api/selection/save            {name, selection, overwrite}
  POST /api/preview                   {selection, name}  -> build-tex + compile; {build, pages, fill, pngs, ...}
  GET  /api/build/<id>/<file>         built .tex / .pdf / .png   (?download=NAME for a download)
  GET  /api/entry?id=ID               one entry (data + YAML text)
  POST /api/entry/save                {id, changes}  -> {result, check}
  POST /api/entry/new                 {section, id, title, source, tags}
  POST /api/section/new               {name, title, style}
  GET  /api/check                     {errors, warnings, summary}
  GET  /api/conflicts[?all=1]         conflicts with candidates and sources
  POST /api/resolve                   {id, candidate, note} or {id, custom, note} (write my own)
  GET  /api/templates, /api/template?name=X.tex ;  POST /api/template {name, text}
  GET  /api/letters                   letters, blocks, preferences
  POST /api/letter/preview            {letter | blocks, company, role, date}
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import mimetypes
import re
import shutil
import sys
import threading
import traceback
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from . import core, edit, letters, texbuild

STATIC = Path(__file__).resolve().parent / "static"
FILTER_TAGS = ["quant", "software", "scicomp", "ml", "hardware", "nuclear", "research", "bio"]
BUILD_RE = re.compile(r"^[0-9a-f]{16}$")
FILE_RE = re.compile(r"^[A-Za-z0-9_.-]+\.(tex|pdf|png|log)$")
KEEP_BUILDS = 40
HOST = "127.0.0.1"


class Api:
    """All the logic, independent of HTTP (so it is easy to test)."""

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.lock = threading.RLock()
        self.build_root = self.root / "build" / "ui"

    def db(self) -> core.DB:
        return core.DB(self.root)

    # ------------------------------------------------------------------ read
    def tree(self) -> dict:
        db = self.db()
        open_by_entry = {}
        for _p, e, cpath, c in core.all_conflicts(db):
            if c.get("status") == "open":
                open_by_entry.setdefault(e.get("id"), []).append({"id": c["conflict"], "path": cpath})
        secs = []
        for sec, items in db.sections.items():
            ents = []
            for path, e in items:
                bl = []
                for b in e.get("bullets") or []:
                    bl.append({"id": b.get("id"), "label": b.get("label"), "format": b.get("format"), "text": core.effective(b.get("text")),
                               "tags": b.get("tags") or [], "block": b.get("block"),
                               "conflict": core.is_conflict(b.get("text")),
                               "verbatim": b.get("verbatim") is not False,
                               "variants": [{"id": v.get("id"), "label": v.get("label"), "text": v.get("text"),
                                             "used_in": v.get("used_in") or [], "note": v.get("note"),
                                             "verbatim": v.get("verbatim") is not False}
                                            for v in b.get("variants") or []]})
                ents.append({"id": e.get("id"), "title": core.effective(e.get("title")), "file": str(path.relative_to(db.root)),
                             "role": core.effective(e.get("role")), "tags": e.get("tags") or [],
                             "dates": core.effective(e.get("dates_display")) or core._dates(e),
                             "conflicts": open_by_entry.get(e.get("id"), []), "bullets": bl})
            secs.append({"name": sec, "title": db.section_title(sec), "style": db.section_style(sec), "entries": ents})
        return {"root": str(db.root), "sections": secs, "filter_tags": FILTER_TAGS,
                "tags": db.meta.get("tags") or {}, "formats": core.format_commands(db), "engine": texbuild.find_engine()[0],
                "pdftoppm": bool(shutil.which("pdftoppm"))}

    def presets(self) -> list:
        out = []
        for p in sorted((self.root / "selections").glob("*.yaml")):
            try:
                d = core.load_yaml(p) or {}
            except Exception:  # noqa: BLE001 - a broken file still shows up (check reports it)
                d = {}
            out.append({"name": p.stem, "description": d.get("description") or ""})
        return out

    def select(self, name: str) -> dict:
        sel = edit.load_selection(self.db(), name)
        norm = {}
        for sec, items in (sel.get("sections") or {}).items():
            norm[sec] = []
            for it in items or []:
                if isinstance(it, dict):
                    bl = it.get("bullets")
                    norm[sec].append({"id": it["id"], "bullets": None if bl is None else
                                      [{"id": b["id"], "inline": bool(b.get("inline"))} if isinstance(b, dict)
                                       else {"id": b, "inline": False} for b in bl]})
                else:
                    norm[sec].append({"id": it, "bullets": None})
        out = {k: v for k, v in sel.items() if k != "sections"}
        out["sections"] = norm
        out["name"] = name
        return out

    def entry(self, eid: str) -> dict:
        db = self.db()
        for sec, path, e in db.entries():
            if e.get("id") == eid:
                return {"section": sec, "file": str(path.relative_to(db.root)), "letter": db.is_letter_section(sec),
                        "data": _jsonable(e), "yaml": path.read_text(encoding="utf-8"),
                        "conflict_fields": [k for k, v in e.items() if core.is_conflict(v)]}
        raise edit.EditError(f"unknown entry {eid!r}")

    def check(self) -> dict:
        db = self.db()
        errors, warns = core.check(db)
        n_e = sum(len(v) for v in db.sections.values())
        return {"errors": errors, "warnings": warns, "summary": f"{len(db.sections)} sections, {n_e} entries"}

    def conflicts(self, include_all: bool = False) -> list:
        db = self.db()
        out = []
        for path, e, cpath, c in core.all_conflicts(db):
            if not include_all and c.get("status") != "open":
                continue
            out.append({"id": c["conflict"], "status": c.get("status"), "file": str(path.relative_to(db.root)),
                        "entry": e.get("id"), "path": cpath, "note": c.get("note"), "default": c.get("default"),
                        "chosen": c.get("chosen"), "resolved_by": c.get("resolved_by"),
                        "resolved_at": _jsonable(c.get("resolved_at")),
                        "candidates": [{"n": i, "value": _jsonable(cand.get("value")), "source": cand.get("source"),
                                        "verbatim": cand.get("verbatim") is not False}
                                       for i, cand in enumerate(c.get("candidates") or [], 1)]})
        return out

    def templates(self) -> list:
        return sorted(p.name for p in (self.root / "templates").glob("*.tex"))

    def template(self, name: str) -> dict:
        p = edit.template_path(self.db(), name)
        if not p.exists():
            raise edit.EditError(f"no templates/{name}")
        return {"name": name, "text": p.read_text(encoding="utf-8")}

    def letters(self) -> dict:
        db = self.db()
        out = letters.list_letters(db)
        out["templates"] = self.templates()
        rules = None
        for sec in db.sections:
            if db.is_letter_section(sec) and (db.root / sec / "RULES.md").exists():
                rules = (db.root / sec / "RULES.md").read_text(encoding="utf-8")
        out["rules"] = rules
        return out

    # ------------------------------------------------------------------ write
    def save_selection(self, body: dict) -> dict:
        with self.lock:
            return edit.save_selection(self.db(), body.get("name", ""), body.get("selection") or {},
                                       bool(body.get("overwrite")))

    def save_entry(self, body: dict) -> dict:
        with self.lock:
            res = edit.save_entry(self.db(), body.get("id", ""), body.get("changes") or {})
            return {"result": res, "check": self.check()}

    def new_entry(self, body: dict) -> dict:
        with self.lock:
            tags = body.get("tags") or []
            if isinstance(tags, str):
                tags = [t.strip() for t in tags.split(",") if t.strip()]
            res = edit.new_entry(self.db(), body.get("section", ""), body.get("id", ""), body.get("title", ""),
                                 body.get("source"), tags)
            return {"result": res, "check": self.check()}

    def new_section(self, body: dict) -> dict:
        with self.lock:
            res = edit.new_section(self.db(), body.get("name", ""), body.get("title"), body.get("style") or "entries")
            return {"result": res, "check": self.check()}

    def resolve(self, body: dict) -> dict:
        cid, n = body.get("id"), body.get("candidate")
        if body.get("custom") is not None:  # "Write my own": new candidate + resolve, rolled back if check fails
            with self.lock:
                try:
                    res = core.resolve_custom(self.db(), cid, body["custom"], (body.get("note") or "").strip() or None,
                                              body.get("by") or "owner")
                except ValueError as ex:
                    raise edit.EditError(str(ex)) from None
                return {"result": res, "check": self.check()}
        try:
            n = int(n)
        except (TypeError, ValueError):
            raise edit.EditError("candidate must be a number") from None
        with self.lock:
            db = self.db()
            for path, _e, _cp, c in core.all_conflicts(db):
                if c["conflict"] == cid:
                    if not 1 <= n <= len(c.get("candidates") or []):
                        raise edit.EditError(f"candidate must be 1..{len(c.get('candidates') or [])}")
                    core.resolve_in_file(path, cid, n, (body.get("note") or "").strip() or None,
                                         body.get("by") or "owner", _dt.date.today().isoformat())
                    return {"result": {"file": str(path.relative_to(db.root)), "id": cid, "chosen": n},
                            "check": self.check()}
        raise edit.EditError(f"no conflict {cid!r}")

    def save_template(self, body: dict) -> dict:
        with self.lock:
            return edit.save_template(self.db(), body.get("name", ""), body.get("text", ""))

    # ------------------------------------------------------------------ build
    def _compile(self, tex: str, stem: str) -> dict:
        engine = texbuild.find_engine()[0] or "none"  # same .tex, other engine -> other build
        h = hashlib.sha256((engine + "\0" + tex).encode("utf-8")).hexdigest()[:16]
        d = self.build_root / h
        cached = d / "result.json"
        if cached.exists():
            return json.loads(cached.read_text(encoding="utf-8"))
        with self.lock:
            d.mkdir(parents=True, exist_ok=True)
            tex_p = d / f"{stem}.tex"
            tex_p.write_text(tex, encoding="utf-8")
            res = texbuild.compile_tex(tex_p)
            out = {"build": h, "engine": res.get("engine"), "ok": bool(res.get("ok")), "pages": res.get("pages"),
                   "fill": res.get("fill"), "overfull": res.get("overfull"), "error": res.get("error"),
                   "tex_url": f"/api/build/{h}/{stem}.tex", "pdf_url": None, "pngs": []}
            if res.get("ok"):
                out["pdf_url"] = f"/api/build/{h}/{stem}.pdf"
                out["pngs"] = [f"/api/build/{h}/{p.name}" for p in texbuild.render_pngs(Path(res["pdf"]))]
            if not res.get("engine"):
                out["message"] = ("No TeX engine found, so there is no PDF. The .tex below is complete: install "
                                  "TeX Live / MacTeX / MiKTeX (pdflatex) or tectonic, or upload the .tex to Overleaf.")
            elif not res.get("ok"):
                out["message"] = f"{res.get('engine')} failed; see the error below."
            if res.get("engine"):  # a missing engine is not cached: installing one should work without a restart
                cached.write_text(json.dumps(out), encoding="utf-8")
            self._prune()
            return out

    def _prune(self):
        dirs = sorted((p for p in self.build_root.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)
        for p in dirs[:-KEEP_BUILDS]:
            shutil.rmtree(p, ignore_errors=True)

    def preview(self, body: dict) -> dict:
        db = self.db()
        sel = _selection_for_build(body.get("selection") or {})
        tex = core.build_tex(db, sel)
        out = self._compile(tex, "resume")
        out["tex"] = tex
        out["filename"] = re.sub(r"[^A-Za-z0-9_.-]+", "-", body.get("name") or "resume").strip("-") or "resume"
        return out

    def letter_preview(self, body: dict) -> dict:
        db = self.db()
        built = letters.build_letter(db, body)
        out = self._compile(built["tex"], "letter")
        out["tex"] = built["tex"]
        out["warnings"] = built["warnings"]
        out["filename"] = built["filename"]
        return out

    def build_file(self, build: str, name: str) -> Path:
        if not BUILD_RE.match(build or "") or not FILE_RE.match(name or ""):
            raise FileNotFoundError(name)
        p = self.build_root / build / name
        if not p.is_file():
            raise FileNotFoundError(name)
        return p


def _selection_for_build(sel: dict) -> dict:
    """UI selection ({sections: {sec: [{id, bullets: [{id, inline}] | null}]}}) -> selection file format."""
    out = {k: v for k, v in sel.items() if k in ("contact", "titles", "template")}
    if out.get("template") and not re.match(r"^templates/[A-Za-z0-9._-]+\.tex$", str(out["template"])):
        raise edit.EditError("template must be templates/<name>.tex")
    secs = {}
    for sec, items in (sel.get("sections") or {}).items():
        lst = []
        for it in items or []:
            if isinstance(it, str):
                lst.append(it)
                continue
            row = {"id": it["id"]}
            if it.get("bullets") is not None:
                row["bullets"] = [({"id": b["id"], "inline": True} if b.get("inline") else b["id"])
                                  if isinstance(b, dict) else b for b in it["bullets"]]
            lst.append(row)
        if lst:
            secs[sec] = lst
    out["sections"] = secs
    return out


def _jsonable(o):
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_jsonable(v) for v in o]
    if isinstance(o, (_dt.date, _dt.datetime)):
        return o.isoformat()
    return o


class Handler(BaseHTTPRequestHandler):
    api: Api = None  # set by make_server
    port: int = 0
    server_version = "rdb-ui"
    quiet = False

    def log_message(self, fmt, *args):  # noqa: D401
        if not self.quiet:
            sys.stderr.write("rdb ui: " + (fmt % args) + "\n")

    # --------------------------------------------------------------- helpers
    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        return host in {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        return origin is None or origin in {f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}"}

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; frame-src 'self'; "
                         "object-src 'self'; style-src 'self' 'unsafe-inline'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _error(self, code: int, msg: str):
        self._json({"error": msg}, code)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 5_000_000:
            raise edit.EditError("request too large")
        raw = self.rfile.read(n) if n else b"{}"
        data = json.loads(raw.decode("utf-8") or "{}")
        if not isinstance(data, dict):
            raise edit.EditError("JSON object expected")
        return data

    # --------------------------------------------------------------- verbs
    def do_GET(self):  # noqa: N802
        if not self._host_ok():
            return self._error(403, "bad Host header (open http://127.0.0.1:PORT)")
        u = urlparse(self.path)
        q = {k: v[-1] for k, v in parse_qs(u.query).items()}
        path = u.path
        try:
            if path in ("/", "/index.html"):
                return self._static("index.html")
            if path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            if path.startswith("/api/build/"):
                parts = path.split("/")
                if len(parts) != 5:
                    return self._error(404, "not found")
                p = self.api.build_file(parts[3], parts[4])
                extra = {}
                if q.get("download"):
                    name = re.sub(r"[^A-Za-z0-9 ._()-]+", "", q["download"]).strip() or p.stem
                    fname = f"{name}{p.suffix}"
                    extra["Content-Disposition"] = f"attachment; filename=\"{fname}\"; filename*=UTF-8''{quote(fname)}"
                ctype = {".tex": "text/plain; charset=utf-8", ".log": "text/plain; charset=utf-8",
                         ".pdf": "application/pdf", ".png": "image/png"}[p.suffix]
                return self._send(200, p.read_bytes(), ctype, extra)
            routes = {
                "/api/tree": lambda: self.api.tree(),
                "/api/presets": lambda: self.api.presets(),
                "/api/select": lambda: self.api.select(q.get("preset", "")),
                "/api/entry": lambda: self.api.entry(q.get("id", "")),
                "/api/check": lambda: self.api.check(),
                "/api/conflicts": lambda: self.api.conflicts(q.get("all") in ("1", "true")),
                "/api/templates": lambda: self.api.templates(),
                "/api/template": lambda: self.api.template(q.get("name", "")),
                "/api/letters": lambda: self.api.letters(),
            }
            if path not in routes:
                return self._error(404, "not found")
            return self._json(routes[path]())
        except FileNotFoundError:
            return self._error(404, "not found")
        except (edit.EditError, ValueError) as e:
            return self._error(400, str(e))
        except SystemExit as e:
            return self._error(400, str(e))
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._error(500, f"{type(e).__name__}: {e}")

    do_HEAD = do_GET

    def do_POST(self):  # noqa: N802
        if not self._host_ok() or not self._origin_ok():
            return self._error(403, "cross-origin request refused")
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self._error(415, "send application/json")
        path = urlparse(self.path).path
        routes = {
            "/api/selection/save": self.api.save_selection,
            "/api/preview": self.api.preview,
            "/api/entry/save": self.api.save_entry,
            "/api/entry/new": self.api.new_entry,
            "/api/section/new": self.api.new_section,
            "/api/resolve": self.api.resolve,
            "/api/template": self.api.save_template,
            "/api/letter/preview": self.api.letter_preview,
        }
        if path not in routes:
            return self._error(404, "not found")
        try:
            return self._json(routes[path](self._body()))
        except (edit.EditError, ValueError, KeyError) as e:
            return self._error(400, str(e))
        except SystemExit as e:
            return self._error(400, str(e))
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._error(500, f"{type(e).__name__}: {e}")

    def _static(self, name: str):
        if not re.match(r"^[A-Za-z0-9_-]+\.(html|js|css|svg)$", name):
            return self._error(404, "not found")
        p = STATIC / name
        if not p.is_file():
            return self._error(404, "not found")
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        return self._send(200, p.read_bytes(), ctype)


def make_server(root: Path, port: int = 8765, quiet: bool = False) -> ThreadingHTTPServer:
    api = Api(root)
    httpd = ThreadingHTTPServer((HOST, port), Handler)  # 127.0.0.1 only: never reachable from the network
    real_port = httpd.server_address[1]
    handler = type("BoundHandler", (Handler,), {"api": api, "port": real_port, "quiet": quiet})
    httpd.RequestHandlerClass = handler
    httpd.daemon_threads = True
    return httpd


def serve(root: Path, port: int = 8765, open_browser: bool = True) -> int:
    httpd = make_server(root, port)
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"
    eng = texbuild.find_engine()[0]
    print(f"rdb ui: serving {Path(root).resolve()} at {url}  (TeX engine: {eng or 'none found'}; Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nrdb ui: stopped")
    finally:
        httpd.server_close()
    return 0
