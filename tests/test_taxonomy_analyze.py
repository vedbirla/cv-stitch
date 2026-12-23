from cv_stitch.analyze import analyze, classify_heading, split_sections
from cv_stitch.textutil import Taxonomy, stem, tokenize


def test_tokenize_keeps_cpp_and_dots():
    assert tokenize("C++, C#, Node.js and python3.") == ["c++", "c#", "node.js", "and", "python3"]


def test_synonyms_and_abbrevs(tax):
    assert tax.concepts_in("Strong python3 skills") == {"python"}
    assert "machine learning" in tax.concepts_in("Experience with ML pipelines")
    assert "machine learning" not in tax.concepts_in("add 5 ml of solvent")       # case-sensitive abbrev
    assert "go" not in tax.concepts_in("we go fast")
    assert "go" in tax.concepts_in("services written in Go")
    assert tax.concepts_in("Kubernetes (k8s)") == {"kubernetes"}
    assert "r" not in tax.concepts_in("R&D engineer")


def test_longest_match_and_plurals(tax):
    assert "statistical mechanics" in tax.concepts_in("Statistical Mechanics")
    assert "oscilloscope" in tax.concepts_in("used an oscilloscope")
    assert "data visualization" in tax.concepts_in("built a dashboard")


def test_custom_taxonomy():
    t = Taxonomy({"widgets": {"synonyms": ["gizmo", "doohickey"], "abbrevs": ["WG"]}})
    assert t.concepts_in("Gizmos and a WG") == {"widgets"}


def test_stem():
    assert stem("simulations") == stem("simulation")
    assert stem("running") == "run"


def test_headings_and_levels(tax, ds_text, hw_text):
    assert classify_heading("Preferred Qualifications") == "preferred"
    assert classify_heading("Minimum qualifications") == "required"
    assert classify_heading("What you'll do") == "responsibility"
    assert classify_heading("Benefits") == "ignore"
    secs = [(s.heading, s.level) for s in split_sections(hw_text)]
    assert ("BONUS POINTS", "preferred") in secs
    job = analyze(ds_text, tax)
    assert job.concepts["python"].level == "required"
    assert job.concepts["pytorch"].level == "preferred"
    assert job.concepts["docker"].level == "preferred"
    assert "bachelors" in job.degrees and "new grad" in job.seniority


def test_line_level_preferred_inside_required(tax):
    job = analyze("Requirements:\n- Python\n- Docker is a plus\n", tax)
    assert job.concepts["python"].level == "required"
    assert job.concepts["docker"].level == "preferred"


def test_unstructured_posting_treated_as_required(tax):
    job = analyze("We need someone who knows MATLAB and soldering.", tax)
    assert not job.sections_detected
    assert job.concepts["matlab"].level == "required"


def test_benefits_ignored(tax):
    job = analyze("Requirements:\n- Python\n\nBenefits:\n- free AWS credits\n", tax)
    assert "cloud" not in job.concepts
