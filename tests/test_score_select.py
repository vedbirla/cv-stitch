import datetime as dt

from cv_stitch.analyze import analyze
from cv_stitch.models import Rules
from cv_stitch.score import BM25, estimate_lines, score_db
from cv_stitch.select import drop_lowest, select

TODAY = dt.date(2026, 12, 1)


def test_bm25_ranks_matching_doc_first():
    docs = [["python", "numpy"], ["solder", "pcb"], ["python", "python", "sql"], []]
    bm = BM25(docs)
    q = {"python": 1.0}
    s = [bm.score(q, i) for i in range(4)]
    assert s[2] > s[0] > 0 and s[1] == 0 and s[3] == 0
    # rarer term -> higher idf
    assert bm.idf["solder"] > bm.idf["python"]


def test_bm25_length_normalisation():
    bm = BM25([["x"] + ["filler"] * 20, ["x", "y"]])
    assert bm.score({"x": 1}, 1) > bm.score({"x": 1}, 0)


def test_estimate_lines():
    assert estimate_lines("a" * 100, 110) == 1
    assert estimate_lines("a" * 230, 110) == 3
    assert estimate_lines(r"short \(\lambda \approx 7\)", 110) == 1


def test_scores_prefer_relevant_bullets(db, rules, tax, ds_text, hw_text):
    ds = {b.bullet_id: b.score for es in score_db(db, analyze(ds_text, tax), tax, rules, TODAY) for b in es.bullets}
    hw = {b.bullet_id: b.score for es in score_db(db, analyze(hw_text, tax), tax, rules, TODAY) for b in es.bullets}
    assert ds["pa-forecast"] > ds["ws-build"]
    assert hw["ws-build"] > hw["pa-forecast"]


def _check(sel, rules):
    assert sel.lines(rules) <= rules.page_limit * rules.layout.lines_per_page + 1e-6
    for eid, bmap in sel.state.items():
        assert 1 <= len(bmap) <= rules.max_bullets_per_entry


def test_selection_respects_budget_and_rules(db, rules, tax, ds_text):
    job = analyze(ds_text, tax)
    sel = select(db, score_db(db, job, tax, rules, TODAY), job, tax, rules)
    _check(sel, rules)
    chosen = {b for bm in sel.state.values() for b in bm}
    assert "bw-automation" in chosen                 # must_include
    assert "bw-fixture" not in chosen                # never_include
    assert sum(1 for e in sel.state if sel.entries[e].section == "projects") <= 2
    assert "pa-forecast" in chosen


def test_selection_under_tight_budget(db, rules, tax, hw_text):
    tight = rules.model_copy(update={"layout": rules.layout.model_copy(update={"lines_per_page": 38})})
    job = analyze(hw_text, tax)
    sel = select(db, score_db(db, job, tax, tight, TODAY), job, tax, tight)
    _check(sel, tight)
    assert "bw-automation" in {b for bm in sel.state.values() for b in bm}
    full = select(db, score_db(db, job, tax, rules, TODAY), job, tax, rules)
    assert sum(len(b) for b in sel.state.values()) < sum(len(b) for b in full.state.values())


def test_drop_lowest_never_drops_forced(db, rules, tax, ds_text):
    job = analyze(ds_text, tax)
    sel = select(db, score_db(db, job, tax, rules, TODAY), job, tax, rules)
    while drop_lowest(sel, rules):
        pass
    assert sel.state == {"exp-brightwater": {"bw-automation": sel.state["exp-brightwater"]["bw-automation"]}}


def test_skills_reordered(db, rules, tax, hw_text):
    job = analyze(hw_text, tax)
    sel = select(db, score_db(db, job, tax, rules, TODAY), job, tax, rules)
    hw_group = next(g for g in sel.skills if g["group"].startswith("Hardware"))
    names = [i["name"] for i in hw_group["items"]]
    assert names.index("Oscilloscopes") < names.index("SolidWorks")


def test_default_rules_work(db, tax, ds_text):
    r = Rules()
    job = analyze(ds_text, tax)
    sel = select(db, score_db(db, job, tax, r, TODAY), job, tax, r)
    _check(sel, r)
