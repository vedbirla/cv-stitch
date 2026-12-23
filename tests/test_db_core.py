"""rdb core: check, conflicts/resolve, render, export, build-tex, letters. Fixture: tests/fixtures/alex-db
(a made-up person, "Alex Example"). Standard library only:  python3 -m unittest -v"""
import io
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import yaml

from cv_stitch.db import cli, core, letters, texbuild

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "alex-db"
SHIMS = Path(__file__).resolve().parent / "shims"


def copy_fixture():
    """Copy the fixture DB somewhere else entirely (sources/ comes along, so wording checks still work)."""
    tmp = Path(tempfile.mkdtemp(prefix="rdb-test-"))
    dst = tmp / "somewhere" / "else" / "db"
    shutil.copytree(FIXTURE, dst, ignore=shutil.ignore_patterns("build", "__pycache__"))
    return tmp, dst


class TestCheck(unittest.TestCase):
    def test_fixture_is_valid_with_no_warnings(self):
        errors, warns = core.check(core.DB(FIXTURE))
        self.assertEqual(errors, [])
        self.assertEqual(warns, [])

    def test_inputs_dir_is_relative_to_the_db_root(self):
        tmp, dst = copy_fixture()
        try:
            db = core.DB(dst)
            self.assertEqual(db.inputs_dir(), (dst / "sources").resolve())
            self.assertEqual(core.check(db), ([], []))
        finally:
            shutil.rmtree(tmp)

    def test_check_catches_bad_tag_and_unsourced_wording_in_a_copy(self):
        tmp, dst = copy_fixture()
        try:
            p = dst / "research" / "example-lab.yaml"
            txt = p.read_text(encoding="utf-8")
            txt = txt.replace("tags: [research, hardware,", "tags: [reserch, hardware,", 1)
            txt = txt.replace("Aligned a laser interferometer", "Single-handedly aligned a laser interferometer", 1)
            p.write_text(txt, encoding="utf-8")
            errors, warns = core.check(core.DB(dst))
            self.assertTrue(any("unknown tag 'reserch'" in e for e in errors), errors)
            self.assertTrue(any("example-lab.align" in w and "wording not found" in w for w in warns), warns)
        finally:
            shutil.rmtree(tmp)

    def test_letter_blocks_and_prefs_are_checked_against_their_source(self):
        tmp, dst = copy_fixture()
        try:
            p = dst / "cover-letters" / "cl-acme-data-analyst.yaml"
            txt = p.read_text(encoding="utf-8")
            txt = txt.replace("great opportunity for me.", "fantastic opportunity for me.")
            txt = txt.replace("value: June 2027.", "value: May 2027.")
            txt = txt.replace("block: opening", "block: intro")
            p.write_text(txt, encoding="utf-8")
            errors, warns = core.check(core.DB(dst))
            self.assertTrue(any("closing" in w and "wording not found" in w for w in warns), warns)
            self.assertTrue(any("facts[start_date]" in w for w in warns), warns)
            self.assertTrue(any("block must be one of" in e for e in errors), errors)
        finally:
            shutil.rmtree(tmp)

    def test_source_file_names_may_contain_spaces(self):
        self.assertEqual(core.source_files("letters/Acme Widgets Data Analyst.tex:L21"),
                         ["letters/Acme Widgets Data Analyst.tex"])
        self.assertEqual(core.source_files(["a.tex:L1 (heading)", "b.md (Q3); c.pdf p.2"]), ["a.tex", "b.md", "c.pdf"])
        self.assertEqual(core.source_files("owner (2026-12-22)"), [])

    def test_new_section_is_just_a_folder(self):
        tmp, dst = copy_fixture()
        try:
            (dst / "certifications").mkdir()
            (dst / "certifications" / "example-cert.yaml").write_text(
                "id: example-cert\ntitle: Example certificate\ntags: [bio]\nsource: test\n", encoding="utf-8")
            db = core.DB(dst)
            self.assertIn("certifications", db.sections)
            errors, warns = core.check(db, verify_sources=False)
            self.assertEqual(errors, [])
            self.assertTrue(any("certifications/" in w for w in warns))
            self.assertIn("Example certificate", core.render_md(db))
        finally:
            shutil.rmtree(tmp)

    def test_cli_check_with_db_flag(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["check", "--db", str(FIXTURE)])
        self.assertEqual(rc, 0)
        self.assertIn("OK: no errors", buf.getvalue())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["--db", str(FIXTURE), "conflicts"]), 0)

    def test_not_a_database(self):
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaises(SystemExit):
                core.DB(t)


class TestResolve(unittest.TestCase):
    def test_resolve_edits_in_place_and_keeps_comments(self):
        tmp, dst = copy_fixture()
        try:
            p = dst / "research" / "example-lab.yaml"
            before = p.read_text(encoding="utf-8")
            core.resolve_in_file(p, "cf-lab-end", 2, "checked the notes", "owner", "2026-12-22")
            out = p.read_text(encoding="utf-8")
            self.assertIn("# A hand-written comment that must survive edits.", out)
            self.assertIn("# comment inside a bullet", out)
            changed = [ln for ln in out.splitlines() if ln not in before.splitlines()]
            self.assertEqual(len(changed), 5, changed)  # status, chosen, resolved_by, resolved_at, note
            c = next(c for _p, _e, _cp, c in core.all_conflicts(core.DB(dst)) if c["conflict"] == "cf-lab-end")
            self.assertEqual((c["status"], c["chosen"], c["resolved_by"], c["resolved_at"]),
                             ("resolved", 2, "owner", "2026-12-22"))
            self.assertEqual(core.effective(c), "2025-09")
            self.assertEqual(core.check(core.DB(dst))[0], [])
        finally:
            shutil.rmtree(tmp)


class TestExportRender(unittest.TestCase):
    def test_render_flags_conflicts(self):
        md = core.render_md(core.DB(FIXTURE))
        self.assertIn("CONFLICT `cf-lab-end`", md)
        self.assertIn("Alex Example", md)

    def test_export_loads_with_adjuster_models(self):
        try:
            import pydantic  # noqa: F401
        except ImportError:
            sys.path.append(str(SHIMS))  # offline stand-in for pydantic (see its docstring)
        from cv_stitch import models
        data = core.export_adjuster(core.DB(FIXTURE))
        self.assertEqual([e["id"] for e in data["research"]], ["example-lab"])
        self.assertEqual(data["contact"]["name"], "Alex Example")
        bullets = data["projects"][0]["bullets"]
        self.assertEqual([b["id"] for b in bullets], ["widget-tester.build"])  # hidden bullet skipped
        with tempfile.TemporaryDirectory() as t:
            out = Path(t) / "resume.yaml"
            out.write_text(core.dump_yaml(data), encoding="utf-8")
            db = models.load_db(out)
            self.assertEqual(len(db.research), 1)
            raw = yaml.safe_load(out.read_text(encoding="utf-8"))
            raw["research"][0]["start"] = "June 2025"
            out.write_text(yaml.safe_dump(raw), encoding="utf-8")
            with self.assertRaises(ValueError):
                models.load_db(out)

    def test_split_items(self):
        self.assertEqual(core.split_items("Python (NumPy, SciPy), C++, Julia"), ["Python (NumPy, SciPy)", "C++", "Julia"])


class TestBuildTex(unittest.TestCase):
    def test_build_from_selection(self):
        db = core.DB(FIXTURE)
        tex = core.build_tex(db, core.load_yaml(FIXTURE / "selections" / "demo.yaml"))
        body = tex.split(r"\begin{document}")[1]
        self.assertNotIn("<<", body)
        self.assertIn(r"\resumeItem{Programming}{Python, C++}", tex)   # skills line uses the ~short variant
        self.assertIn("and plot the fringes.", tex)            # variant chosen
        self.assertIn("Jun 2025 -- Aug 2025", tex)
        self.assertNotIn("commented out", tex)                  # hidden bullet not printed
        self.assertNotIn("Cover Letters", tex)

    def test_empty_sections_are_left_out(self):
        tex = core.build_tex(core.DB(FIXTURE), {"sections": {"research": [], "projects": [{"id": "widget-tester"}]}})
        self.assertNotIn("Research Experience", tex)
        self.assertIn("Widget Tester", tex)

    def test_escape_keeps_math(self):
        self.assertEqual(core.tex_escape(r"A & B at \(t_0m_\pi^2=1.11\) 50%"), r"A \& B at $t_0m_\pi^2=1.11$ 50\%")

    @unittest.skipUnless(texbuild.find_engine()[0], "no TeX engine installed")
    def test_compile_one_page_with_fill(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "demo.tex"
            p.write_text(core.build_tex(core.DB(FIXTURE), core.load_yaml(FIXTURE / "selections" / "demo.yaml")),
                         encoding="utf-8")
            res = texbuild.compile_tex(p)
            self.assertTrue(res["ok"], res.get("error"))
            self.assertEqual(res["pages"], 1)
            self.assertTrue(0 < res["fill"] < 1, res["fill"])
            if texbuild.shutil.which("pdftoppm"):
                self.assertEqual(len(texbuild.render_pngs(Path(res["pdf"]))), 1)

    def test_no_engine_is_reported(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "x.tex"
            p.write_text("\\documentclass{article}\\begin{document}x\\end{document}\n", encoding="utf-8")
            res = texbuild.compile_tex(p, engine="none")
            self.assertFalse(res["ok"])
            self.assertIsNone(res["engine"])
            self.assertIn("no TeX engine", res["error"])


class TestLetters(unittest.TestCase):
    def test_rebuilding_the_letter_reproduces_its_source(self):
        db = core.DB(FIXTURE)
        built = letters.build_letter(db, {"letter": "cl-acme-data-analyst"})
        src = (FIXTURE / "sources" / "letters" / "Acme Widgets Data Analyst.tex").read_text(encoding="utf-8")
        self.assertEqual(built["tex"].split(r"\begin{document}")[1], src.split(r"\begin{document}")[1])
        self.assertEqual(built["warnings"], [])
        self.assertEqual(built["filename"], "Acme Widgets Data Analyst")  # the approved letter's own file name

    def test_retarget_company_role_and_date(self):
        db = core.DB(FIXTURE)
        built = letters.build_letter(db, {"letter": "cl-acme-data-analyst", "company": "Globex & Co",
                                          "role": "Lab Engineer", "date": "January 5, 2027"})
        tex = built["tex"]
        self.assertIn("the Lab Engineer role at Globex \\& Co.", tex)
        self.assertIn("Globex \\& Co's Lab Engineer position", tex)   # "Acme Widgets'" -> "Globex & Co's"
        self.assertIn("January 5, 2027\n\nDear Hiring Manager", tex)
        self.assertNotIn("Acme", tex.split(r"\begin{document}")[1])
        self.assertTrue(any("closing" in w for w in built["warnings"]))
        self.assertEqual(letters.retarget("Acme Widgets' X role", {"company": "Acme Widgets", "role": "X"},
                                          "Initech", None), "Initech's X role")

    def test_pick_blocks_and_filename(self):
        db = core.DB(FIXTURE)
        listing = letters.list_letters(db)
        self.assertEqual([b["block"] for b in listing["blocks"]], ["opening", "experience", "closing"])
        built = letters.build_letter(db, {"blocks": ["cl-acme-data-analyst.experience"]})
        self.assertIn("aligned a laser interferometer", built["tex"])
        self.assertNotIn("I am applying", built["tex"])
        with self.assertRaises(ValueError):
            letters.build_letter(db, {"blocks": ["nope"]})
        self.assertEqual(letters.suggested_filename("Globex Co", "Engineer/Analyst"), "Globex Co Engineer Analyst")


if __name__ == "__main__":
    unittest.main()
