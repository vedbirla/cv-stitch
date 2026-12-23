#!/usr/bin/env python3
"""cv_stitch.db.core - load, check, render, export and build a resume database (stdlib + PyYAML).

The command line is `rdb <command> --db <path>` (see cv_stitch.db.cli). Commands:

  check                         validate every file and print a report (exit 1 on errors)
  conflicts [--all]             list open conflicts (or all of them)
  resolve <id> <n> [--note T]   choose candidate n (1-based) of conflict <id>; edits the YAML in place
  render [--out RENDERED.md]    write one readable document of everything
  export --adjuster out.yaml [--tags t ...] [--include-bio] [--include-hidden] [--site-variants]
                                write a resume.yaml for the cv-stitch tool
  build-tex --select S.yaml --out x.tex [--pdf] [--compare orig.tex]
                                render a resume from a selection (preset) with templates/resume-base.tex
  presets [--no-pdf]            build every selections/*.yaml into build/ and compare with its original
  migrate [--dry-run]           run migrations/NNNN_*.py newer than meta.yaml schema_version
  ui [--port 8765]              local web app (cv_stitch.db.server)

The database folder's README.md (how to use) and schema.md (file format) describe the data.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import difflib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

from . import texbuild

NON_SECTION_DIRS = {"tools", "templates", "selections", "tests", "build", "sources", "migrations"}
LETTER_STYLE = "letter"          # sections with this style hold cover-letter blocks (LaTeX text), not resume entries
BLOCK_TYPES = ("opening", "why-company", "experience", "closing")
DATE_RE = re.compile(r"^\d{4}(-(0[1-9]|1[0-2])(-(0[1-9]|[12]\d|3[01]))?)?$")
TAG_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]*$")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9.~-]*$")
ENTRY_KEYS = {"id", "title", "org", "role", "location", "start", "end", "dates_display", "tags",
              "bullets", "facts", "links", "notes", "source", "as_of", "inferred", "used_in", "job"}
BULLET_KEYS = {"id", "label", "text", "variants", "tags", "source", "as_of", "used_in", "links",
               "notes", "inferred", "verbatim", "block", "format"}
JOB_KEYS = {"number", "company", "role", "role_forms", "location", "resume", "file", "source", "note"}
VARIANT_KEYS = {"id", "label", "text", "source", "as_of", "used_in", "note", "verbatim", "inferred", "links", "format"}
FACT_KEYS = {"key", "value", "source", "as_of", "note", "inferred", "verbatim"}
LINK_KEYS = {"label", "url", "source", "note"}
CONFLICT_KEYS = {"conflict", "status", "default", "chosen", "resolved_by", "resolved_at", "note", "candidates"}
FORMAT_RE = re.compile(r"^[A-Za-z]+$")
# commands the builder itself prints; they are not bullet formats
STRUCTURAL_COMMANDS = {"resumeItem", "resumeItemPlain", "resumeItemListStart", "resumeItemListEnd", "resumeSubheading",
                       "resumeSubHeadingListStart", "resumeSubHeadingListEnd"}
_DEF_RE = re.compile(
    r"\\(?:newcommand|renewcommand|providecommand)\*?\s*\{?\s*\\([A-Za-z]+)"
    r"|\\(?:NewDocumentCommand|RenewDocumentCommand|ProvideDocumentCommand|DeclareDocumentCommand|"
    r"DeclareRobustCommand)\*?\s*\{?\s*\\([A-Za-z]+)")
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sept", "Oct", "Nov", "Dec"]


# ----------------------------------------------------------------------------- YAML helpers

class Flow(list):
    """A list dumped in flow style: [a, b, c]."""


class _Dumper(yaml.SafeDumper):
    pass


def _flow_rep(dumper, data):
    return dumper.represent_sequence("tag:yaml.org,2002:seq", list(data), flow_style=True)


def _str_rep(dumper, data):
    if "\n" in data:
        return dumper.represent_scalar("tag:yaml.org,2002:str", data, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", data)


_Dumper.add_representer(Flow, _flow_rep)
_Dumper.add_representer(str, _str_rep)


def dump_yaml(obj) -> str:
    return yaml.dump(obj, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=4096,
                     default_flow_style=False, indent=2)


def load_yaml(path: Path):
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


# ----------------------------------------------------------------------------- conflicts

def is_conflict(v) -> bool:
    return isinstance(v, dict) and "conflict" in v and "candidates" in v


def effective(v):
    """Value to use now: the chosen candidate if resolved, else the default candidate."""
    if not is_conflict(v):
        return v
    cands = v.get("candidates") or []
    idx = v.get("chosen") if v.get("status") == "resolved" and v.get("chosen") else v.get("default", 1)
    try:
        return cands[int(idx) - 1]["value"]
    except (IndexError, KeyError, TypeError, ValueError):
        return cands[0]["value"] if cands else None


def walk_conflicts(obj, path=""):
    """Yield (path, conflict) for every conflict mapping anywhere inside obj."""
    if is_conflict(obj):
        yield path, obj
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk_conflicts(v, f"{path}.{k}" if path else str(k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            label = v.get("id") or v.get("key") if isinstance(v, dict) else None
            yield from walk_conflicts(v, f"{path}[{label or i}]")


# ----------------------------------------------------------------------------- loading

class DB:
    def __init__(self, root):
        self.root = Path(root).resolve()
        if not (self.root / "meta.yaml").exists():
            raise SystemExit(f"{self.root}: not a resume database (no meta.yaml). Use --db <folder>.")
        self.meta = load_yaml(self.root / "meta.yaml") or {}
        self.sections: dict[str, list[tuple[Path, dict]]] = {}
        self.load_errors: list[str] = []
        order = list(self.meta.get("section_order") or [])
        dirs = sorted(p.name for p in self.root.iterdir()
                      if p.is_dir() and p.name not in NON_SECTION_DIRS and not p.name.startswith((".", "_")))
        self.unlisted = [d for d in dirs if d not in order]
        for name in [d for d in order if d in dirs] + self.unlisted:
            items = []
            for f in sorted((self.root / name).glob("*.yaml")):
                try:
                    data = load_yaml(f)
                except yaml.YAMLError as e:
                    self.load_errors.append(f"{f.relative_to(self.root)}: YAML syntax error: {e}")
                    continue
                if not isinstance(data, dict):
                    self.load_errors.append(f"{f.relative_to(self.root)}: file is not a mapping")
                    continue
                items.append((f, data))
            items.sort(key=lambda t: (t[1].get("order", 999) if isinstance(t[1].get("order"), int) else 999,
                                      -_sort_date(effective(t[1].get("start"))), t[0].name))
            self.sections[name] = items

    # convenience
    def entries(self):
        for sec, items in self.sections.items():
            for path, e in items:
                yield sec, path, e

    def entry_map(self):
        return {e.get("id"): (sec, e) for sec, _p, e in self.entries()}

    def section_meta(self, sec):
        return (self.meta.get("sections") or {}).get(sec, {}) or {}

    def section_title(self, sec):
        return self.section_meta(sec).get("title") or sec.replace("-", " ").title()

    def tag_vocab(self):
        vocab = set()
        for group in (self.meta.get("tags") or {}).values():
            vocab.update(group or [])
        return vocab

    def section_style(self, sec):
        return self.section_meta(sec).get("style", "entries")

    def is_letter_section(self, sec):
        return self.section_style(sec) == LETTER_STYLE

    def inputs_dir(self):
        """Folder that `source:` file names are relative to. Always resolved against the DB root, so the
        database keeps working when it is cloned or copied anywhere (default: <db>/sources)."""
        d = self.meta.get("inputs_dir")
        if not d:
            return (self.root / "sources") if (self.root / "sources").is_dir() else None
        return (self.root / str(d)).resolve()


def _sort_date(v) -> int:
    if v is None:
        return 0
    s = str(v).strip().lower()
    if s == "present":
        return 99999999
    m = re.match(r"^(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?", s)
    if not m:
        return 0
    return int(m.group(1)) * 10000 + int(m.group(2) or 0) * 100 + int(m.group(3) or 0)


def bullet_index(db: DB):
    """Map bullet id -> (entry, bullet) and variant id -> (entry, bullet, variant)."""
    bullets, variants = {}, {}
    for _sec, _p, e in db.entries():
        for b in e.get("bullets") or []:
            bullets[b.get("id")] = (e, b)
            for v in b.get("variants") or []:
                variants[v.get("id")] = (e, b, v)
    return bullets, variants


# ----------------------------------------------------------------------------- text normalisation
# DB text is plain text; inline math is written \( ... \).  Source .tex files are normalised to the
# same form so a bullet can be checked against the file it claims to come from.

def norm_tex(s: str) -> str:
    s = re.sub(r"(?<!\\)%.*", "", s)                      # comments
    s = re.sub(r"\\href\{[^}]*\}\{([^}]*)\}", r"\1", s)   # \href{url}{text} -> text
    s = re.sub(r"(?<!\\)\$(.+?)(?<!\\)\$", r"\\(\1\\)", s)
    s = s.replace("\\&", "&").replace("\\%", "%").replace("\\#", "#").replace("\\_", "_")
    return norm_ws(s)


def norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", str(s)).strip()


def source_files(source) -> list[str]:
    """'file.tex:L12-14; other.md (section)' -> ['file.tex', 'other.md']"""
    out = []
    for part in (source if isinstance(source, list) else [source]):
        for piece in str(part).split(";"):
            # file names may contain spaces (e.g. "letters/01-x/Acme Data Engineer.tex:L24")
            m = re.match(r"\s*([\w./-](?:[\w./ -]*?[\w./-])??\.(?:tex|md|yaml|pdf))(?=$|[\s:(,])", piece)
            if m:
                out.append(m.group(1))
    return out


_FILE_CACHE: dict[Path, str] = {}


def _file_text(path: Path) -> str:
    if path not in _FILE_CACHE:
        raw = path.read_text(encoding="utf-8", errors="replace")
        if path.suffix == ".tex":
            # keep commented-out lines searchable too (they are the owner's own wording)
            lines = [re.sub(r"^\s*%\s?", "", ln) for ln in raw.splitlines()]
            raw = "\n".join(lines)
            _FILE_CACHE[path] = norm_tex(raw)
        else:
            _FILE_CACHE[path] = norm_ws(raw)
    return _FILE_CACHE[path]


def text_in_sources(text: str, source, inputs: Path, latex: bool = False) -> tuple[bool, str]:
    """True if the text appears (normalised) in at least one of the listed text sources.
    latex=True: the text itself is LaTeX (cover-letter blocks) and is normalised like a .tex source."""
    files = [f for f in source_files(source) if not f.endswith(".pdf")]
    if not files:
        return True, "no text source to check"
    needle = norm_tex(text) if latex else norm_ws(text)
    for f in files:
        p = inputs / f
        if p.exists() and needle in _file_text(p):
            return True, f
    missing = [f for f in files if not (inputs / f).exists()]
    return False, ("missing file(s): " + ", ".join(missing)) if missing else "text not found in " + ", ".join(files)


# ----------------------------------------------------------------------------- check

def defined_commands(tex: str) -> list[str]:
    """Names of the commands a LaTeX file defines (\\newcommand, \\renewcommand, \\providecommand,
    \\NewDocumentCommand, \\DeclareRobustCommand, ...), comments ignored, in file order."""
    code = "\n".join(re.sub(r"(?<!\\)%.*$", "", ln) for ln in tex.splitlines())
    out = []
    for m in _DEF_RE.finditer(code):
        name = m.group(1) or m.group(2)
        if name not in out:
            out.append(name)
    return out


def format_commands(db: DB, template: str = "templates/resume-base.tex") -> list[str]:
    """Commands usable as a bullet `format:` (defined in the database's resume-base.tex, builder commands excluded)."""
    p = db.root / template
    if not p.exists():
        return []
    return [n for n in defined_commands(p.read_text(encoding="utf-8", errors="replace")) if n not in STRUCTURAL_COMMANDS]


def check(db: DB, verify_sources: bool = True) -> tuple[list[str], list[str]]:
    errors, warns = list(db.load_errors), []
    meta = db.meta
    if meta.get("schema_version") != 1:
        warns.append(f"meta.yaml: schema_version is {meta.get('schema_version')!r}; this tool knows version 1")
    for d in db.unlisted:
        warns.append(f"{d}/: folder not in meta.yaml section_order (it is shown last; add it to set its place)")
    vocab = db.tag_vocab()
    seen: dict[str, str] = {}
    inputs = db.inputs_dir() if verify_sources else None
    if inputs is not None and not inputs.exists():
        warns.append(f"meta.yaml inputs_dir {meta.get('inputs_dir')!r} not found; source wording not verified")
        inputs = None

    def claim(ident, where):
        if not isinstance(ident, str) or not ident:
            errors.append(f"{where}: missing id")
            return
        if not ID_RE.match(ident):
            errors.append(f"{where}: id {ident!r} must be lowercase letters, digits, '.', '-', '~'")
        if ident in seen:
            errors.append(f"{where}: duplicate id {ident!r} (also in {seen[ident]})")
        else:
            seen[ident] = where

    def check_tags(tags, where):
        if tags is None:
            return
        if not isinstance(tags, list):
            errors.append(f"{where}: tags must be a list")
            return
        for t in tags:
            if not isinstance(t, str) or not TAG_RE.match(t):
                errors.append(f"{where}: bad tag {t!r} (lowercase, digits, '-', '+', '.')")
            elif t not in vocab:
                errors.append(f"{where}: unknown tag {t!r} - add it to meta.yaml tags.topic (or fix the typo)")

    def check_date(v, where):
        v = effective(v)
        if v is None:
            return
        if isinstance(v, (_dt.date, _dt.datetime)):
            return  # unquoted YYYY-MM-DD: YAML reads it as a date, which is fine
        if not isinstance(v, str):
            errors.append(f"{where}: date {v!r} must be a quoted string 'YYYY', 'YYYY-MM', 'YYYY-MM-DD' or 'present'")
        elif v != "present" and not DATE_RE.match(v):
            errors.append(f"{where}: bad date {v!r}; use YYYY, YYYY-MM, YYYY-MM-DD or present")

    def check_source(obj, where, required=True):
        src = obj.get("source")
        if not src:
            if required:
                errors.append(f"{where}: missing source")
            return
        if inputs is not None:
            for f in source_files(src):
                if not (inputs / f).exists():
                    warns.append(f"{where}: source file {f!r} not found in inputs_dir")

    def check_text(obj, where, src, latex=False):
        text = effective(obj.get("text"))
        if not isinstance(text, str) or not text.strip():
            errors.append(f"{where}: missing text")
            return
        if text.count("\\(") != text.count("\\)"):
            errors.append(f"{where}: unbalanced \\( \\) math")
        if inputs is not None and not is_conflict(obj.get("text")) and obj.get("verbatim") is not False \
                and not obj.get("inferred"):
            ok, why = text_in_sources(text, src, inputs, latex=latex)
            if not ok:
                warns.append(f"{where}: wording not found in its source ({why})")

    try:
        known_formats = set(format_commands(db))
    except OSError:
        known_formats = set()

    def check_format(obj, where, label=None):
        fmt = obj.get("format")
        if fmt is None:
            return
        if not isinstance(fmt, str) or not FORMAT_RE.match(fmt):
            errors.append(f"{where}: format {fmt!r} must be a command name of letters only (A-Z, a-z), e.g. format: resumeItemBold")
            return
        if fmt in STRUCTURAL_COMMANDS:
            errors.append(f"{where}: format {fmt!r} is a structural command the builder prints itself; define your own")
        elif fmt not in known_formats:
            errors.append(f"{where}: format {fmt!r} is not defined in templates/resume-base.tex "
                          "(\\newcommand / \\renewcommand / \\NewDocumentCommand / \\DeclareRobustCommand)")
        if label:
            errors.append(f"{where}: format {fmt!r} cannot be combined with a label (format commands take the text only)")

    def check_conflict(c, where):
        claim(c.get("conflict"), where + " (conflict)")
        extra = set(c) - CONFLICT_KEYS
        if extra:
            errors.append(f"{where}: unknown conflict keys {sorted(extra)}")
        cands = c.get("candidates")
        if not isinstance(cands, list) or len(cands) < 2:
            errors.append(f"{where}: conflict needs >= 2 candidates")
            cands = cands if isinstance(cands, list) else []
        for i, cand in enumerate(cands, 1):
            if not isinstance(cand, dict) or "value" not in cand or not cand.get("source"):
                errors.append(f"{where}: candidate {i} needs value and source")
        st = c.get("status")
        if st not in ("open", "resolved"):
            errors.append(f"{where}: status must be open or resolved, not {st!r}")
        n = len(cands)
        d = c.get("default")
        if not isinstance(d, int) or not 1 <= d <= max(n, 1):
            errors.append(f"{where}: default must be a candidate number 1..{n}")
        if st == "resolved":
            ch = c.get("chosen")
            if not isinstance(ch, int) or not 1 <= ch <= n:
                errors.append(f"{where}: resolved conflict needs chosen = candidate number 1..{n}")
            if not c.get("resolved_by"):
                errors.append(f"{where}: resolved conflict needs resolved_by")
            if not c.get("resolved_at") or not DATE_RE.match(str(c.get("resolved_at"))):
                errors.append(f"{where}: resolved conflict needs resolved_at (YYYY-MM-DD)")
        elif c.get("chosen") is not None:
            warns.append(f"{where}: open conflict has chosen set (ignored until status: resolved)")

    for sec, path, e in db.entries():
        rel = str(path.relative_to(db.root))
        letter = db.is_letter_section(sec)
        claim(e.get("id"), rel)
        job = e.get("job")
        if job is not None:
            if not isinstance(job, dict):
                errors.append(f"{rel}: job must be a mapping (company, role, ...)")
            elif set(job) - JOB_KEYS:
                errors.append(f"{rel}: unknown job fields {sorted(set(job) - JOB_KEYS)} (see schema.md)")
        if e.get("id") and e.get("id") != path.stem:
            errors.append(f"{rel}: id {e.get('id')!r} must equal the file name ({path.stem!r})")
        extra = set(e) - ENTRY_KEYS - {"order"}
        if extra:
            errors.append(f"{rel}: unknown fields {sorted(extra)} (see schema.md)")
        if not effective(e.get("title")):
            errors.append(f"{rel}: missing title")
        check_source(e, rel)
        check_tags(e.get("tags"), rel)
        check_date(e.get("start"), rel + " start")
        check_date(e.get("end"), rel + " end")
        if e.get("as_of"):
            check_date(str(e.get("as_of")), rel + " as_of")
        s, en = effective(e.get("start")), effective(e.get("end"))
        if s and en and _sort_date(s) > _sort_date(en) and str(s)[:7] != str(en)[:7]:
            errors.append(f"{rel}: start {s} is after end {en}")
        for key in ("bullets", "facts", "links", "notes"):
            if e.get(key) is not None and not isinstance(e.get(key), list):
                errors.append(f"{rel}: {key} must be a list")
        for i, f in enumerate(e.get("facts") or []):
            w = f"{rel} facts[{f.get('key', i) if isinstance(f, dict) else i}]"
            if not isinstance(f, dict) or "key" not in f or "value" not in f:
                errors.append(f"{w}: a fact needs key and value")
                continue
            if set(f) - FACT_KEYS:
                errors.append(f"{w}: unknown fields {sorted(set(f) - FACT_KEYS)}")
            if not is_conflict(f.get("value")):
                check_source(f, w)
                # in letter sections, facts (application preferences) must be worded as in their source
                if letter and inputs is not None and f.get("verbatim") is not False and not f.get("inferred") \
                        and isinstance(f.get("value"), str):
                    ok, why = text_in_sources(f["value"], f.get("source"), inputs)
                    if not ok:
                        warns.append(f"{w}: wording not found in its source ({why})")
        for i, ln in enumerate(e.get("links") or []):
            w = f"{rel} links[{i}]"
            if not isinstance(ln, dict) or not ln.get("url"):
                errors.append(f"{w}: a link needs url (and label)")
            elif set(ln) - LINK_KEYS:
                errors.append(f"{w}: unknown fields {sorted(set(ln) - LINK_KEYS)}")
        for b in e.get("bullets") or []:
            bid = b.get("id")
            w = f"{rel} bullet {bid}"
            claim(bid, w)
            if bid and e.get("id") and not str(bid).startswith(e["id"] + "."):
                errors.append(f"{w}: bullet id must start with '{e['id']}.'")
            if set(b) - BULLET_KEYS:
                errors.append(f"{w}: unknown fields {sorted(set(b) - BULLET_KEYS)}")
            check_source(b, w, required=not is_conflict(b.get("text")))
            check_tags(b.get("tags"), w)
            check_text(b, w, b.get("source"), latex=letter)
            check_format(b, w, effective(b.get("label")))
            if b.get("block") is not None and b.get("block") not in BLOCK_TYPES:
                errors.append(f"{w}: block must be one of {', '.join(BLOCK_TYPES)}")
            if letter and b.get("block") is None:
                errors.append(f"{w}: cover-letter blocks need block: ({', '.join(BLOCK_TYPES)})")
            if b.get("links") is not None and not isinstance(b.get("links"), dict):
                errors.append(f"{w}: links must be a mapping 'anchor text: url'")
            for v in b.get("variants") or []:
                vw = f"{rel} variant {v.get('id')}"
                claim(v.get("id"), vw)
                if v.get("id") and bid and not str(v["id"]).startswith(bid + "~"):
                    errors.append(f"{vw}: variant id must start with '{bid}~'")
                if set(v) - VARIANT_KEYS:
                    errors.append(f"{vw}: unknown fields {sorted(set(v) - VARIANT_KEYS)}")
                check_source(v, vw)
                check_text(v, vw, v.get("source"))
                if "format" in v:  # a variant inherits the bullet's label and format unless it sets its own
                    check_format(v, vw, effective(v.get("label", b.get("label"))))
                elif b.get("format") and v.get("label"):
                    errors.append(f"{vw}: label {v.get('label')!r} cannot be combined with the bullet's format {b['format']!r}")
        for cpath, c in walk_conflicts(e):
            check_conflict(c, f"{rel} {cpath}")
            for i, cand in enumerate(c.get("candidates") or [], 1):
                if inputs is not None and isinstance(cand, dict) and isinstance(cand.get("value"), str) \
                        and cpath.endswith(".text") and cand.get("verbatim") is not False \
                        and not str(cand.get("source") or "").startswith("owner "):
                    ok, why = text_in_sources(cand["value"], cand.get("source"), inputs)
                    if not ok:
                        warns.append(f"{rel} {cpath} candidate {i}: wording not found in its source ({why})")
    # selections refer to real ids
    bmap, vmap = bullet_index(db)
    emap = db.entry_map()
    for sp in sorted((db.root / "selections").glob("*.yaml")):
        try:
            sel = load_yaml(sp) or {}
        except yaml.YAMLError as ex:
            errors.append(f"selections/{sp.name}: YAML error {ex}")
            continue
        for sec, items in (sel.get("sections") or {}).items():
            for it in items or []:
                eid = it.get("id") if isinstance(it, dict) else it
                if eid not in emap:
                    errors.append(f"selections/{sp.name}: unknown entry id {eid!r}")
                    continue
                if emap[eid][0] != sec:
                    errors.append(f"selections/{sp.name}: entry {eid!r} is in {emap[eid][0]}/, not {sec}/")
                for bi in (it.get("bullets") or []) if isinstance(it, dict) else []:
                    bid = bi.get("id") if isinstance(bi, dict) else bi
                    if bid not in bmap and bid not in vmap:
                        errors.append(f"selections/{sp.name}: unknown bullet/variant id {bid!r}")
    return errors, warns


def cmd_check(args, db: DB) -> int:
    errors, warns = check(db, verify_sources=not args.no_sources)
    n_entries = sum(len(v) for v in db.sections.values())
    n_b = n_v = 0
    for _s, _p, e in db.entries():
        for b in e.get("bullets") or []:
            n_b += 1
            n_v += len(b.get("variants") or [])
    conf = [c for _s, _p, e in db.entries() for _cp, c in walk_conflicts(e)]
    print(f"resume-db check  ({db.root})")
    print(f"  sections: {len(db.sections)}  entries: {n_entries}  bullets: {n_b}  variants: {n_v}  "
          f"conflicts: {len(conf)} ({sum(1 for c in conf if c.get('status') == 'open')} open)")
    for title, items in (("ERRORS", errors), ("WARNINGS", warns)):
        if items:
            print(f"\n{title} ({len(items)}):")
            for it in items:
                print("  - " + it)
    print("\nOK: no errors." if not errors else f"\nFAILED: {len(errors)} error(s).")
    return 1 if errors else 0


# ----------------------------------------------------------------------------- conflicts / resolve

def all_conflicts(db: DB):
    for sec, path, e in db.entries():
        for cpath, c in walk_conflicts(e):
            yield path, e, cpath, c


def cmd_conflicts(args, db: DB) -> int:
    rows = [r for r in all_conflicts(db) if args.all or r[3].get("status") == "open"]
    print(f"{len(rows)} {'' if args.all else 'open '}conflict(s)\n")
    for path, e, cpath, c in rows:
        print(f"{c['conflict']}  [{c.get('status')}]  {path.relative_to(db.root)}  ->  {cpath}")
        if c.get("note"):
            print(f"    note: {c['note']}")
        for i, cand in enumerate(c.get("candidates") or [], 1):
            mark = []
            if i == c.get("default"):
                mark.append("default")
            if c.get("status") == "resolved" and i == c.get("chosen"):
                mark.append("CHOSEN")
            print(f"    {i}. {json.dumps(cand.get('value'), ensure_ascii=False)}"
                  f"{'  <' + ', '.join(mark) + '>' if mark else ''}")
            print(f"       source: {_src(cand.get('source'))}")
        print()
    if rows:
        print("Resolve one with:  rdb resolve <conflict-id> <candidate-number> --note \"why\"")
    return 0


def resolve_in_file(path: Path, cid: str, chosen: int, note: str | None, by: str, today: str) -> None:
    """Edit the conflict block in place (line edits only, so comments and layout survive)."""
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    start = None
    for i, ln in enumerate(lines):
        m = re.match(r"^(\s*)(- )?conflict:\s*['\"]?" + re.escape(cid) + r"['\"]?\s*(#.*)?$", ln.rstrip("\n"))
        if m:
            start, indent = i, len(m.group(1)) + len(m.group(2) or "")
            break
    if start is None:
        raise SystemExit(f"conflict {cid!r} not found in {path}")
    end = len(lines)
    for j in range(start + 1, len(lines)):
        s = lines[j]
        if not s.strip() or s.lstrip().startswith("#"):
            continue
        ind = len(s) - len(s.lstrip(" "))
        if ind < indent or (ind == indent and s.lstrip().startswith("- ")):
            end = j
            break
    data = yaml.safe_load("".join(lines))
    old_note = None
    for _p, c in walk_conflicts(data):
        if c.get("conflict") == cid:
            old_note = c.get("note")
            if not 1 <= chosen <= len(c.get("candidates") or []):
                raise SystemExit(f"{cid}: candidate number must be 1..{len(c['candidates'])}")
    new_vals = {"status": "resolved", "chosen": str(chosen), "resolved_by": json.dumps(by),
                "resolved_at": json.dumps(today)}
    if note:
        full = f"{old_note} | resolution: {note}" if old_note else f"resolution: {note}"
        new_vals["note"] = json.dumps(full, ensure_ascii=False)
    pad = " " * indent
    done = set()
    for j in range(start + 1, end):
        m = re.match(r"^" + pad + r"(status|chosen|resolved_by|resolved_at|note):(.*)$", lines[j].rstrip("\n"))
        if m and m.group(1) in new_vals:
            lines[j] = f"{pad}{m.group(1)}: {new_vals[m.group(1)]}\n"
            done.add(m.group(1))
    missing = [k for k in new_vals if k not in done]
    lines[start + 1:start + 1] = [f"{pad}{k}: {new_vals[k]}\n" for k in missing]
    text = "".join(lines)
    yaml.safe_load(text)  # still valid YAML?
    path.write_text(text, encoding="utf-8")


def add_candidate_in_file(path: Path, cid: str, value, today: str, who: str = "owner") -> int:
    """Append `{value: <value>, source: owner <date>}` to the candidates of conflict `cid` (line edit; comments
    and layout survive). Returns the new candidate's number. Only block-style `candidates:` lists are supported."""
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    start = indent = None
    for i, ln in enumerate(lines):
        m = re.match(r"^(\s*)(- )?conflict:\s*['\"]?" + re.escape(cid) + r"['\"]?\s*(#.*)?$", ln.rstrip("\n"))
        if m:
            start, indent = i, len(m.group(1)) + len(m.group(2) or "")
            break
    if start is None:
        raise SystemExit(f"conflict {cid!r} not found in {path}")
    cand_line = None
    for j in range(start + 1, len(lines)):
        s = lines[j]
        if not s.strip() or s.lstrip().startswith("#"):
            continue
        ind = len(s) - len(s.lstrip(" "))
        if ind < indent or (ind == indent and s.lstrip().startswith("- ")):
            break
        if ind == indent and re.match(r"candidates:\s*(#.*)?$", s.strip()):
            cand_line = j
            break
    if cand_line is None:
        raise SystemExit(f"{cid}: no block-style 'candidates:' list found; edit the file by hand")
    # the list: items start with "- " at indent >= indent; ends at the first line that is not part of it
    end = cand_line + 1
    last = cand_line
    item_ind = None
    n = 0
    for j in range(cand_line + 1, len(lines)):
        s = lines[j]
        if not s.strip() or s.lstrip().startswith("#"):
            continue
        ind = len(s) - len(s.lstrip(" "))
        if s.lstrip().startswith("- ") and (item_ind is None or ind == item_ind) and ind >= indent:
            item_ind = ind if item_ind is None else item_ind
            n += 1
            last = j
        elif item_ind is not None and ind > item_ind:
            last = j
        else:
            break
    end = last + 1
    pad = " " * (item_ind if item_ind is not None else indent + 2)
    new = f"{pad}- {{value: {json.dumps(value, ensure_ascii=False)}, source: {json.dumps(f'{who} {today}')}}}\n"
    lines[end:end] = [new]
    text = "".join(lines)
    yaml.safe_load(text)
    path.write_text(text, encoding="utf-8")
    return n + 1


def resolve_custom(db: DB, cid: str, value, note: str | None = None, by: str = "owner", today: str | None = None) -> dict:
    """"Write my own": add the owner's value as a new candidate of conflict `cid` and resolve to it.
    The file is checked afterwards; if `check` reports an error that was not there before, the file is restored
    and ValueError is raised."""
    today = today or _dt.date.today().isoformat()
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError("the custom value is empty")
    value = value.strip() if isinstance(value, str) else value
    for path, _e, _cp, c in all_conflicts(db):
        if c.get("conflict") == cid:
            break
    else:
        raise ValueError(f"no conflict with id {cid!r}")
    before_errors = set(check(DB(db.root))[0])
    original = path.read_text(encoding="utf-8")
    try:
        n = add_candidate_in_file(path, cid, value, today)
        resolve_in_file(path, cid, n, note, by, today)
        errors, _w = check(DB(db.root))
    except (SystemExit, yaml.YAMLError) as ex:
        path.write_text(original, encoding="utf-8")
        raise ValueError(str(ex)) from None
    new_errors = [e for e in errors if e not in before_errors]
    if new_errors:
        path.write_text(original, encoding="utf-8")
        raise ValueError("not saved, the value fails `rdb check`: " + "; ".join(new_errors))
    return {"file": str(path.relative_to(db.root)), "id": cid, "chosen": n}


def cmd_resolve(args, db: DB) -> int:
    if getattr(args, "custom", None) is not None:
        if args.candidate is not None:
            print("use either a candidate number or --custom, not both", file=sys.stderr)
            return 2
        try:
            res = resolve_custom(db, args.id, args.custom, args.note, args.by, args.date)
        except ValueError as ex:
            print(f"rdb resolve: {ex}", file=sys.stderr)
            return 1
        print(f"{args.id}: resolved -> candidate {res['chosen']} (your own): {json.dumps(args.custom, ensure_ascii=False)}")
        print(f"edited {res['file']} in place")
        return 0
    if args.candidate is None:
        print("give a candidate number, or --custom \"text\"", file=sys.stderr)
        return 2
    for path, _e, _cp, c in all_conflicts(db):
        if c["conflict"] == args.id:
            resolve_in_file(path, args.id, args.candidate, args.note, args.by,
                            args.date or _dt.date.today().isoformat())
            db2 = DB(db.root)
            for _p, _e2, _cp2, c2 in all_conflicts(db2):
                if c2["conflict"] == args.id:
                    print(f"{args.id}: resolved -> candidate {args.candidate}: "
                          f"{json.dumps(effective(c2), ensure_ascii=False)}")
                    print(f"edited {path.relative_to(db.root)} in place")
            return 0
    print(f"no conflict with id {args.id!r}; run: rdb conflicts --all", file=sys.stderr)
    return 1


# ----------------------------------------------------------------------------- render (RENDERED.md)

def _md(v) -> str:
    return str(v).replace("\n", " ")


def _conflict_md(c) -> list[str]:
    out = [f"  - ⚠ **CONFLICT `{c['conflict']}`** ({c.get('status')}; using candidate "
           f"{c.get('chosen') if c.get('status') == 'resolved' else c.get('default')})"
           + (f" — {_md(c['note'])}" if c.get("note") else "")]
    for i, cand in enumerate(c.get("candidates") or [], 1):
        out.append(f"    {i}. {_md(cand.get('value'))}  _(source: {_md(cand.get('source'))})_")
    return out


def render_md(db: DB) -> str:
    out = ["# Resume database — rendered view", "",
           f"_Generated by `rdb render` on {_dt.date.today().isoformat()}. Do not edit; edit the YAML files._",
           "", "Legend: **bold lead-in**: text · `id` · ↳ variant (other real wording) · ⚠ open conflict "
           "(the default candidate is used until you resolve it) · _inferred_ = not stated by a source.", ""]
    conf = list(all_conflicts(db))
    open_c = [c for _p, _e, _cp, c in conf if c.get("status") == "open"]
    out += [f"**Open conflicts: {len(open_c)}** (run `rdb conflicts`)", ""]
    out.append("## Contents")
    for sec in db.sections:
        out.append(f"- [{db.section_title(sec)}](#{sec}) ({len(db.sections[sec])})")
    out.append("")
    for sec, items in db.sections.items():
        out += [f"<a id=\"{sec}\"></a>", f"## {db.section_title(sec)}  (`{sec}/`)", ""]
        for path, e in items:
            title = effective(e.get("title"))
            out.append(f"### {_md(title)}  `{e.get('id')}`")
            line = " · ".join(_md(x) for x in [effective(e.get("org")) if effective(e.get("org")) != title else None,
                                                effective(e.get("role")), effective(e.get("location")),
                                                effective(e.get("dates_display")) or _dates(e)] if x)
            if line:
                out.append(line + "  ")
            if e.get("tags"):
                out.append("tags: " + ", ".join(e["tags"]) + "  ")
            out.append(f"file: `{path.relative_to(db.root)}` · source: {_md(_src(e.get('source')))}"
                       + (f" · as of {e['as_of']}" if e.get("as_of") else "") + "  ")
            if e.get("inferred"):
                out.append(f"_inferred fields: {e['inferred']}_  ")
            for k in ("title", "org", "role", "location", "start", "end", "dates_display"):
                if is_conflict(e.get(k)):
                    out += _conflict_md(e[k])
            out.append("")
            for b in e.get("bullets") or []:
                txt = effective(b.get("text"))
                lab = f"**{_md(b['label'])}**: " if b.get("label") else ""
                flags = []
                if b.get("tags"):
                    flags.append(", ".join(b["tags"]))
                if b.get("inferred"):
                    flags.append("_inferred_")
                if b.get("verbatim") is False:
                    flags.append("_not verbatim_")
                out.append(f"- {lab}{_md(txt)}  `{b.get('id')}`" + (f" [{'; '.join(flags)}]" if flags else ""))
                if is_conflict(b.get("text")):
                    out += _conflict_md(b["text"])
                for anchor, url in (b.get("links") or {}).items():
                    if is_conflict(url):
                        out.append(f"  - link “{anchor}”: {_md(effective(url))}")
                        out += _conflict_md(url)
                    else:
                        out.append(f"  - link “{anchor}”: {url}")
                for v in b.get("variants") or []:
                    vl = f"**{_md(v['label'])}**: " if v.get("label") else ""
                    used = f" — used in: {', '.join(v['used_in'])}" if v.get("used_in") else ""
                    nb = " _(not verbatim)_" if v.get("verbatim") is False else ""
                    out.append(f"  - ↳ {vl}{_md(v.get('text'))}  `{v.get('id')}`{nb}{used}")
            if e.get("facts"):
                out.append("")
                out.append("Facts:")
                for f in e["facts"]:
                    out.append(f"- {f.get('key')}: {_md(effective(f.get('value')))}  _(source: {_md(_src(f.get('source')))})_")
                    if is_conflict(f.get("value")):
                        out += _conflict_md(f["value"])
            if e.get("links"):
                out.append("")
                out.append("Links: " + " · ".join(f"[{ln.get('label') or ln['url']}]({ln['url']})" for ln in e["links"]))
            if e.get("notes"):
                out.append("")
                out.append("Notes:")
                for n in e["notes"]:
                    out.append(f"- {_md(n)}")
            out.append("")
    return "\n".join(out) + "\n"


def _src(s):
    return "; ".join(s) if isinstance(s, list) else s


def _fmt_date(v) -> str:
    if v is None:
        return ""
    s = str(v)
    if s == "present":
        return "Present"
    m = re.match(r"^(\d{4})(?:-(\d{2}))?", s)
    if not m:
        return s
    return f"{MONTHS[int(m.group(2)) - 1]} {m.group(1)}" if m.group(2) else m.group(1)


def _dates(e) -> str:
    s, en = _fmt_date(effective(e.get("start"))), _fmt_date(effective(e.get("end")))
    if s and en and s != en:
        return f"{s} -- {en}"
    return s or en


def cmd_render(args, db: DB) -> int:
    out = Path(args.out) if args.out else db.root / "RENDERED.md"
    out.write_text(render_md(db), encoding="utf-8")
    print(f"wrote {out}")
    return 0


# ----------------------------------------------------------------------------- export (adjuster)

def split_items(text: str) -> list[str]:
    """'A, B (c, d), E' -> ['A', 'B (c, d)', 'E']  (commas inside brackets do not split)."""
    items, depth, cur = [], 0, ""
    for ch in text:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if ch == "," and depth == 0:
            items.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        items.append(cur.strip())
    return items


def _adj_date(v):
    v = effective(v)
    if v is None:
        return None
    s = v.isoformat() if isinstance(v, (_dt.date, _dt.datetime)) else str(v)
    return s if s == "present" else s[:7]


def _keep(tags, include_bio, include_hidden, include_review=False) -> bool:
    tags = set(tags or [])
    if "hidden" in tags and not include_hidden:
        return False
    if "needs-review" in tags and not include_review:
        return False
    if "bio" in tags and not include_bio:
        return False
    return True


def export_adjuster(db: DB, tags=None, include_bio=False, include_hidden=False, site_variants=False,
                    include_review=False) -> dict:
    def keep(t):
        return _keep(t, include_bio, include_hidden, include_review)

    emap = (db.meta.get("export") or {}).get("adjuster_sections") or {
        "research": "research", "projects": "projects", "leadership": "leadership", "work": "experience"}
    want = set(tags or [])
    out = {"contact": {}, "education": [], "experience": [], "research": [], "projects": [],
           "leadership": [], "skills": [], "awards": []}
    for sec, _p, e in db.entries():
        if not keep(e.get("tags")):
            continue
        if sec == "contact":
            facts = {f["key"]: effective(f["value"]) for f in e.get("facts") or []}
            c = {"name": facts.get("name") or effective(e.get("title"))}
            for k in ("email", "phone", "location"):
                if facts.get(k):
                    c[k] = str(facts[k])
            c["links"] = [{"label": ln.get("label") or ln["url"], "url": ln["url"]} for ln in e.get("links") or []]
            out["contact"] = c
        elif sec == "education":
            bl = [b for b in e.get("bullets") or [] if keep(b.get("tags"))]
            course = [b for b in bl if (b.get("label") or "").lower().endswith("coursework")]
            ed = {"id": e["id"], "institution": effective(e["title"]), "degree": effective(e.get("role")) or ""}
            for k in ("location", "dates_display"):
                if effective(e.get(k)):
                    ed[k] = str(effective(e.get(k)))
            for k in ("start", "end"):
                if effective(e.get(k)):
                    ed[k] = _adj_date(e.get(k))
            ed["details"] = [effective(b["text"]) for b in bl if b not in course]
            ed["coursework"] = split_items(effective(course[0]["text"])) if course else []
            out["education"].append(ed)
        elif sec == "skills":
            for b in e.get("bullets") or []:
                if keep(b.get("tags")):
                    out["skills"].append({"group": b.get("label") or effective(e["title"]),
                                          "items": split_items(effective(b["text"]))})
        elif sec == "awards":
            a = {"id": e["id"], "title": effective(e["title"])}
            if effective(e.get("org")):
                a["org"] = effective(e["org"])
            if effective(e.get("start")):
                a["date"] = _adj_date(e.get("start"))
            if e.get("tags"):
                a["tags"] = list(e["tags"])
            out["awards"].append(a)
        elif sec in emap:
            if want and not (want & set(e.get("tags") or [])):
                continue
            en = {"id": e["id"], "org": effective(e["title"])}
            for k in ("role", "location", "dates_display"):
                if effective(e.get(k)):
                    en[k] = str(effective(e.get(k)))
            for k in ("start", "end"):
                if effective(e.get(k)):
                    en[k] = _adj_date(e.get(k))
            ext = [ln["url"] for ln in e.get("links") or [] if str(ln.get("url", "")).startswith("http")
                   and not str(ln.get("label", "")).startswith(("site:", "poster", "slides", "report"))]
            if ext:
                en["link"] = ext[0]
            en["tags"] = list(e.get("tags") or [])
            en["bullets"] = []
            for b in e.get("bullets") or []:
                if not keep(b.get("tags")) or (b.get("verbatim") is False and not site_variants):
                    continue
                ob = {"id": b["id"]}
                if b.get("label"):
                    ob["label"] = b["label"]
                ob["text"] = effective(b["text"])
                ob["variants"] = [v["text"] for v in b.get("variants") or []
                                  if (site_variants or v.get("verbatim") is not False)
                                  and v["text"] != ob["text"] and (v.get("label") or b.get("label")) == b.get("label")]
                ob["tags"] = list(b.get("tags") or [])
                links = {k: effective(v) for k, v in (b.get("links") or {}).items()}
                if links:
                    ob["links"] = links
                en["bullets"].append(ob)
            out[emap[sec]].append(en)
    return out


def cmd_export(args, db: DB) -> int:
    if not args.adjuster:
        print("export: give --adjuster out.yaml", file=sys.stderr)
        return 2
    data = export_adjuster(db, args.tags, args.include_bio, args.include_hidden, args.site_variants,
                           args.include_review)
    head = ("# Generated by rdb export --adjuster on "
            f"{_dt.date.today().isoformat()}. Do not edit: edit resume-db and re-export.\n"
            "# Open conflicts use their default candidate.\n")
    Path(args.adjuster).write_text(head + dump_yaml(data), encoding="utf-8")
    n = sum(len(data[k]) for k in ("experience", "research", "projects", "leadership"))
    print(f"wrote {args.adjuster}: {n} entries, {len(data['skills'])} skill groups, "
          f"{len(data['education'])} education, {len(data['awards'])} awards")
    return 0


# ----------------------------------------------------------------------------- build-tex

_ESC = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
        "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
        "’": "'", "‘": "`", "“": "``", "”": "''", "–": "--", "—": "---", "±": r"$\pm$", "×": r"$\times$",
        "→": r"$\rightarrow$", "≈": r"$\approx$", "μ": r"$\mu$", "η": r"$\eta$", "−": r"$-$",
        "⁴": r"$^4$", "⁻": r"$^-$", "²": r"$^2$", "°": r"\textdegree{}"}
_ESC_RE = re.compile("|".join(re.escape(k) for k in sorted(_ESC, key=len, reverse=True)))


def tex_escape(text: str) -> str:
    """Escape plain text for LaTeX; keep \\( ... \\) math, written out as $...$ like the owner's files."""
    out, pos = [], 0
    for m in re.finditer(r"\\\((.*?)\\\)", text, re.S):
        out.append(_ESC_RE.sub(lambda x: _ESC[x.group(0)], text[pos:m.start()]))
        out.append("$" + m.group(1) + "$")
        pos = m.end()
    out.append(_ESC_RE.sub(lambda x: _ESC[x.group(0)], text[pos:]))
    return "".join(out)


def tex_text_with_links(text: str, links: dict) -> str:
    s = tex_escape(text)
    for anchor, url in (links or {}).items():
        url = effective(url)
        a = tex_escape(anchor)
        href = r"\href{" + url.replace("%", r"\%").replace("#", r"\#") + "}{" + a + "}"
        # first whole-word occurrence of the anchor text becomes the link
        s = re.sub(r"(?<![A-Za-z0-9])" + re.escape(a) + r"(?![A-Za-z0-9])", lambda _m: href, s, count=1)
    return s


def _resolve_bullet(item, bmap, vmap):
    """selection item -> (label, text, links, inline, format)"""
    inline = False
    if isinstance(item, dict):
        inline = bool(item.get("inline"))
        item = item["id"]
    if item in vmap:
        _e, b, v = vmap[item]
        return (v.get("label", b.get("label")), v["text"], v.get("links", b.get("links")), inline,
                v.get("format", b.get("format")))
    if item in bmap:
        _e, b = bmap[item]
        return b.get("label"), effective(b["text"]), b.get("links"), inline, b.get("format")
    raise SystemExit(f"selection: unknown bullet/variant id {item!r}")


def _format_item(fmt: str, label, text: str, links) -> str:
    """\\<fmt>{<escaped text>}: a bullet with a `format:` is printed with that command instead of \\resumeItemPlain.
    Rule: format commands take ONE argument (the text); a label cannot be combined with a format."""
    if not FORMAT_RE.match(str(fmt)):
        raise SystemExit(f"bullet format {fmt!r} is not a valid command name (letters only)")
    if label:
        raise SystemExit(f"bullet with label {label!r} also has format {fmt!r}; a format command takes the text only. "
                         "Remove the label or the format (rdb check reports this).")
    return "\\" + fmt + "{" + tex_text_with_links(text, links) + "}"


def build_tex(db: DB, sel: dict) -> str:
    bmap, vmap = bullet_index(db)
    emap = db.entry_map()
    template = (db.root / (sel.get("template") or "templates/resume-base.tex")).read_text(encoding="utf-8")
    contact = next((e for _s, _p, e in db.entries() if _s == "contact"), {})
    facts = {f["key"]: effective(f["value"]) for f in contact.get("facts") or []}
    links = {(ln.get("label") or "").lower(): ln for ln in contact.get("links") or []}
    copt = sel.get("contact") or {}
    phone_line = (r"\raisebox{-0.1\height}\faPhone\ " + tex_escape(str(facts.get("phone"))) + " ~"
                  if copt.get("phone", True) and facts.get("phone") else r"\raisebox{-0.1\height}~")
    li = next((ln for k, ln in links.items() if "linkedin" in k), {"url": "", "label": ""})
    web = next((ln for k, ln in links.items() if "github.io" in k or "website" in k), None) or \
        next((ln for k, ln in links.items() if "linkedin" not in k), {"url": "", "label": ""})  # else any other link
    body = []
    titles = sel.get("titles") or {}
    order = list(db.sections.keys())
    secs = sel.get("sections") or {}
    for sec in sorted(secs, key=lambda s: order.index(s) if s in order else 999):
        if db.is_letter_section(sec):
            continue  # cover-letter blocks are built by letters.build_letter, never printed on a resume
        items = secs[sec] or []
        if not items:
            continue  # an empty section would be an empty LaTeX list (an error)
        style = db.section_meta(sec).get("style", "entries")
        title = titles.get(sec) or db.section_title(sec)
        body.append(f"%-----------{title.upper()}-----------------")
        body.append(r"\section{" + tex_escape(title) + "}")
        body.append(r"  \resumeSubHeadingListStart")
        if style == "lines":
            lines: list[list[tuple]] = []
            for it in items:
                eid = it["id"] if isinstance(it, dict) else it
                e = emap[eid][1]
                blist = it.get("bullets") if isinstance(it, dict) and it.get("bullets") is not None else \
                    [b["id"] for b in e.get("bullets") or [] if "hidden" not in (b.get("tags") or [])]
                for bi in blist:
                    lab, txt, lk, inline, fmt = _resolve_bullet(bi, bmap, vmap)
                    if inline and lines:
                        lines[-1].append((lab, txt, lk, fmt))
                    else:
                        lines.append([(lab, txt, lk, fmt)])
            for parts in lines:
                if len(parts) == 1:
                    lab, txt, lk, fmt = parts[0]
                    if fmt:
                        body.append("   " + _format_item(fmt, lab, txt, lk))
                    elif lab:
                        body.append(r"   \resumeItem{" + tex_escape(lab) + "}{" + tex_text_with_links(txt, lk) + "}")
                    else:
                        body.append(r"   \resumeItemPlain{" + tex_text_with_links(txt, lk) + "}")
                else:
                    joined = r" \quad ".join(
                        (r"\textbf{" + tex_escape(lab) + "}: " if lab else "") + tex_text_with_links(txt, lk)
                        for lab, txt, lk, _fmt in parts)  # inline groups ignore format
                    body.append(r"   \item\small{" + joined + "}")
        else:
            for it in items:
                eid = it["id"] if isinstance(it, dict) else it
                e = emap[eid][1]
                dates = effective(e.get("dates_display")) or _dates(e)
                body.append(r"    \resumeSubheading")
                body.append("      {" + tex_escape(effective(e["title"])) + "}{" + tex_escape(effective(e.get("location")) or "") + "}")
                body.append("      {" + tex_escape(effective(e.get("role")) or "") + "}{" + tex_escape(dates or "") + "}")
                blist = it.get("bullets") if isinstance(it, dict) and it.get("bullets") is not None else \
                    [b["id"] for b in e.get("bullets") or [] if not {"hidden", "bio"} & set(b.get("tags") or [])]
                if blist:
                    body.append(r"      \resumeItemListStart")
                    for bi in blist:
                        lab, txt, lk, _inl, fmt = _resolve_bullet(bi, bmap, vmap)
                        if fmt:
                            body.append("        " + _format_item(fmt, lab, txt, lk))
                        elif lab:
                            body.append(r"        \resumeItem{" + tex_escape(lab) + "}")
                            body.append("          {" + tex_text_with_links(txt, lk) + "}")
                        else:
                            body.append(r"        \resumeItemPlain{" + tex_text_with_links(txt, lk) + "}")
                    body.append(r"      \resumeItemListEnd")
        body.append(r"  \resumeSubHeadingListEnd")
        body.append("")
    fill = {"<<NAME>>": tex_escape(str(facts.get("name") or effective(contact.get("title")) or "")),
            "<<PHONE_LINE>>": phone_line, "<<EMAIL>>": str(facts.get("email") or ""),
            "<<LINKEDIN_URL>>": li["url"], "<<LINKEDIN_LABEL>>": tex_escape(li.get("label") or ""),
            "<<WEBSITE_URL>>": web["url"], "<<WEBSITE_LABEL>>": tex_escape(web.get("label") or ""),
            "<<BODY>>": "\n".join(body)}
    out = template
    for k, v in fill.items():
        out = out.replace(k, v)
    return out


def tex_body_tokens(tex: str) -> list[str]:
    m = re.search(r"\\begin\{document\}(.*)\\end\{document\}", tex, re.S)
    body = m.group(1) if m else tex
    body = "\n".join(re.sub(r"(?<!\\)%.*", "", ln) for ln in body.splitlines())
    body = re.sub(r"\s*([{}])\s*", r"\1", body)
    return re.findall(r"\\[A-Za-z]+|[{}]|[^\s{}\\]+|\\.", body)


def compare_tex(a: str, b: str) -> list[str]:
    ta, tb = tex_body_tokens(a), tex_body_tokens(b)
    if ta == tb:
        return []
    diffs = []
    sm = difflib.SequenceMatcher(a=ta, b=tb, autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op != "equal":
            diffs.append(f"{op}: original «{' '.join(ta[i1:i2])[:200]}» -> built «{' '.join(tb[j1:j2])[:200]}»")
    return diffs


def compile_pdf(tex_path: Path, engine: str | None = None) -> dict:
    """Compile with pdflatex (or tectonic if pdflatex is missing). See texbuild.compile_tex."""
    return texbuild.compile_tex(Path(tex_path), engine=engine)


def cmd_build_tex(args, db: DB) -> int:
    sel = load_yaml(Path(args.select)) or {}
    tex = build_tex(db, sel)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(tex, encoding="utf-8")
    print(f"wrote {out}")
    rc = 0
    if args.compare:
        diffs = compare_tex(Path(args.compare).read_text(encoding="utf-8"), tex)
        print("compare: identical body (ignoring whitespace/comments)" if not diffs else
              f"compare: {len(diffs)} difference(s):\n  " + "\n  ".join(diffs))
    if args.pdf:
        res = compile_pdf(out.resolve())
        print(f"{res.get('engine') or 'tex'}: {'ok' if res['ok'] else 'FAILED'}  pages={res.get('pages')}  "
              f"overfull={res.get('overfull')}  last-page fill={_pct(res.get('fill'))}")
        if not res["ok"]:
            print(res.get("error", ""))
            rc = 1
    return rc


def _pct(x) -> str:
    return "?" if x is None else f"{round(100 * x)}%"


def _pdftotext(pdf: Path) -> list[str]:
    if not shutil.which("pdftotext"):
        return []
    r = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True, text=True)
    return [norm_ws(x) for x in r.stdout.splitlines() if x.strip()]


def cmd_presets(args, db: DB) -> int:
    build = db.root / "build"
    build.mkdir(exist_ok=True)
    inputs = db.inputs_dir()
    report = ["# Preset build report", "", f"_Generated by `rdb presets` on {_dt.date.today().isoformat()}._", "",
              "| preset | original | .tex body vs original | pages (built) | pages (original) | overfull boxes (built) | PDF text lines differing |",
              "|---|---|---|---|---|---|---|"]
    details, rc = [], 0
    for sp in sorted((db.root / "selections").glob("*.yaml")):
        sel = load_yaml(sp) or {}
        name = sp.stem
        tex = build_tex(db, sel)
        out = build / f"{name}.tex"
        out.write_text(tex, encoding="utf-8")
        orig = (inputs / sel["based_on"]) if inputs and sel.get("based_on") else None
        diffs = compare_tex(orig.read_text(encoding="utf-8"), tex) if orig and orig.exists() else None
        res = {"pages": None, "overfull": None, "ok": True}
        ores = {"pages": None}
        txtdiff = "-"
        if not args.no_pdf:
            res = compile_pdf(out)
            if orig and orig.exists():
                odir = build / "originals"
                odir.mkdir(exist_ok=True)
                otex = odir / f"{name}.tex"
                otex.write_text(orig.read_text(encoding="utf-8"), encoding="utf-8")
                ores = compile_pdf(otex)
                if res.get("ok") and ores.get("ok"):
                    a, b = _pdftotext(Path(ores["pdf"])), _pdftotext(Path(res["pdf"]))
                    d = [x for x in difflib.unified_diff(a, b, lineterm="", n=0) if x[:1] in "+-" and x[:3] not in ("+++", "---")]
                    txtdiff = str(len(d))
                    if d:
                        details.append(f"### {name}: PDF text differences\n```\n" + "\n".join(d[:40]) + "\n```")
            if not res.get("ok"):
                rc = 1
                details.append(f"### {name}: pdflatex FAILED\n```\n{res.get('error', '')}\n```")
        status = "n/a" if diffs is None else ("identical" if not diffs else f"{len(diffs)} difference(s)")
        if diffs:
            details.append(f"### {name}: .tex differences (token level)\n" + "\n".join(f"- {d}" for d in diffs))
        report.append(f"| {name} | {sel.get('based_on', '-')} | {status} | {res.get('pages')} | {ores.get('pages')} | "
                      f"{res.get('overfull')} | {txtdiff} |")
        print(f"{name:10s} tex:{status:18s} pages:{res.get('pages')} (orig {ores.get('pages')}) overfull:{res.get('overfull')} pdf-text-diff:{txtdiff}")
    report += ["", "Body comparison ignores whitespace and LaTeX comments. PDF text is compared line by line "
               "(pdftotext -layout).", ""] + details
    (build / "PRESETS-REPORT.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    print(f"wrote {build / 'PRESETS-REPORT.md'}")
    return rc


# ----------------------------------------------------------------------------- migrate

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def cmd_migrate(args, db: DB) -> int:
    """Run format migrations: cv_stitch/db/migrations/NNNN_*.py (shipped with the code) and, if present,
    <db>/migrations/NNNN_*.py (one-off scripts kept with the data)."""
    cur = int(db.meta.get("schema_version") or 1)
    scripts = sorted({p.name: p for d in (MIGRATIONS_DIR, db.root / "migrations") if d.is_dir()
                      for p in d.glob("[0-9][0-9][0-9][0-9]_*.py")}.values(), key=lambda p: p.name)
    todo = [p for p in scripts if int(p.name[:4]) > cur]
    if not todo:
        print(f"schema_version {cur}: nothing to migrate")
        return 0
    for p in todo:
        print(f"{'would run' if args.dry_run else 'running'} {p.name}")
        if args.dry_run:
            continue
        spec = importlib.util.spec_from_file_location(p.stem, p)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.migrate(db.root)
        meta_path = db.root / "meta.yaml"
        txt = meta_path.read_text(encoding="utf-8")
        txt = re.sub(r"(?m)^schema_version:\s*\d+", f"schema_version: {int(p.name[:4])}", txt)
        meta_path.write_text(txt, encoding="utf-8")
    print("done; now run: rdb check")
    return 0


# ----------------------------------------------------------------------------- main


# ----------------------------------------------------------------------------- init (new database skeleton)

_INIT_SOURCE = """\
# Alex Rivera - example CV text (fictional; delete this file when you add your own sources)
Alex Rivera
alex.rivera@example.com, +1 (555) 010-0199
linkedin.com/in/alex-rivera, alex-rivera.example.org

Example University, Springfield, ST. B.S. Computer Science. Expected May 2027.
Relevant coursework: Algorithms, Databases, Statistics

Acme Labs, Springfield, ST. Software Intern. June 2026 -- Aug 2026.
Built a Python tool that checks sensor logs and cut manual review time from 3 hours to 20 minutes.
Wrote unit tests for the data pipeline and fixed 12 reported bugs.
"""

_INIT_FILES = {
    "meta.yaml": """\
# meta.yaml - database settings (see docs/DATABASE.md in the cv-stitch repo)
schema_version: 1
inputs_dir: sources          # where the files named in `source:` live, relative to this folder
section_order: [contact, education, experience]
sections:
  contact:    {title: Contact}
  education:  {title: Education, style: entries}
  experience: {title: Experience, style: entries}
tags:
  job: [software, data]                  # kinds of job you apply for
  special: [bio, hidden, needs-review]   # these three change tool behaviour; keep them
  topic: [python, testing]               # free topics; add your own here (check rejects unlisted tags)
export:
  adjuster_sections: {experience: experience}
""",
    "contact/contact.yaml": """\
# contact/contact.yaml - header of the resume (the example person is fictional: replace it)
id: contact
title: Alex Rivera
tags: []
source: alex-rivera-cv.md:L2
bullets: []
facts:
- key: name
  value: Alex Rivera
  source: alex-rivera-cv.md:L2
- key: email
  value: alex.rivera@example.com
  source: alex-rivera-cv.md:L3
- key: phone
  value: +1 (555) 010-0199
  source: alex-rivera-cv.md:L3
links:
- label: linkedin.com/in/alex-rivera
  url: https://linkedin.com/in/alex-rivera/
  source: alex-rivera-cv.md:L4
- label: alex-rivera.example.org
  url: https://alex-rivera.example.org
  source: alex-rivera-cv.md:L4
""",
    "education/example-university.yaml": """\
# education/example-university.yaml
id: example-university
title: Example University
role: B.S. Computer Science
location: Springfield, ST
start: '2023-09'
end: '2027-05'
dates_display: Expected May 2027
tags: []
source: alex-rivera-cv.md:L6
bullets:
- id: example-university.coursework
  label: Relevant Coursework
  text: Algorithms, Databases, Statistics
  source: alex-rivera-cv.md:L7
""",
    "experience/acme-labs.yaml": """\
# experience/acme-labs.yaml
id: acme-labs
title: Acme Labs
org: Acme Labs
role: Software Intern
location: Springfield, ST
start: '2026-06'
end: '2026-08'
dates_display: June 2026 -- Aug 2026
tags: [software, python]
source: alex-rivera-cv.md:L9
bullets:
- id: acme-labs.log-checker
  text: Built a Python tool that checks sensor logs and cut manual review time from 3 hours to 20 minutes.
  source: alex-rivera-cv.md:L10
  tags: [python]
- id: acme-labs.tests
  text: Wrote unit tests for the data pipeline and fixed 12 reported bugs.
  source: alex-rivera-cv.md:L11
  tags: [testing]
  # format: resumeItemEmph      # optional: print this bullet with a command from templates/resume-base.tex
""",
    "selections/default.yaml": """\
# selections/default.yaml - a preset: which entries and bullets one resume prints.
name: default
description: Everything in the example database
contact:
  phone: true
sections:
  education:
  - id: example-university
  experience:
  - id: acme-labs
""",
    "sources/README.md": """\
# sources/

Put the original documents here: your CV or resume as .tex or text, text copied from your website or LinkedIn,
project write-ups. Every `source:` line in the database names a file in this folder (`file.tex:L12-14`), and
`rdb check` confirms each bullet's wording really appears in that file.
PDFs cannot be searched: save their text as .md/.txt (or keep the .pdf and expect "no text source" for it).
`alex-rivera-cv.md` is the example's source; delete it together with the example entries.
""",
    ".gitignore": "build/\n",
}


def init_db(target) -> list[str]:
    """Write a minimal valid database skeleton into `target` (must be missing or empty). Returns the files written."""
    root = Path(target)
    if root.exists() and any(root.iterdir()):
        raise SystemExit(f"{root}: not empty; `rdb init` only writes into a new or empty folder")
    tpl = Path(__file__).resolve().parent / "templates"
    files = dict(_INIT_FILES)
    files["sources/alex-rivera-cv.md"] = _INIT_SOURCE
    files["templates/resume-base.tex"] = (tpl / "resume-base.tex").read_text(encoding="utf-8")
    files["templates/cover-letter-base.tex"] = (tpl / "cover-letter-base.tex").read_text(encoding="utf-8")
    for rel, text in files.items():
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    return sorted(files)


def cmd_init(args) -> int:
    written = init_db(args.dir)
    root = Path(args.dir)
    print(f"created a database skeleton in {root} ({len(written)} files)")
    errors, warns = check(DB(root))
    print(f"rdb check: {len(errors)} error(s), {len(warns)} warning(s)")
    print(f"next: cd {root} && rdb check && rdb ui   (then see docs/BUILD-YOUR-DB.md)")
    return 1 if errors else 0
