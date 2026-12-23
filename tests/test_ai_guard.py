"""AI hooks are off by default; the fact guard is deterministic and testable offline."""
import yaml

from cv_stitch.ai import extract_requirements, fact_guard, suggest_variants
from cv_stitch.analyze import analyze
from cv_stitch.score import score_db


class FakeProvider:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def complete(self, system, prompt, max_tokens=2000):
        self.calls.append((system, prompt))
        return self.reply


def test_fact_guard(tax):
    orig = "Wrote Python scripts that cut test time from 40 to 12 minutes."
    assert fact_guard(orig, "Automated testing in Python, cutting time from 40 to 12 minutes.", "", tax) is None
    assert "numbers" in fact_guard(orig, "Cut test time by 70% using Python.", "", tax)
    assert "skills" in fact_guard(orig, "Wrote Python and Kubernetes scripts, 40 to 12 minutes.", "", tax)


def test_extract_requirements_parses_json():
    p = FakeProvider('Sure! {"required": ["Python", "lab work"], "preferred": ["vacuum systems"]}')
    assert extract_requirements(p, "posting") == ["Python", "lab work", "vacuum systems"]
    assert "<posting>" in p.calls[0][1]


def test_suggest_variants_writes_review_file_only(db, rules, tax, ds_text, tmp_path):
    before = db.model_dump()
    job = analyze(ds_text, tax)
    scores = score_db(db, job, tax, rules)
    reply = ('{"suggestions": [{"bullet_id": "pa-sql", "variants": ['
             '"Built SQL and pandas ETL data pipelines merging four data sources into one analytics table used by two product teams.",'
             '"Built Spark pipelines for 10 teams."]}]}')
    path = suggest_variants(FakeProvider(reply), db, scores, job, ds_text, tax, tmp_path / "s.yaml")
    data = yaml.safe_load(path.read_text())
    statuses = [v["status"] for v in data["suggestions"][0]["variants"]]
    assert statuses[0] == "pending review" and statuses[1].startswith("rejected")
    assert db.model_dump() == before
