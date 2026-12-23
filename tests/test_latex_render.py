import datetime as dt
import shutil

import pytest

from cv_stitch.analyze import analyze
from cv_stitch.latex import Raw, escape, escape_rich, escape_url
from cv_stitch.models import ResumeDB
from cv_stitch.render import find_engine, fmt_dates, free_lines, render_and_fit, render_tex
from cv_stitch.score import score_db
from cv_stitch.select import select


def test_escape_specials():
    assert escape(r"50% & $5 #1 a_b {x} ~ ^ \ ") == \
        r"50\% \& \$5 \#1 a\_b \{x\} \textasciitilde{} \textasciicircum{} \textbackslash{} "
    assert escape("a – b → c") == r"a -- b $\rightarrow$ c"
    assert escape(Raw(r"\textbf{x}")) == r"\textbf{x}"


def test_escape_rich_math():
    assert escape_rich(r"tuned \(t_0 m^2 = 1.1\) at 5%") == r"tuned \(t_0 m^2 = 1.1\) at 5\%"
    # dangerous commands inside math are escaped, not executed
    out = escape_rich(r"\(\input{/etc/passwd}\)")
    assert r"\input" not in out.replace(r"\textbackslash{}input", "")


def test_escape_url():
    assert escape_url("https://x.dev/a%20b#frag") == r"https://x.dev/a\%20b\#frag"


def test_fmt_dates():
    assert fmt_dates("2024-06", "present", None, "%b %Y") == "Jun 2024 – Present"
    assert fmt_dates("2019", "2024", None, "%b %Y") == "2019 – 2024"
    assert fmt_dates("2024-06", "2024-08", "Summer 2024", "%b %Y") == "Summer 2024"


def _sel(db, rules, tax, text):
    job = analyze(text, tax)
    return select(db, score_db(db, job, tax, rules, dt.date(2026, 12, 1)), job, tax, rules)


def test_render_escapes_database_text(db, rules, tax, ds_text):
    data = db.model_dump()
    data["contact"]["name"] = "Pat O'Neil & Co_rp"
    data["experience"][1]["bullets"][0]["text"] = "Cut costs 9% & saved $1k {fast} with machine learning"
    data["experience"][1]["bullets"][0]["variants"] = []
    db2 = ResumeDB.model_validate(data)
    tex = render_tex(db2, rules, _sel(db2, rules, tax, ds_text))
    assert r"Pat O'Neil \& Co\_rp" in tex
    assert r"Cut costs 9\% \& saved \$1k \{fast\} with machine learning" in tex
    assert r"\begin{document}" in tex and r"\end{document}" in tex
    assert "(((" not in tex and "((*" not in tex


def test_render_without_engine_writes_tex(db, rules, tax, ds_text, tmp_path):
    sel = _sel(db, rules, tax, ds_text)
    res = render_and_fit(db, rules, sel, tmp_path, engine=None)
    assert (tmp_path / "resume.tex").exists() and res.engine is None and res.notes


def test_free_lines_parser():
    assert free_lines("RAFILL 700.0pt/724.0pt/12.0pt/1") == pytest.approx(2.0)
    assert free_lines("nothing") is None


@pytest.mark.skipif(find_engine() is None, reason="no TeX engine available")
def test_compile_fits_one_page(db, rules, tax, hw_text, tmp_path):
    sel = _sel(db, rules, tax, hw_text)
    res = render_and_fit(db, rules, sel, tmp_path, engine=find_engine())
    assert res.ok and res.pages == 1


def test_bullet_label_and_link():
    from cv_stitch.render import bullet_tex
    out = bullet_tex("Talk", "Gave a talk where slides are here.", {"here": "https://x.dev/s#1"})
    assert out == r"\textbf{Talk:} Gave a talk where slides are \href{https://x.dev/s\#1}{here}."
