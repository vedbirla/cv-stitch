"""cv-stitch: tailor a LaTeX resume to a job posting, deterministically."""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import re
import sys
from pathlib import Path

from . import __version__
from .analyze import analyze
from .fetch import get_posting, load_file
from .models import check_rule_ids, load_db, load_rules
from .render import find_engine, render_and_fit
from .report import build_report
from .score import score_db
from .select import select
from .textutil import Taxonomy


def slugify(text: str, fallback: str = "job") -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:60].strip("-") or fallback


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cv-stitch", description=__doc__)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--job", help="job posting URL, or a local .txt/.md/.html file")
    src.add_argument("--text", help="local file with the pasted posting text")
    p.add_argument("--db", required=True, help="resume.yaml")
    p.add_argument("--rules", help="rules.yaml (defaults apply if omitted)")
    p.add_argument("--out", help="output directory (default runs/<slug>/)")
    p.add_argument("--taxonomy", help="extra taxonomy YAML merged over the built-in one")
    p.add_argument("--template", help="custom Jinja2 LaTeX template")
    p.add_argument("--engine", default="auto", choices=["auto", "latexmk", "pdflatex", "tectonic", "none"])
    p.add_argument("--tex-bin", help="explicit path to a TeX engine binary")
    p.add_argument("--cache-dir", default=".cache/postings", help="posting cache (default .cache/postings)")
    p.add_argument("--refresh", action="store_true", help="ignore the posting cache")
    p.add_argument("--today", help="YYYY-MM-DD used for recency (default: today) for reproducible runs")
    p.add_argument("--ai-extract", action="store_true",
                   help="(opt-in) ask the AI provider for requirements when heuristics find too few")
    p.add_argument("--ai-suggest", action="store_true",
                   help="(opt-in) write AI-suggested bullet rewordings to suggestions.review.yaml")
    p.add_argument("--ai-provider", default="claude")
    p.add_argument("--ai-model", default=None)
    p.add_argument("--version", action="version", version=__version__)
    return p


def run(args: argparse.Namespace) -> int:
    db = load_db(args.db)
    rules = load_rules(args.rules)
    tax = Taxonomy.load(args.taxonomy)
    warnings = check_rule_ids(db, rules)
    today = _dt.date.fromisoformat(args.today) if args.today else _dt.date.today()

    post = load_file(args.text) if args.text else get_posting(args.job, Path(args.cache_dir), args.refresh)
    if not post.text.strip():
        print("error: posting text is empty", file=sys.stderr)
        return 2
    out = Path(args.out) if args.out else Path("runs") / slugify(
        f"{post.company} {post.title}" if post.company else post.title or Path(post.source).stem)
    out.mkdir(parents=True, exist_ok=True)

    job = analyze(post.text, tax)
    provider = None
    if args.ai_extract or args.ai_suggest:
        from .ai import extract_requirements, get_provider, should_ai_extract
        provider = get_provider(args.ai_provider, args.ai_model)
        if args.ai_extract and should_ai_extract(job):
            job = analyze(post.text, tax, extra_terms=extract_requirements(provider, post.text))
            warnings.append("AI requirement extraction was used (opt-in).")

    scores = score_db(db, job, tax, rules, today)
    sel = select(db, scores, job, tax, rules)
    est = sel.lines(rules)
    engine = find_engine(args.engine, args.tex_bin)
    comp = render_and_fit(db, rules, sel, out, engine, Path(args.template) if args.template else None)
    est = sel.lines(rules)

    (out / "job.json").write_text(json.dumps({"posting": post.to_dict(), "analysis": job.to_dict()},
                                             indent=2, ensure_ascii=False), "utf-8")
    (out / "report.md").write_text(build_report(post, job, db, rules, tax, sel, comp, est, warnings), "utf-8")
    if args.ai_suggest and provider is not None:
        from .ai import suggest_variants
        suggest_variants(provider, db, scores, job, post.text, tax, out / "suggestions.review.yaml")

    pages = f"{comp.pages} page(s)" if comp.pages else "not compiled"
    print(f"wrote {out}/resume.tex ({pages}; engine: {comp.engine or 'none'}), report.md, job.json")
    for n in comp.notes + warnings:
        print("note:", n)
    return 0 if (comp.ok or comp.engine is None) else 1


def main(argv: list[str] | None = None) -> int:
    return run(build_parser().parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
