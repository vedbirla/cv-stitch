"""Compile a .tex file to PDF and measure it (page count, how full the last page is, PNG previews).

Engine order: pdflatex (TeX Live / MiKTeX / MacTeX), then tectonic. Override with the environment variable
RDB_TEX_ENGINE = pdflatex | tectonic | none, or RDB_TECTONIC=/path/to/tectonic.
Only stdlib; pdftoppm / pdfinfo (poppler) are used when present.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

ENGINES = ("pdflatex", "tectonic")
# Printed by TeX at \end{document}: height used on the last page and the usable page height.
_MEASURE = r"\AtEndDocument{\par\typeout{RDBFILL=\the\pagetotal/\the\pagegoal}}"


def find_engine(prefer: str | None = None) -> tuple[str | None, str | None]:
    """-> (engine name, binary path) or (None, None) when no TeX engine is installed."""
    prefer = prefer or os.environ.get("RDB_TEX_ENGINE") or "auto"
    if prefer == "none":
        return None, None
    order = [prefer] if prefer in ENGINES else list(ENGINES)
    for name in order:
        path = os.environ.get("RDB_TECTONIC") if name == "tectonic" and os.environ.get("RDB_TECTONIC") else None
        path = path or shutil.which(name)
        if path:
            return name, path
    return None, None


def _pt(s: str) -> float:
    return float(s.replace("pt", "")) if s else 0.0


def compile_tex(tex_path: Path, engine: str | None = None, timeout: int = 180) -> dict:
    """Compile tex_path in its own folder. Returns
    {ok, engine, pdf, pages, fill (0..1 of the last page, or None), overfull, error}."""
    tex_path = Path(tex_path).resolve()
    name, binary = find_engine(engine)
    if not name:
        return {"ok": False, "engine": None, "error": "no TeX engine found (install TeX Live/MiKTeX/MacTeX "
                "for pdflatex, or tectonic)", "pages": None, "fill": None, "overfull": None}
    pdf = tex_path.with_suffix(".pdf")
    if pdf.exists():
        pdf.unlink()
    try:
        if name == "pdflatex":
            cmd = [binary, "-interaction=nonstopmode", "-halt-on-error", f"-jobname={tex_path.stem}",
                   _MEASURE + r"\input{" + tex_path.name + "}"]
            r = None
            for _ in range(2):  # twice, like the original tool (references, hyperref)
                r = subprocess.run(cmd, cwd=tex_path.parent, capture_output=True, text=True, timeout=timeout,
                                   stdin=subprocess.DEVNULL)
                if r.returncode != 0:
                    break
        else:
            # tectonic is XeTeX-based: pdfTeX-only lines in a template would stop it. Compile a patched copy.
            src = tex_path.read_text(encoding="utf-8")
            src = src.replace(r"\pdfgentounicode=1", r"\ifdefined\pdfgentounicode\pdfgentounicode=1\fi")
            src = src.replace(r"\usepackage[pdftex]{hyperref}", r"\usepackage{hyperref}")
            tmp = tex_path.with_name(tex_path.stem + "-tectonic.tex")
            tmp.write_text(src, encoding="utf-8")
            r = subprocess.run([binary, "--keep-logs", "--chatter", "minimal", tmp.name],
                               cwd=tex_path.parent, capture_output=True, text=True, timeout=timeout,
                               stdin=subprocess.DEVNULL)
            for suf in (".pdf", ".log"):
                if tmp.with_suffix(suf).exists():
                    tmp.with_suffix(suf).replace(tex_path.with_suffix(suf))
            tmp.unlink(missing_ok=True)
    except subprocess.TimeoutExpired:
        return {"ok": False, "engine": name, "error": f"{name} timed out after {timeout}s", "pages": None,
                "fill": None, "overfull": None}
    log_p = tex_path.with_suffix(".log")
    log = log_p.read_text(errors="replace") if log_p.exists() else (r.stdout + r.stderr)
    res = {"ok": r.returncode == 0 and pdf.exists(), "engine": name, "pdf": str(pdf),
           "overfull": len(re.findall(r"Overfull \\hbox", log))}
    m = re.search(r"Output written on .*?\((\d+) pages?", log, re.S)
    res["pages"] = int(m.group(1)) if m else (pdf_pages(pdf) if pdf.exists() else None)
    m = re.findall(r"RDBFILL=([\d.]+pt)/([\d.]+pt)", log)
    fill = None
    if m and _pt(m[-1][1]) > 0:
        fill = min(1.0, _pt(m[-1][0]) / _pt(m[-1][1]))
    elif pdf.exists():
        fill = ink_fill(pdf, res["pages"])
    res["fill"] = round(fill, 3) if fill is not None else None
    if not res["ok"]:
        tail = "\n".join(log.splitlines()[-30:])
        err = re.findall(r"^! .*$", log, re.M)
        res["error"] = ((err[0] + "\n\n") if err else "") + tail
    return res


def pdf_pages(pdf: Path) -> int | None:
    if shutil.which("pdfinfo"):
        r = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True)
        m = re.search(r"^Pages:\s+(\d+)", r.stdout, re.M)
        if m:
            return int(m.group(1))
    data = Path(pdf).read_bytes()
    n = len(re.findall(rb"/Type\s*/Page(?!s)", data))
    return n or None


def ink_fill(pdf: Path, pages: int | None) -> float | None:
    """Fallback measure: lowest non-white row of the last page / page height (needs pdftoppm)."""
    if not shutil.which("pdftoppm") or not pages:
        return None
    r = subprocess.run(["pdftoppm", "-gray", "-r", "30", "-f", str(pages), "-l", str(pages), str(pdf)],
                       capture_output=True)
    data = r.stdout
    m = re.match(rb"P5\s+(\d+)\s+(\d+)\s+(\d+)\s", data)
    if not m:
        return None
    w, h = int(m.group(1)), int(m.group(2))
    px = data[m.end():]
    last = 0
    for y in range(h):
        row = px[y * w:(y + 1) * w]
        if row and min(row) < 128:
            last = y
    return last / h if h else None


def render_pngs(pdf: Path, dpi: int = 80) -> list[Path]:
    """PNG of every page next to the PDF (<stem>-<n>.png); [] when pdftoppm is missing."""
    pdf = Path(pdf)
    if not shutil.which("pdftoppm") or not pdf.exists():
        return []
    for old in pdf.parent.glob(pdf.stem + "-*.png"):
        old.unlink()
    subprocess.run(["pdftoppm", "-png", "-r", str(dpi), str(pdf), str(pdf.with_suffix(""))],
                   capture_output=True, timeout=60)
    return sorted(pdf.parent.glob(pdf.stem + "-*.png"), key=lambda p: int(re.findall(r"-(\d+)\.png$", p.name)[0]))
