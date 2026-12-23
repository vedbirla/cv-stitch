"""LaTeX escaping.

Every string that reaches the template is escaped unless it is wrapped in ``Raw``.  The only
markup allowed inside database text is inline math written as ``\\( ... \\)``; it is passed
through verbatim (after a small safety check), everything else is escaped.
"""
from __future__ import annotations

import re

_ESC = {
    "\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
    "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
    "<": r"\textless{}", ">": r"\textgreater{}", "|": r"\textbar{}",
    # typography / unicode that pdflatex's utf8 input cannot always handle
    "–": "--", "—": "---", "‘": "`", "’": "'", "“": "``", "”": "''",
    "→": r"$\rightarrow$", "←": r"$\leftarrow$", "∞": r"$\infty$", "≈": r"$\approx$",
    "≤": r"$\leq$", "≥": r"$\geq$", "±": r"$\pm$", "×": r"$\times$",
    "−": r"$-$", "°": r"\textdegree{}", "•": r"\textbullet{}", "…": r"\ldots{}",
    "α": r"$\alpha$", "β": r"$\beta$", "γ": r"$\gamma$", "δ": r"$\delta$",
    "η": r"$\eta$", "λ": r"$\lambda$", "μ": r"$\mu$", "π": r"$\pi$",
    "σ": r"$\sigma$", "ω": r"$\omega$", "Δ": r"$\Delta$", "Ω": r"$\Omega$",
    " ": "~",
}
_ESC_RE = re.compile("|".join(re.escape(k) for k in sorted(_ESC, key=len, reverse=True)))
_MATH_RE = re.compile(r"\\\((.*?)\\\)", re.S)
# commands that could read/write files or run shell in math mode are refused
_DANGEROUS = re.compile(r"\\(input|include|write|immediate|openout|openin|read|catcode|def|"
                        r"let|csname|usepackage|special|directlua|newcommand|renewcommand|url|href)\b")


class Raw(str):
    """A string that is already valid LaTeX and must not be escaped."""


def escape(text: str) -> str:
    if isinstance(text, Raw):
        return str(text)
    return _ESC_RE.sub(lambda m: _ESC[m.group(0)], str(text))


def escape_rich(text: str) -> str:
    """Escape text but keep ``\\( ... \\)`` inline math (if it is harmless)."""
    out, pos = [], 0
    for m in _MATH_RE.finditer(text):
        out.append(escape(text[pos:m.start()]))
        body = m.group(1)
        if _DANGEROUS.search(body) or "\n\n" in body:
            out.append(escape(m.group(0)))
        else:
            out.append("\\(" + body + "\\)")
        pos = m.end()
    out.append(escape(text[pos:]))
    return "".join(out)


def escape_url(url: str) -> str:
    """For use inside \\href{...}: only %, #, \\ and braces need care."""
    return (url.replace("\\", "").replace("{", "%7B").replace("}", "%7D")
            .replace("%", r"\%").replace("#", r"\#"))
