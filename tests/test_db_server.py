"""rdb ui server: every endpoint over real HTTP on 127.0.0.1 (a copy of the fixture DB). Stdlib only."""
import http.client
import json
import os
import shutil
import threading
import unittest

import yaml

from cv_stitch.db import core, server, texbuild

from .test_db_core import copy_fixture


class ServerCase(unittest.TestCase):
    engine = "none"  # fast: no TeX run; the compile path is covered by TestServerCompile

    @classmethod
    def setUpClass(cls):
        cls._old_env = os.environ.get("RDB_TEX_ENGINE")
        os.environ["RDB_TEX_ENGINE"] = cls.engine
        cls.tmp, cls.dst = copy_fixture()
        cls.httpd = server.make_server(cls.dst, port=0, quiet=True)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp)
        if cls._old_env is None:
            os.environ.pop("RDB_TEX_ENGINE", None)
        else:
            os.environ["RDB_TEX_ENGINE"] = cls._old_env

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=120)
        h = {"Host": f"127.0.0.1:{self.port}"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        h.update(headers or {})
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, dict(r.getheaders()), raw

    def get(self, path):
        st, _h, raw = self.req("GET", path)
        self.assertEqual(st, 200, raw[:300])
        return json.loads(raw)

    def post(self, path, body, status=200):
        st, _h, raw = self.req("POST", path, body)
        self.assertEqual(st, status, raw[:500])
        return json.loads(raw)


class TestServer(ServerCase):
    def test_binds_to_localhost_only(self):
        self.assertEqual(self.httpd.server_address[0], "127.0.0.1")

    def test_static_and_tree(self):
        st, h, raw = self.req("GET", "/")
        self.assertEqual(st, 200)
        self.assertIn(b"/static/app.js", raw)
        for f in ("app.js", "style.css"):
            self.assertEqual(self.req("GET", f"/static/{f}")[0], 200)
        t = self.get("/api/tree")
        names = [s["name"] for s in t["sections"]]
        self.assertEqual(names[:6], ["contact", "education", "skills", "research", "projects", "cover-letters"])
        lab = next(e for s in t["sections"] for e in s["entries"] if e["id"] == "example-lab")
        self.assertEqual(t["filter_tags"], ["quant", "software", "scicomp", "ml", "hardware", "nuclear", "research", "bio"])
        code = next(b for b in lab["bullets"] if b["id"] == "example-lab.code")
        self.assertEqual([v["id"] for v in code["variants"]], ["example-lab.code~long"])

    def test_presets_select_preview_download(self):
        self.assertEqual([p["name"] for p in self.get("/api/presets")], ["demo"])
        sel = self.get("/api/select?preset=demo")
        self.assertEqual(sel["sections"]["research"][0]["bullets"][1], {"id": "example-lab.code~long", "inline": False})
        self.assertIsNone(sel["sections"]["projects"][0]["bullets"])
        r = self.post("/api/preview", {"selection": sel, "name": "demo"})
        self.assertIsNone(r["engine"])
        self.assertIn("No TeX engine", r["message"])
        self.assertIn(r"\begin{document}", r["tex"])
        st, h, raw = self.req("GET", r["tex_url"] + "?download=demo")
        self.assertEqual(st, 200)
        self.assertIn('filename="demo.tex"', h["Content-Disposition"])
        self.assertEqual(raw.decode(), r["tex"])
        self.assertEqual(self.req("GET", "/api/select?preset=../meta")[0], 400)

    def test_save_selection(self):
        sel = self.get("/api/select?preset=demo")
        sel["sections"]["research"][0]["bullets"] = [{"id": "example-lab.align", "inline": False}]
        r = self.post("/api/selection/save", {"name": "from-ui", "selection": sel})
        self.assertEqual(r["file"], "selections/from-ui.yaml")
        self.assertEqual(core.load_yaml(self.dst / r["file"])["sections"]["research"],
                         [{"id": "example-lab", "bullets": ["example-lab.align"]}])
        self.post("/api/selection/save", {"name": "from-ui", "selection": sel}, status=400)  # exists

    def test_entry_get_save_runs_check(self):
        e = self.get("/api/entry?id=widget-tester")
        self.assertIn("# projects/widget-tester.yaml", e["yaml"])
        r = self.post("/api/entry/save", {"id": "widget-tester", "changes": {"fields": {"role": "Side Project"}}})
        self.assertTrue(r["result"]["changed"])
        self.assertEqual(r["check"]["errors"], [])
        self.assertIn("role: Side Project", (self.dst / "projects" / "widget-tester.yaml").read_text())
        r = self.post("/api/entry/save", {"id": "widget-tester", "changes": {"tags": ["sofware"]}})
        self.assertTrue(any("unknown tag 'sofware'" in x for x in r["check"]["errors"]))  # shown to the user
        self.post("/api/entry/save", {"id": "widget-tester", "changes": {"tags": ["software"]}})
        self.post("/api/entry/save", {"id": "nope", "changes": {}}, status=400)

    def test_new_entry_and_section(self):
        r = self.post("/api/section/new", {"name": "talks", "title": "Talks"})
        self.assertTrue(r["result"]["meta_updated"])
        r = self.post("/api/entry/new", {"section": "talks", "id": "demo-talk", "title": "Demo Talk", "tags": "research"})
        self.assertEqual(r["result"]["file"], "talks/demo-talk.yaml")
        self.assertEqual(r["check"]["errors"], [])
        self.assertIn("talks", [s["name"] for s in self.get("/api/tree")["sections"]])

    def test_conflicts_and_resolve(self):
        lab = next(e for s in self.get("/api/tree")["sections"] for e in s["entries"] if e["id"] == "example-lab")
        self.assertEqual([c["id"] for c in lab["conflicts"]], ["cf-lab-end"])  # -> the ⚠ badge in the tree
        c = self.get("/api/conflicts")
        self.assertEqual([x["id"] for x in c], ["cf-lab-end"])
        self.assertEqual(c[0]["candidates"][1]["source"], "alex-notes.md:L3")
        self.post("/api/resolve", {"id": "cf-lab-end", "candidate": 9}, status=400)
        r = self.post("/api/resolve", {"id": "cf-lab-end", "candidate": 2, "note": "notes are newer"})
        self.assertEqual(r["check"]["errors"], [])
        self.assertEqual(self.get("/api/conflicts"), [])
        allc = self.get("/api/conflicts?all=1")
        self.assertEqual((allc[0]["status"], allc[0]["chosen"]), ("resolved", 2))
        self.assertIn("resolution: notes are newer", allc[0]["note"])
        self.assertIn("# A hand-written comment", (self.dst / "research" / "example-lab.yaml").read_text())

    def test_template_view_edit(self):
        self.assertEqual(self.get("/api/templates"), ["cover-letter-base.tex", "resume-base.tex"])
        t = self.get("/api/template?name=resume-base.tex")
        r = self.post("/api/template", {"name": "resume-base.tex", "text": t["text"] + "% edited\n"})
        self.assertEqual(r["warnings"], [])
        self.assertTrue((self.dst / "templates" / "resume-base.tex").read_text().endswith("% edited\n"))
        self.post("/api/template", {"name": "../meta.yaml", "text": "x"}, status=400)

    def test_letters(self):
        L = self.get("/api/letters")
        self.assertEqual([x["id"] for x in L["letters"]], ["cl-acme-data-analyst"])
        self.assertEqual(len(L["blocks"]), 3)
        r = self.post("/api/letter/preview", {"letter": "cl-acme-data-analyst", "company": "Initech", "role": "Analyst",
                                              "date": "Jan 5, 2027"})
        self.assertIn("the Analyst role at Initech", r["tex"])
        self.assertEqual(r["filename"], "Initech Analyst")
        st, h, _raw = self.req("GET", r["tex_url"] + "?download=" + "Initech%20Analyst")
        self.assertIn('filename="Initech Analyst.tex"', h["Content-Disposition"])
        self.post("/api/letter/preview", {"blocks": []}, status=400)

    def test_security(self):
        st, _h, _ = self.req("GET", "/api/tree", headers={"Host": "evil.example:80"})
        self.assertEqual(st, 403)  # DNS-rebinding guard
        st, _h, _ = self.req("POST", "/api/resolve", {"id": "cf-lab-end", "candidate": 1},
                             headers={"Origin": "http://evil.example"})
        self.assertEqual(st, 403)  # cross-site POST refused
        st, _h, _ = self.req("POST", "/api/resolve", None, headers={"Content-Type": "text/plain"})
        self.assertEqual(st, 415)
        for p in ("/api/build/../../meta.yaml", "/api/build/0123456789abcdef/../x.tex", "/static/../server.py",
                  "/api/nope"):
            self.assertEqual(self.req("GET", p)[0], 404, p)


@unittest.skipUnless(texbuild.find_engine("auto")[0], "no TeX engine installed")
class TestServerCompile(ServerCase):
    engine = "auto"

    def test_preview_pdf_png_pages_fill(self):
        sel = self.get("/api/select?preset=demo")
        r = self.post("/api/preview", {"selection": sel, "name": "demo"})
        self.assertTrue(r["ok"], r.get("error"))
        self.assertEqual(r["pages"], 1)
        self.assertTrue(0 < r["fill"] < 1)
        st, h, raw = self.req("GET", r["pdf_url"] + "?download=demo")
        self.assertEqual(st, 200)
        self.assertTrue(raw.startswith(b"%PDF"))
        if r["pngs"]:
            self.assertTrue(self.req("GET", r["pngs"][0])[2].startswith(b"\x89PNG"))
        again = self.post("/api/preview", {"selection": sel, "name": "demo"})  # cached by content hash
        self.assertEqual(again["build"], r["build"])
        L = self.post("/api/letter/preview", {"letter": "cl-acme-data-analyst"})
        self.assertTrue(L["ok"], L.get("error"))
        self.assertEqual(L["pages"], 1)


if __name__ == "__main__":
    unittest.main()
