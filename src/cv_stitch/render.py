"""Render the selection into LaTeX (Jinja2 with LaTeX-safe delimiters), compile it, count
pages and trim until the PDF fits the page limit."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Optional

import jinja2

from .env import getenv
from .latex import Raw, escape, escape_rich, escape_url
from .models import ResumeDB, Rules, parse_date
from .select import Selection, drop_lowest, grow_candidate


def make_env(template_dir: Optional[Path] = None) -> jinja2.Environment:
    loader = (jinja2.FileSystemLoader(str(template_dir)) if template_dir
              else jinja2.FileSystemLoader(str(resources.files("cv_stitch").joinpath("templates"))))
    env = jinja2.Environment(
        loader=loader,
        block_start_string="((*", block_end_string="*))",
        variable_start_string="(((", variable_end_string=")))",
        comment_start_string="((#", comment_end_string="#))",
        line_statement_prefix=None, trim_blocks=True, lstrip_blocks=True,
        keep_trailing_newline=True, autoescape=False, undefined=jinja2.StrictUndefined,
        finalize=lambda v: "" if v is None else (escape(v) if isinstance(v, str) else v),
    )
    # join must escape its items too (join output is a plain str and would be escaped again)
    env.filters["join"] = lambda seq, sep="": Raw(escape(sep).join(escape(x) for x in seq))
    return env


def fmt_dates(start: Optional[str], end: Optional[str], display: Optional[str], fmt: str) -> str:
    if display:
        return display

    def one(v):
        if v is None:
            return ""
        if str(v).lower() in ("present", "now", "current", "ongoing"):
            return "Present"
        d = parse_date(v)
        return str(d.year) if re.fullmatch(r"\d{4}", str(v)) else d.strftime(fmt)

    a, b = one(start), one(end)
    if a and b and a != b:
        return f"{a} – {b}"
    return a or b


def bullet_tex(label: Optional[str], text: str, links: dict) -> Raw:
    body = escape_rich(text)
    for anchor, url in (links or {}).items():
        esc = escape(anchor)
        rx = re.compile(r"(?<![A-Za-z0-9])" + re.escape(esc) + r"(?![A-Za-z0-9])")
        link = r"\href{%s}{%s}" % (escape_url(url), esc)
        body = rx.sub(lambda _m: link, body, count=1)
    if label:
        body = r"\textbf{%s:} " % escape_rich(label) + body
    return Raw(body)


def contact_line(db: ResumeDB) -> Raw:
    c = db.contact
    parts = []
    if c.phone:
        parts.append(escape(c.phone))
    if c.email:
        parts.append(r"\href{mailto:%s}{%s}" % (escape_url(c.email), escape(c.email)))
    if c.location:
        parts.append(escape(c.location))
    for ln in c.links:
        parts.append(r"\href{%s}{%s}" % (escape_url(ln.url), escape(ln.label)))
    return Raw(r" \quad\textbar\quad ".join(parts))


def build_context(db: ResumeDB, rules: Rules, sel: Selection) -> dict:
    sections = []
    ordered = sel.ordered(rules)
    for key in rules.sections_order:
        title = rules.section_titles.get(key, key.title())
        if key == "education" and db.education:
            items = [{
                "institution": ed.institution, "degree": ed.degree, "location": ed.location or "",
                "dates": fmt_dates(ed.start, ed.end, ed.dates_display, rules.date_format),
                "details": [Raw(escape_rich(d)) for d in
                            ([("GPA: " + ed.gpa)] if ed.gpa else []) + ed.honors + ed.details],
                "coursework": sel.coursework.get(ed.id, []),
            } for ed in db.education]
            sections.append({"kind": "education", "title": title, "rows": items})
        elif key == "skills" and sel.skills:
            sections.append({"kind": "skills", "title": title, "rows": [
                {"group": g["group"], "names": [i["name"] for i in g["items"]]} for g in sel.skills]})
        elif key == "coursework" and sel.top_coursework:
            sections.append({"kind": "coursework", "title": title, "rows": sel.top_coursework})
        elif key == "awards" and sel.awards:
            amap = {a.id: a for a in db.awards}
            sections.append({"kind": "awards", "title": title, "rows": [{
                "title": amap[i].title, "org": amap[i].org, "description": amap[i].description,
                "dates": amap[i].dates_display or (fmt_dates(amap[i].date, None, None, rules.date_format)
                                                   if amap[i].date else ""),
            } for i in sel.awards]})
        elif key in ordered:
            items = []
            for es, blist in ordered[key]:
                e = es.entry
                items.append({
                    "org": e.org, "role": e.subtitle or e.role or "", "location": e.location or "",
                    "dates": fmt_dates(e.start, e.end, e.dates_display, rules.date_format),
                    "bullets": [bullet_tex(b.label, b.variants[vi].text, b.links) for b, vi in blist],
                })
            sections.append({"kind": "entries", "title": title, "rows": items})
    # Raw-ify numeric layout values
    return {"contact": db.contact, "contact_line": contact_line(db), "sections": sections,
            "font_size": Raw(rules.font_size), "margin": Raw(f"{rules.margin_in:g}"),
            "doc_class": Raw("extarticle" if rules.font_size == "9pt" else "article"),
            "bullet_symbol": Raw({"bullet": r"\textbullet", "circle": r"$\circ$", "dash": "--"}[rules.bullet_style])}


def render_tex(db: ResumeDB, rules: Rules, sel: Selection, template: Optional[Path] = None) -> str:
    if template:
        env = make_env(template.parent)
        tpl = env.get_template(template.name)
    else:
        tpl = make_env().get_template("resume.tex.j2")
    return tpl.render(**build_context(db, rules, sel))


# --------------------------------------------------------------------------- compile

@dataclass
class CompileResult:
    engine: Optional[str]
    ok: bool
    pages: Optional[int] = None
    log_tail: str = ""
    iterations: int = 0
    free_lines: Optional[float] = None
    notes: list[str] = field(default_factory=list)


def find_engine(preferred: str = "auto", tex_bin: Optional[str] = None) -> Optional[tuple[str, str]]:
    if preferred == "none":
        return None
    if tex_bin:
        name = Path(tex_bin).name
        kind = "tectonic" if "tectonic" in name else "latexmk" if "latexmk" in name else "pdflatex"
        return kind, tex_bin
    order = ["latexmk", "pdflatex", "tectonic"] if preferred == "auto" else [preferred]
    env_tect = getenv("TECTONIC")
    for kind in order:
        path = shutil.which(kind)
        if kind == "tectonic" and not path and env_tect and Path(env_tect).exists():
            path = env_tect
        if path:
            return kind, path
    return None


def _run(cmd: list[str], cwd: Path, timeout: int = 180) -> tuple[int, str]:
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def compile_tex(tex_path: Path, engine: tuple[str, str]) -> tuple[bool, str]:
    kind, exe = engine
    cwd, name = tex_path.parent, tex_path.name
    if kind == "latexmk":
        rc, out = _run([exe, "-pdf", "-interaction=nonstopmode", "-halt-on-error", "-no-shell-escape", name], cwd)
    elif kind == "pdflatex":
        rc, out = 0, ""
        for _ in range(2):
            rc, o = _run([exe, "-interaction=nonstopmode", "-halt-on-error", "-no-shell-escape", name], cwd)
            out += o
            if rc:
                break
    else:   # tectonic: shell-escape is off unless -Z shell-escape is given
        rc, out = _run([exe, "--chatter", "minimal", "--keep-logs", name], cwd)
    ok = rc == 0 and tex_path.with_suffix(".pdf").exists()
    log = tex_path.with_suffix(".log")
    if log.exists():
        m = FILL_RE.search(log.read_text("utf-8", errors="replace"))
        if m:
            out += "\n" + m.group(0)
    return ok, out[-3000:]


FILL_RE = re.compile(r"RAFILL ([\d.]+)pt/([\d.]+)pt/([\d.]+)pt/(\d+)")


def free_lines(log: str) -> Optional[float]:
    """Free space on the last page, in text lines, as reported by the template."""
    m = None
    for m in FILL_RE.finditer(log):
        pass
    if not m:
        return None
    total, goal, base = float(m.group(1)), float(m.group(2)), float(m.group(3))
    if goal > 16000:   # \maxdimen: nothing on the page yet
        return None
    return (goal - total) / base


def count_pages(pdf: Path) -> Optional[int]:
    try:
        from pypdf import PdfReader   # optional dependency
        return len(PdfReader(str(pdf)).pages)
    except ImportError:
        pass
    if shutil.which("pdfinfo"):
        rc, out = _run(["pdfinfo", str(pdf)], pdf.parent, 30)
        m = re.search(r"^Pages:\s+(\d+)", out, re.M)
        if m:
            return int(m.group(1))
    data = pdf.read_bytes()
    n = len(re.findall(rb"/Type\s*/Page[^s]", data))
    return n or None


def render_and_fit(db: ResumeDB, rules: Rules, sel: Selection, out_dir: Path,
                   engine: Optional[tuple[str, str]], template: Optional[Path] = None,
                   max_iter: int = 40) -> CompileResult:
    out_dir.mkdir(parents=True, exist_ok=True)
    tex_path = out_dir / "resume.tex"
    pdf_path = out_dir / "resume.pdf"
    if engine is None:
        tex_path.write_text(render_tex(db, rules, sel, template), "utf-8")
        return CompileResult(None, False, notes=["No TeX engine used (none found, or --engine none): "
                                                 "wrote resume.tex only; page fit is an estimate."])
    res = CompileResult(engine[0], False)
    for it in range(1, max_iter + 1):
        tex_path.write_text(render_tex(db, rules, sel, template), "utf-8")
        if pdf_path.exists():
            pdf_path.unlink()
        ok, log = compile_tex(tex_path, engine)
        res.iterations, res.log_tail = it, log
        if not ok:
            res.notes.append("TeX compilation failed; see log tail in report.")
            return res
        res.ok, res.pages = True, count_pages(pdf_path)
        if res.pages is None or res.pages <= rules.page_limit:
            break
        dropped = drop_lowest(sel, rules)
        if dropped is None:
            res.notes.append(f"Still {res.pages} pages but nothing left that may be dropped "
                             "(only must-include/always items remain).")
            return res
        res.notes.append(f"Compiled to {res.pages} pages; dropped bullet {dropped['id']} and recompiled.")
    else:
        res.notes.append("Gave up after max iterations.")
        return res
    if res.pages is None or res.pages < rules.page_limit:
        return res
    # grow: LaTeX reported free space on the last page -> try to add the next best item
    tried: set = set()
    for _ in range(rules.layout.fill_passes):
        free = free_lines(res.log_tail)
        res.free_lines = free
        if free is None or free < 1.0:
            break
        cand = grow_candidate(sel, free, tried)
        if cand is None:
            break
        new_state, key = cand
        tried.add(key)
        old_state = {k: dict(v) for k, v in sel.state.items()}
        sel.state = new_state
        tex_path.write_text(render_tex(db, rules, sel, template), "utf-8")
        ok, log = compile_tex(tex_path, engine)
        res.iterations += 1
        pages = count_pages(pdf_path) if ok else None
        if ok and pages is not None and pages <= rules.page_limit:
            res.log_tail, res.pages = log, pages
            sel.added_after_compile.append({"items": key, "free_lines_before": round(free, 1)})
            res.notes.append(f"{free:.1f} free lines measured; added {key} and recompiled.")
            continue
        # did not fit: revert and stop
        sel.state = old_state
        tex_path.write_text(render_tex(db, rules, sel, template), "utf-8")
        ok, log = compile_tex(tex_path, engine)
        res.iterations += 1
        res.ok, res.log_tail, res.pages = ok, log, count_pages(pdf_path) if ok else None
        res.notes.append(f"Tried adding {key} but it overflowed; reverted.")
        break
    res.free_lines = free_lines(res.log_tail)
    return res
