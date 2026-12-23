"""cv-stitch additions: bullet `format:`, `rdb resolve --custom` ("write my own"), `rdb init`, env-var fallback.
Standard library only (runs with `python3 -m unittest` and with pytest)."""
import io
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import yaml

from cv_stitch import env
from cv_stitch.db import cli, core, edit

from . import test_db_server as ts
from .test_db_core import copy_fixture

FORMAT_DEFS = (
    "\\newcommand{\\resumeItemBold}[1]{\\item\\small{\\textbf{#1}}}\n"
    "\\renewcommand{\\resumeItemEmph}[1]{\\item\\small{\\textit{#1}}}\n"
    "\\NewDocumentCommand{\\resumeItemTiny}{m}{\\item\\tiny{#1}}\n"
    "\\DeclareRobustCommand\\resumeItemRobust[1]{\\item #1}\n"
    "% \\newcommand{\\resumeItemCommented}[1]{#1}\n")


def add_formats(dst: Path):
    t = dst / "templates" / "resume-base.tex"
    s = t.read_text(encoding="utf-8")
    t.write_text(s.replace("\\begin{document}", FORMAT_DEFS + "\\begin{document}", 1), encoding="utf-8")


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = cli.main(list(argv))
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
            err.write(str(e.code) if not isinstance(e.code, int) else "")
    return code, out.getvalue(), err.getvalue()


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp, self.dst = copy_fixture()
        add_formats(self.dst)
        self.lab = self.dst / "research" / "example-lab.yaml"

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def set_bullet_line(self, after_id: str, line: str):
        """insert a YAML line (indented like a bullet field) after the `- id: <after_id>` line"""
        lines = self.lab.read_text(encoding="utf-8").splitlines(keepends=True)
        i = next(n for n, ln in enumerate(lines) if ln.strip() == f"- id: {after_id}")
        lines.insert(i + 1, "  " + line + "\n")
        self.lab.write_text("".join(lines), encoding="utf-8")


class TestFormatCommands(Case):
    def test_defined_commands_all_four_kinds_and_comments(self):
        names = core.defined_commands((self.dst / "templates" / "resume-base.tex").read_text(encoding="utf-8"))
        for n in ("resumeItemBold", "resumeItemEmph", "resumeItemTiny", "resumeItemRobust", "resumeItem"):
            self.assertIn(n, names)
        self.assertNotIn("resumeItemCommented", names)

    def test_format_commands_exclude_builder_commands(self):
        fc = core.format_commands(core.DB(self.dst))
        self.assertEqual(fc, ["resumeItemBold", "resumeItemEmph", "resumeItemTiny", "resumeItemRobust"])


class TestFormatCheck(Case):
    def errors(self):
        return core.check(core.DB(self.dst))[0]

    def test_defined_format_is_fine(self):
        self.set_bullet_line("example-lab.align", "format: resumeItemBold")
        self.assertEqual(self.errors(), [])

    def test_undefined_format_is_an_error(self):
        self.set_bullet_line("example-lab.align", "format: resumeItemNope")
        errs = self.errors()
        self.assertTrue(any("'resumeItemNope' is not defined in templates/resume-base.tex" in e for e in errs), errs)

    def test_invalid_names_are_errors(self):
        for bad in ("resume-item", "item2", "'\\\\x'", "a b", "''"):
            shutil.copy(self.lab, self.lab.with_suffix(".bak"))
            self.set_bullet_line("example-lab.align", f"format: {bad}")
            errs = self.errors()
            self.assertTrue(any("must be a command name of letters only" in e for e in errs), (bad, errs))
            shutil.move(self.lab.with_suffix(".bak"), self.lab)

    def test_structural_command_is_refused(self):
        self.set_bullet_line("example-lab.align", "format: resumeItemPlain")
        self.assertTrue(any("structural command" in e for e in self.errors()))

    def test_label_and_format_cannot_be_combined(self):
        self.set_bullet_line("example-lab.align", "format: resumeItemBold")
        self.set_bullet_line("example-lab.align", "label: Lead")
        self.assertTrue(any("cannot be combined with a label" in e for e in self.errors()))

    def test_unknown_field_still_rejected_but_format_is_known(self):
        self.set_bullet_line("example-lab.align", "formatt: x")
        self.assertTrue(any("unknown fields ['formatt']" in e for e in self.errors()))

    def test_variant_format(self):
        p = self.dst / "skills" / "sk-programming.yaml"
        s = p.read_text(encoding="utf-8").replace("    text: Python, C++\n", "    text: Python, C++\n    format: resumeItemGhost\n")
        p.write_text(s, encoding="utf-8")
        self.assertTrue(any("sk-programming.line~short" in e and "'resumeItemGhost'" in e for e in self.errors()))


class TestFormatBuild(Case):
    def build(self, sel=None):
        sel = sel or core.load_yaml(self.dst / "selections" / "demo.yaml")
        return core.build_tex(core.DB(self.dst), sel)

    def test_default_unchanged_and_format_printed_escaped(self):
        self.assertNotIn("\\resumeItemBold{", self.build().split("\\begin{document}")[1])
        self.set_bullet_line("example-lab.align", "format: resumeItemBold")
        text = self.lab.read_text(encoding="utf-8").replace(
            "Aligned a laser interferometer", "Aligned & 100% of \\textbf{x} a laser interferometer")
        self.lab.write_text(text, encoding="utf-8")
        tex = self.build()
        self.assertIn("\\resumeItemBold{Aligned \\& 100\\% of \\textbackslash{}textbf\\{x\\} a laser interferometer", tex)
        self.assertNotIn("\\resumeItemPlain{Aligned", tex)
        self.assertIn("\\resumeItemPlain{Wrote Python scripts", tex)  # other bullets keep the default

    def test_variant_inherits_and_overrides(self):
        p = self.dst / "skills" / "sk-programming.yaml"
        s = p.read_text(encoding="utf-8").replace("  label: Programming\n", "")
        s = s.replace("  text: Python (NumPy, SciPy), C++, Julia\n", "  text: Python (NumPy, SciPy), C++, Julia\n  format: resumeItemBold\n")
        p.write_text(s, encoding="utf-8")
        tex = self.build()  # demo preset uses the ~short variant, which inherits the bullet's format
        self.assertIn("\\resumeItemBold{Python, C++}", tex)

    def test_label_with_format_stops_the_build(self):
        self.set_bullet_line("example-lab.align", "format: resumeItemBold")
        self.set_bullet_line("example-lab.align", "label: Lead")
        with self.assertRaises(SystemExit):
            self.build()

    def test_export_to_adjuster_ignores_format(self):
        self.set_bullet_line("example-lab.align", "format: resumeItemBold")
        out = core.export_adjuster(core.DB(self.dst))
        self.assertNotIn("format", yaml.safe_dump(out))
        self.assertIn("Aligned a laser interferometer", yaml.safe_dump(out))


class TestFormatEdit(Case):
    def test_set_change_and_remove_keeps_comments_with_small_diff(self):
        db = core.DB(self.dst)
        before = self.lab.read_text(encoding="utf-8")
        edit.save_entry(db, "example-lab", {"bullets": [{"id": "example-lab.align", "format": "resumeItemBold"}]})
        after = self.lab.read_text(encoding="utf-8")
        self.assertIn("  format: resumeItemBold\n", after)
        self.assertIn("# comment inside a bullet", after)
        self.assertEqual(len([ln for ln in after.splitlines() if ln not in before.splitlines()]), 1)
        self.assertEqual(core.check(core.DB(self.dst))[0], [])
        edit.save_entry(core.DB(self.dst), "example-lab", {"bullets": [{"id": "example-lab.align", "format": "resumeItemTiny"}]})
        self.assertIn("format: resumeItemTiny", self.lab.read_text(encoding="utf-8"))
        self.assertNotIn("resumeItemBold", self.lab.read_text(encoding="utf-8"))
        edit.save_entry(core.DB(self.dst), "example-lab", {"bullets": [{"id": "example-lab.align", "format": "default"}]})
        self.assertEqual(self.lab.read_text(encoding="utf-8"), before)  # back to exactly the original file

    def test_invalid_format_name_refused_and_file_untouched(self):
        before = self.lab.read_text(encoding="utf-8")
        with self.assertRaises(edit.EditError):
            edit.save_entry(core.DB(self.dst), "example-lab", {"bullets": [{"id": "example-lab.align", "format": "bad-name"}]})
        self.assertEqual(self.lab.read_text(encoding="utf-8"), before)

    def test_new_bullet_with_format(self):
        edit.save_entry(core.DB(self.dst), "example-lab", {"bullets": [
            {"id": "example-lab.new", "new": True, "text": "New one.", "source": "alex-resume.tex:L24", "format": "resumeItemEmph"}]})
        data = yaml.safe_load(self.lab.read_text(encoding="utf-8"))
        self.assertEqual(data["bullets"][-1]["format"], "resumeItemEmph")


class TestFormatServer(ts.ServerCase):
    def test_tree_lists_formats_and_save_roundtrip(self):
        add_formats(self.dst)
        tree = self.get("/api/tree")
        self.assertEqual(tree["formats"], ["resumeItemBold", "resumeItemEmph", "resumeItemTiny", "resumeItemRobust"])
        r = self.post("/api/entry/save", {"id": "example-lab", "changes": {"bullets": [{"id": "example-lab.align", "format": "resumeItemBold"}]}})
        self.assertEqual(r["check"]["errors"], [])
        tree = self.get("/api/tree")
        lab = next(e for s in tree["sections"] for e in s["entries"] if e["id"] == "example-lab")
        self.assertEqual(next(b for b in lab["bullets"] if b["id"] == "example-lab.align")["format"], "resumeItemBold")
        r = self.post("/api/entry/save", {"id": "example-lab", "changes": {"bullets": [{"id": "example-lab.align", "format": "default"}]}})
        self.assertNotIn("format:", (self.dst / "research" / "example-lab.yaml").read_text())
        self.post("/api/entry/save", {"id": "example-lab", "changes": {"bullets": [{"id": "example-lab.align", "format": "a-b"}]}}, status=400)

    def test_static_ui_has_format_dropdown_and_custom_box(self):
        st, _h, raw = self.req("GET", "/static/app.js")
        js = raw.decode()
        self.assertIn('"Format"', js)
        self.assertIn("Use my own", js)


class TestResolveCustom(Case):
    def test_custom_date_appends_candidate_and_resolves(self):
        before = self.lab.read_text(encoding="utf-8")
        res = core.resolve_custom(core.DB(self.dst), "cf-lab-end", "2025-10", "from my records", "owner", "2026-12-23")
        self.assertEqual(res["chosen"], 3)
        out = self.lab.read_text(encoding="utf-8")
        self.assertIn('  - {value: "2025-10", source: "owner 2026-12-23"}\n', out)
        self.assertIn("# A hand-written comment that must survive edits.", out)
        self.assertIn("# comment inside a bullet", out)
        c = next(c for _p, _e, _cp, c in core.all_conflicts(core.DB(self.dst)) if c["conflict"] == "cf-lab-end")
        self.assertEqual((c["status"], c["chosen"], c["resolved_by"], c["resolved_at"]), ("resolved", 3, "owner", "2026-12-23"))
        self.assertEqual(c["candidates"][2], {"value": "2025-10", "source": "owner 2026-12-23"})
        self.assertIn("resolution: from my records", c["note"])
        self.assertEqual(core.effective(c), "2025-10")
        self.assertEqual(core.check(core.DB(self.dst)), ([], []))
        # only the expected lines changed (1 added candidate + status/chosen/resolved_by/resolved_at/note)
        self.assertEqual(len([ln for ln in out.splitlines() if ln not in before.splitlines()]), 6)

    def test_bad_date_is_rolled_back(self):
        before = self.lab.read_bytes()
        with self.assertRaises(ValueError) as cm:
            core.resolve_custom(core.DB(self.dst), "cf-lab-end", "next spring")
        self.assertIn("bad date", str(cm.exception))
        self.assertEqual(self.lab.read_bytes(), before)

    def test_empty_and_unknown(self):
        with self.assertRaises(ValueError):
            core.resolve_custom(core.DB(self.dst), "cf-lab-end", "   ")
        with self.assertRaises(ValueError):
            core.resolve_custom(core.DB(self.dst), "cf-nope", "2025-10")

    def test_text_conflict_with_quotes_and_unicode(self):
        s = self.lab.read_text(encoding="utf-8")
        old = "  text: Wrote Python scripts to automate data capture from a photodiode.\n"
        self.assertIn(old, s)
        conflict = ("  text:\n    conflict: cf-code-wording\n    status: open\n    default: 1\n    chosen: null\n"
                    "    resolved_by: null\n    resolved_at: null\n    note: two wordings\n    candidates:\n"
                    "    - value: Wrote Python scripts to automate data capture from a photodiode.\n      source: alex-resume.tex:L25\n"
                    "    - value: Automated photodiode capture in Python.\n      source: alex-notes.md:L4\n")
        self.lab.write_text(s.replace(old, conflict), encoding="utf-8")
        self.assertEqual(core.check(core.DB(self.dst))[0], [])
        text = 'Wrote "capture" scripts: 5% faster – naïve #1'
        core.resolve_custom(core.DB(self.dst), "cf-code-wording", text, None, "owner", "2026-12-23")
        data = yaml.safe_load(self.lab.read_text(encoding="utf-8"))
        b = next(b for b in data["bullets"] if b["id"] == "example-lab.code")
        self.assertEqual(b["text"]["chosen"], 3)
        self.assertEqual(b["text"]["candidates"][2]["value"], text)
        errs, warns = core.check(core.DB(self.dst))
        self.assertEqual(errs, [])
        self.assertFalse(any("candidate 3" in w for w in warns), warns)  # owner text is not wording-checked

    def test_cli_custom(self):
        code, out, err = run_cli("resolve", "cf-lab-end", "--custom", "2025-11", "--note", "my call", "--db", str(self.dst), "--date", "2026-12-23")
        self.assertEqual(code, 0, err)
        self.assertIn("candidate 3 (your own)", out)
        code, _o, err = run_cli("resolve", "cf-lab-end", "2", "--custom", "x", "--db", str(self.dst))
        self.assertEqual(code, 2)
        code, _o, err = run_cli("resolve", "cf-lab-end", "--db", str(self.dst))
        self.assertEqual(code, 2)

    def test_cli_custom_bad_value_fails_and_keeps_file(self):
        before = self.lab.read_bytes()
        code, _o, err = run_cli("resolve", "cf-lab-end", "--custom", "soon", "--db", str(self.dst))
        self.assertEqual(code, 1)
        self.assertIn("rdb check", err)
        self.assertEqual(self.lab.read_bytes(), before)

    def test_cli_numbered_resolve_still_works(self):
        code, _o, err = run_cli("resolve", "cf-lab-end", "2", "--db", str(self.dst), "--date", "2026-12-23")
        self.assertEqual(code, 0, err)


class TestResolveCustomServer(ts.ServerCase):
    def test_use_my_own(self):
        lab = self.dst / "research" / "example-lab.yaml"
        before = lab.read_bytes()
        self.post("/api/resolve", {"id": "cf-lab-end", "custom": "not a date"}, status=400)
        self.assertEqual(lab.read_bytes(), before)
        self.post("/api/resolve", {"id": "cf-lab-end", "custom": "  "}, status=400)
        r = self.post("/api/resolve", {"id": "cf-lab-end", "custom": "2025-12", "note": "mine"})
        self.assertEqual(r["result"]["chosen"], 3)
        self.assertEqual(r["check"]["errors"], [])
        c = self.get("/api/conflicts?all=1")[0]
        self.assertEqual((c["status"], c["chosen"]), ("resolved", 3))
        self.assertEqual(c["candidates"][2]["value"], "2025-12")
        self.assertTrue(c["candidates"][2]["source"].startswith("owner "))
        self.assertIn("# A hand-written comment", lab.read_text())


class TestInit(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rdb-init-"))

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_init_writes_a_valid_database(self):
        target = self.tmp / "my-db"
        code, out, err = run_cli("init", str(target))
        self.assertEqual(code, 0, err)
        for rel in ("meta.yaml", "templates/resume-base.tex", "templates/cover-letter-base.tex", "sources/README.md",
                    "selections/default.yaml", "contact/contact.yaml", "experience/acme-labs.yaml"):
            self.assertTrue((target / rel).exists(), rel)
        self.assertEqual((target / "templates" / "resume-base.tex").read_text(encoding="utf-8")[:20],
                         (Path(core.__file__).parent / "templates" / "resume-base.tex").read_text(encoding="utf-8")[:20])
        self.assertEqual(core.check(core.DB(target)), ([], []))
        code, out, err = run_cli("check", "--db", str(target))
        self.assertEqual(code, 0, out + err)
        self.assertIn("resumeItemEmph", core.format_commands(core.DB(target)))

    def test_init_builds_tex_and_format_works_in_the_skeleton(self):
        target = self.tmp / "db"
        core.init_db(target)
        db = core.DB(target)
        tex = core.build_tex(db, core.load_yaml(target / "selections" / "default.yaml"))
        self.assertIn("Alex Rivera", tex)
        self.assertNotIn("<<", tex.split("\\begin{document}")[1])
        p = target / "experience" / "acme-labs.yaml"
        p.write_text(p.read_text().replace("  # format: resumeItemEmph", "  format: resumeItemEmph"), encoding="utf-8")
        self.assertEqual(core.check(core.DB(target))[0], [])
        self.assertIn("\\resumeItemEmph{Wrote unit tests", core.build_tex(core.DB(target), core.load_yaml(target / "selections" / "default.yaml")))

    def test_init_refuses_a_non_empty_folder(self):
        (self.tmp / "x.txt").write_text("hi")
        code, _o, err = run_cli("init", str(self.tmp))
        self.assertNotEqual(code, 0)
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["x.txt"])

    def test_init_into_an_existing_empty_folder_and_ui_tree(self):
        core.init_db(self.tmp)
        from cv_stitch.db import server
        tree = server.Api(self.tmp).tree()
        self.assertEqual([s["name"] for s in tree["sections"]], ["contact", "education", "experience"])

    def test_example_files_contain_only_the_fictional_person(self):
        core.init_db(self.tmp / "d")
        blob = "\n".join(p.read_text(encoding="utf-8") for p in (self.tmp / "d").rglob("*") if p.is_file())
        self.assertIn("Alex Rivera", blob)
        self.assertNotIn("resume_adjuster", blob)


class TestEnvFallback(unittest.TestCase):
    def setUp(self):
        self._old = {k: os.environ.pop(k, None) for k in ("CV_STITCH_TECTONIC", "RESUME_ADJUSTER_TECTONIC")}

    def tearDown(self):
        for k, v in self._old.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v

    def test_new_name_old_name_and_default(self):
        self.assertIsNone(env.getenv("TECTONIC"))
        self.assertEqual(env.getenv("TECTONIC", "d"), "d")
        os.environ["RESUME_ADJUSTER_TECTONIC"] = "/old"
        self.assertEqual(env.getenv("TECTONIC"), "/old")
        os.environ["CV_STITCH_TECTONIC"] = "/new"
        self.assertEqual(env.getenv("TECTONIC"), "/new")  # the new name wins


class TestModuleEntry(unittest.TestCase):
    def test_python_m_cv_stitch_db(self):
        import subprocess, sys
        src = str(Path(__file__).resolve().parents[1] / "src")
        r = subprocess.run([sys.executable, "-m", "cv_stitch.db", "--help"], capture_output=True, text=True,
                           env={**os.environ, "PYTHONPATH": src})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("rdb", r.stdout)


class TestDocs(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[1]

    def test_prompt_worked_example_passes_check(self):
        import re
        text = (self.ROOT / "prompts" / "build-db.md").read_text(encoding="utf-8")
        m = re.search(r"File `experience/acme-labs.yaml`:\n\n```yaml\n(.*?)```", text, re.S)
        self.assertTrue(m)
        tmp = Path(tempfile.mkdtemp(prefix="rdb-doc-"))
        try:
            core.init_db(tmp)
            (tmp / "experience" / "acme-labs.yaml").write_text(m.group(1), encoding="utf-8")
            (tmp / "sources" / "website.md").write_text("a\nb\nc\nThe internship ended in September 2026.\n", encoding="utf-8")
            errors, warns = core.check(core.DB(tmp))
            self.assertEqual(errors, [])
            self.assertEqual(len(list(core.all_conflicts(core.DB(tmp)))), 1)
        finally:
            shutil.rmtree(tmp)

    def test_docs_exist_and_readme_links_them(self):
        readme = (self.ROOT / "README.md").read_text(encoding="utf-8")
        for rel in ("docs/BUILD-YOUR-DB.md", "docs/DATABASE.md", "prompts/build-db.md"):
            self.assertTrue((self.ROOT / rel).exists(), rel)
            self.assertIn(rel, readme)
        self.assertLess(readme.index("## Build your database"), readme.index("## Install"))
        self.assertIn("resume-adjust", readme)  # deprecated alias is documented
        self.assertIn("iCloud", readme)

    def test_pyproject_scripts_and_package_data(self):
        t = (self.ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('cv-stitch = "cv_stitch.cli:main"', t)
        self.assertIn('resume-adjust = "cv_stitch.cli:main"', t)
        self.assertIn('rdb = "cv_stitch.db.cli:main"', t)
        self.assertIn('name = "cv-stitch"', t)
        self.assertIn("db/templates/*.tex", t)

    def test_no_old_package_name_left_in_the_tree(self):
        allowed = {"README.md", "DESIGN.md", "env.py", "test_db_features.py", "pyproject.toml"}
        bad = []
        for p in self.ROOT.rglob("*"):
            if p.is_file() and p.suffix in {".py", ".md", ".toml", ".yaml", ".tex", ".j2", ".js", ".html", ".txt"} \
                    and ".venv" not in p.parts and "__pycache__" not in p.parts and p.name not in allowed:
                t = p.read_text(encoding="utf-8", errors="replace")
                if "resume_adjuster" in t or "resume-adjuster" in t or "RESUME_ADJUSTER" in t:
                    bad.append(str(p.relative_to(self.ROOT)))
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
