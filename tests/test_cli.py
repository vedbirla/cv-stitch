from cv_stitch.cli import main, slugify

from .conftest import EX


def test_slugify():
    assert slugify("Acme Corp — Data Scientist (New Grad)") == "acme-corp-data-scientist-new-grad"


def test_cli_end_to_end_no_tex(tmp_path):
    out = tmp_path / "run"
    rc = main(["--text", str(EX / "postings" / "data-scientist-new-grad.txt"), "--db", str(EX / "resume.yaml"),
               "--rules", str(EX / "rules.yaml"), "--out", str(out), "--engine", "none", "--today", "2026-12-01"])
    assert rc == 0
    for f in ("resume.tex", "report.md", "job.json"):
        assert (out / f).exists()
    rep = (out / "report.md").read_text()
    assert "## Coverage" in rep and "Required" in rep and "## Not chosen" in rep


def test_cli_is_deterministic(tmp_path):
    args = ["--text", str(EX / "postings" / "hardware-test-rnd.txt"), "--db", str(EX / "resume.yaml"),
            "--rules", str(EX / "rules.yaml"), "--engine", "none", "--today", "2026-12-01"]
    main(args + ["--out", str(tmp_path / "a")])
    main(args + ["--out", str(tmp_path / "b")])
    assert (tmp_path / "a" / "resume.tex").read_text() == (tmp_path / "b" / "resume.tex").read_text()
