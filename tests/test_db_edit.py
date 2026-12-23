"""rdb edit.py: minimal line edits (comments kept), new entry / section, selections, templates. Stdlib only."""
import difflib
import shutil
import unittest

import yaml

from cv_stitch.db import core, edit

from .test_db_core import copy_fixture


def diff_lines(a: str, b: str):
    return [d for d in difflib.unified_diff(a.splitlines(), b.splitlines(), lineterm="", n=0)
            if d[:1] in "+-" and d[:3] not in ("+++", "---")]


class EditCase(unittest.TestCase):
    def setUp(self):
        self.tmp, self.dst = copy_fixture()
        self.db = core.DB(self.dst)
        self.lab = self.dst / "research" / "example-lab.yaml"
        self.before = self.lab.read_text(encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp)


class TestSaveEntry(EditCase):
    def test_one_field_is_one_line(self):
        res = edit.save_entry(self.db, "example-lab", {"fields": {"title": "Example Optics Laboratory"}})
        self.assertTrue(res["changed"])
        self.assertFalse(res["rewritten"])
        after = self.lab.read_text(encoding="utf-8")
        self.assertEqual(diff_lines(self.before, after), ["-title: Example Optics Lab", "+title: Example Optics Laboratory"])

    def test_bullet_edit_add_delete_keep_comments(self):
        changes = {"fields": {"location": "Example City, ST", "org": "Example University"},
                   "tags": ["research", "optics"],
                   "bullets": [{"id": "example-lab.align", "label": "Interferometry"},
                               {"id": "example-lab.code", "text": "Wrote Python scripts to automate data capture."},
                               {"id": "example-lab.new", "new": True, "text": "A new bullet: with a colon.",
                                "source": "owner (2026-12-22)"}],
                   "deleted": []}
        res = edit.save_entry(self.db, "example-lab", changes)
        self.assertFalse(res["rewritten"])
        after = self.lab.read_text(encoding="utf-8")
        for c in ("# A hand-written comment that must survive edits.", "# comment inside a bullet",
                  "# research/example-lab.yaml - Example Optics Lab (fictional)"):
            self.assertIn(c, after)
        data = yaml.safe_load(after)
        self.assertEqual(data["org"], "Example University")
        self.assertEqual(list(data)[:3], ["id", "title", "org"])  # inserted in the usual place
        self.assertEqual(data["tags"], ["research", "optics"])
        self.assertIn("tags: [research, optics]", after)
        b = {x["id"]: x for x in data["bullets"]}
        self.assertEqual(b["example-lab.align"]["label"], "Interferometry")
        self.assertEqual(b["example-lab.code"]["text"], "Wrote Python scripts to automate data capture.")
        self.assertEqual(b["example-lab.code"]["variants"][0]["id"], "example-lab.code~long")  # variants untouched
        self.assertEqual(b["example-lab.new"]["text"], "A new bullet: with a colon.")
        self.assertEqual(data["end"]["conflict"], "cf-lab-end")  # the conflict block is untouched
        # the line-level diff is small: nothing else moved
        self.assertLessEqual(len(diff_lines(self.before, after)), 12, diff_lines(self.before, after))
        # check now flags the changed wording (not in the source any more): shown to the user after a save
        errors, warns = core.check(core.DB(self.dst))
        self.assertEqual(errors, [])
        self.assertTrue(any("example-lab.code" in w for w in warns))

    def test_delete_bullet_and_check_reports_presets(self):
        edit.save_entry(self.db, "example-lab", {"deleted": ["example-lab.align"]})
        after = self.lab.read_text(encoding="utf-8")
        self.assertNotIn("example-lab.align", after)
        self.assertIn("example-lab.code", after)
        errors, _w = core.check(core.DB(self.dst))
        self.assertTrue(any("unknown bullet/variant id 'example-lab.align'" in e for e in errors), errors)

    def test_conflict_field_and_required_fields_are_refused(self):
        with self.assertRaises(edit.EditError):
            edit.save_entry(self.db, "example-lab", {"fields": {"end": "2025-10"}})
        with self.assertRaises(edit.EditError):
            edit.save_entry(self.db, "example-lab", {"fields": {"title": ""}})
        with self.assertRaises(edit.EditError):
            edit.save_entry(self.db, "example-lab", {"bullets": [{"id": "other.x", "new": True, "text": "x"}]})
        self.assertEqual(self.lab.read_text(encoding="utf-8"), self.before)

    def test_remove_optional_field_and_multi_source(self):
        edit.save_entry(self.db, "example-lab", {"fields": {"location": "", "source": "alex-resume.tex:L23\nalex-notes.md:L3"}})
        data = yaml.safe_load(self.lab.read_text(encoding="utf-8"))
        self.assertNotIn("location", data)
        self.assertEqual(data["source"], ["alex-resume.tex:L23", "alex-notes.md:L3"])
        self.assertEqual(core.check(core.DB(self.dst))[0], [])

    def test_first_bullet_on_an_empty_entry(self):
        p = self.dst / "contact" / "contact.yaml"
        edit.save_entry(self.db, "contact", {"bullets": [{"id": "contact.note", "new": True, "text": "Hi", "source": "x"}]})
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
        self.assertEqual(data["bullets"], [{"id": "contact.note", "text": "Hi", "source": "x"}])
        self.assertIn("# contact/contact.yaml", p.read_text(encoding="utf-8"))

    def test_letter_block_edit(self):
        p = self.dst / "cover-letters" / "cl-acme-data-analyst.yaml"
        edit.save_entry(self.db, "cl-acme-data-analyst",
                        {"bullets": [{"id": "cl-acme-data-analyst.experience", "block": "why-company"}]})
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
        self.assertEqual(data["bullets"][1]["block"], "why-company")
        self.assertEqual(core.check(core.DB(self.dst)), ([], []))


class TestNewThings(EditCase):
    def test_new_entry(self):
        res = edit.new_entry(self.db, "projects", "laser-pointer", "Laser Pointer", None, ["hardware"], today="2026-12-22")
        p = self.dst / res["file"]
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
        self.assertEqual(data, {"id": "laser-pointer", "title": "Laser Pointer", "tags": ["hardware"],
                                "source": "owner (2026-12-22)", "bullets": []})
        self.assertEqual(core.check(core.DB(self.dst))[0], [])
        with self.assertRaises(edit.EditError):
            edit.new_entry(core.DB(self.dst), "projects", "laser-pointer", "Again")
        with self.assertRaises(edit.EditError):
            edit.new_entry(self.db, "projects", "../evil", "x")

    def test_new_section_registers_in_meta(self):
        meta_before = (self.dst / "meta.yaml").read_text(encoding="utf-8")
        res = edit.new_section(self.db, "certifications", "Certifications", "lines")
        self.assertTrue(res["meta_updated"])
        meta_after = (self.dst / "meta.yaml").read_text(encoding="utf-8")
        self.assertIn("# meta.yaml - test fixture database", meta_after)
        self.assertEqual(len(diff_lines(meta_before, meta_after)), 3)  # section_order line changed + 1 line added
        db = core.DB(self.dst)
        self.assertEqual(db.meta["section_order"][-1], "certifications")
        self.assertEqual(db.section_meta("certifications"), {"title": "Certifications", "style": "lines"})
        edit.new_entry(db, "certifications", "first-aid", "First Aid")
        self.assertEqual(core.check(core.DB(self.dst))[0], [])
        for bad in ("sources", "Bad Name", "projects"):
            with self.assertRaises(edit.EditError):
                edit.new_section(core.DB(self.dst), bad)

    def test_save_selection_and_template(self):
        sel = {"sections": {"research": [{"id": "example-lab", "bullets": [{"id": "example-lab.code~long", "inline": False}]}],
                            "skills": [{"id": "sk-programming", "bullets": None}], "projects": []},
               "contact": {"phone": False}}
        res = edit.save_selection(self.db, "my-job", sel, today="2026-12-22")
        saved = core.load_yaml(self.dst / res["file"])
        self.assertEqual(saved["sections"], {"research": [{"id": "example-lab", "bullets": ["example-lab.code~long"]}],
                                             "skills": [{"id": "sk-programming"}]})
        self.assertEqual(saved["contact"], {"phone": False})
        with self.assertRaises(edit.EditError):
            edit.save_selection(self.db, "my-job", sel)            # exists
        edit.save_selection(self.db, "my-job", sel, overwrite=True)
        with self.assertRaises(edit.EditError):
            edit.save_selection(self.db, "../x", sel)
        self.assertEqual(core.check(core.DB(self.dst))[0], [])
        tex = core.build_tex(core.DB(self.dst), saved)
        self.assertNotIn(r"\faPhone", tex)
        r = edit.save_template(self.db, "resume-base.tex", "no markers")
        self.assertEqual(len(r["warnings"]), 2)
        with self.assertRaises(edit.EditError):
            edit.save_template(self.db, "../meta.yaml", "x")


if __name__ == "__main__":
    unittest.main()
