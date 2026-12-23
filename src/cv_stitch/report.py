"""Per-run report (report.md): keyword coverage, chosen/dropped items with scores, page count."""
from __future__ import annotations

from .analyze import JobAnalysis
from .fetch import Posting
from .models import ResumeDB, Rules
from .render import CompileResult
from .select import Selection
from .textutil import Taxonomy


def _md(s: str) -> str:
    """Posting-derived strings are data: flatten and neutralise markdown/HTML."""
    s = " ".join(str(s or "").split())
    for ch in "`<>|[]*_":
        s = s.replace(ch, "\\" + ch)
    return s[:200]


def printed_concepts(db: ResumeDB, sel: Selection, tax: Taxonomy, rules: Rules) -> set[str]:
    texts = []
    for sec, items in sel.ordered(rules).items():
        for es, blist in items:
            e = es.entry
            texts += [e.org, e.role or "", e.subtitle or ""]
            for b, vi in blist:
                texts.append(f"{b.label or ''} {b.variants[vi].text}")
    for g in sel.skills:
        texts += [i["name"] for i in g["items"]]
    for ed in db.education:
        texts += [ed.degree, *ed.details, *ed.honors, *sel.coursework.get(ed.id, [])]
    texts += sel.top_coursework
    amap = {a.id: a for a in db.awards}
    texts += [amap[i].title + " " + (amap[i].description or "") for i in sel.awards]
    found: set[str] = set()
    for t in texts:
        found |= tax.concepts_in(t)
    return found


def db_concepts(db: ResumeDB, tax: Taxonomy) -> set[str]:
    found: set[str] = set()
    for _, e in db.iter_entries():
        for t in [e.org, e.role or "", *e.skills, *e.tags]:
            found |= tax.concepts_in(t)
        for b in e.bullets:
            for t in [*b.all_texts(), *b.keywords, *b.tags]:
                found |= tax.concepts_in(t)
    for g in db.skills:
        for i in g.items:
            found |= tax.concepts_in(i)
    for ed in db.education:
        for t in [ed.degree, *ed.coursework, *ed.details, *ed.honors]:
            found |= tax.concepts_in(t)
    for c in db.coursework:
        found |= tax.concepts_in(c)
    return found


def coverage(job: JobAnalysis, printed: set[str]) -> dict:
    out = {}
    for lvl in ("required", "preferred"):
        hits = job.by_level(lvl)
        m = [c for c in hits if c.key in printed]
        out[lvl] = {"matched": m, "missing": [c for c in hits if c.key not in printed],
                    "pct": round(100 * len(m) / len(hits), 1) if hits else None}
    w_total = 2 * len(job.by_level("required")) + len(job.by_level("preferred"))
    w_hit = 2 * len(out["required"]["matched"]) + len(out["preferred"]["matched"])
    out["weighted_pct"] = round(100 * w_hit / w_total, 1) if w_total else None
    return out


def build_report(post: Posting, job: JobAnalysis, db: ResumeDB, rules: Rules, tax: Taxonomy,
                 sel: Selection, comp: CompileResult, est_lines: float, warnings: list[str]) -> str:
    printed = printed_concepts(db, sel, tax, rules)
    have = db_concepts(db, tax)
    cov = coverage(job, printed)
    L = []
    L.append(f"# cv-stitch report: {_md(post.title) or '(untitled posting)'}\n")
    L.append(f"- Source: `{_md(post.source)}` ({post.kind})")
    if post.company:
        L.append(f"- Company: {_md(post.company)}")
    if post.location:
        L.append(f"- Location: {_md(post.location)}")
    L.append(f"- Degree words: {', '.join(job.degrees) or 'none found'}; seniority words: "
             f"{', '.join(job.seniority) or 'none found'}; years: {', '.join(_md(y) for y in job.years) or 'none'}")
    L.append(f"- Sections detected: " + (", ".join(f"{_md(s.heading)} → {s.level}" for s in job.sections)
                                          if job.sections else "none"))
    if not job.sections_detected:
        L.append("- No required/preferred headings found: every concept was treated as *required*.")
    if job.ai_terms:
        L.append(f"- AI-extracted extra requirements (opt-in hook): {', '.join(_md(t) for t in job.ai_terms)}")
    L.append("")
    L.append("## Coverage\n")
    pct = lambda v: "n/a" if v is None else f"{v}%"
    L.append(f"- Required: {pct(cov['required']['pct'])}  |  Preferred: {pct(cov['preferred']['pct'])}  |  "
             f"Weighted (required ×2): **{pct(cov['weighted_pct'])}**")
    L.append(f"- Pages: {comp.pages if comp.pages is not None else 'not compiled'} "
             f"(limit {rules.page_limit}); engine: {comp.engine or 'none'}; compile passes: {comp.iterations}"
             + (f"; measured free space on last page: {comp.free_lines:.1f} lines" if comp.free_lines is not None else ""))
    L.append(f"- Estimated lines: {est_lines:.1f} of {rules.page_limit * rules.layout.lines_per_page} "
             f"(fixed sections {sel.fixed_lines:.1f})")
    for n in comp.notes + warnings:
        L.append(f"- Note: {n}")
    L.append("")
    for lvl in ("required", "preferred"):
        L.append(f"### {lvl.title()} keywords\n")
        L.append("| keyword | in resume | in database | posting mentions |")
        L.append("|---|---|---|---|")
        for c in job.by_level(lvl):
            L.append(f"| {_md(c.label)} | {'yes' if c.key in printed else '**no**'} | "
                     f"{'yes' if c.key in have else 'no'} | {c.count} ({_md(', '.join(c.surfaces[:3]))}) |")
        if not job.by_level(lvl):
            L.append("| (none detected) | | | |")
        L.append("")
    other = [c for c in job.concepts.values() if c.level in ("responsibility", "other")]
    if other:
        L.append("Other mentions: " + ", ".join(
            f"{_md(c.label)}{'' if c.key in printed else ' (not in resume)'}" for c in sorted(other, key=lambda c: c.key)))
        L.append("")
    gaps = [c for c in job.concepts.values() if c.level in ("required", "preferred")
            and c.key in have and c.key not in printed]
    if gaps:
        L.append("**In your database but not printed:** " + ", ".join(_md(c.label) for c in gaps) +
                 " — consider must_include or a variant that mentions it.\n")
    if job.salient_terms:
        L.append("Frequent posting terms not covered by the taxonomy (consider adding to taxonomy.yaml): "
                 + ", ".join(_md(t) for t in job.salient_terms) + "\n")

    L.append("## Chosen\n")
    for sec, items in sel.ordered(rules).items():
        L.append(f"### {rules.section_titles.get(sec, sec)}\n")
        for es, blist in items:
            forced = " (forced)" if es.entry.id in sel.forced_entries else ""
            L.append(f"- **{es.entry.id}** — entry score {es.score:.2f}, header bonus {es.bonus:.2f}{forced}")
            for b, vi in blist:
                v = b.variants[vi]
                f = " forced" if (b.entry_id, b.bullet_id) in sel.forced_bullets else ""
                L.append(f"  - `{b.bullet_id}` v{vi} score {v.total:.2f} ({v.lines} line{'s' if v.lines > 1 else ''}"
                         f"{f}) bm25 {v.parts['bm25']:.2f} concepts {v.parts['concepts']:.2f} "
                         f"[{', '.join(v.concepts)}]")
        L.append("")
    L.append("## Not chosen\n")
    L.append("| id | entry | best score | lines | reason |")
    L.append("|---|---|---|---|---|")
    chosen = {(e, b) for e, bm in sel.state.items() for b in bm}
    after = {(d["entry"], d["id"]): d["reason"] for d in sel.dropped_after_compile}
    rows = []
    for (eid, bid), b in sel.bullets.items():
        if (eid, bid) in chosen:
            continue
        reason = after.get((eid, bid))
        if not reason:
            reason = ("max bullets per entry" if eid in sel.state and
                      len(sel.state[eid]) >= rules.max_bullets_per_entry else "page budget / lower value")
        rows.append((-b.score, eid, bid, b.best.lines, reason))
    for s, eid, bid, lines, reason in sorted(rows):
        L.append(f"| `{bid}` | {eid} | {-s:.2f} | {lines} | {reason} |")
    for x in sel.excluded:
        L.append(f"| `{x['id']}` | ({x['kind']}) | {x['score']:.2f} | | {x['reason']} |")
    L.append("")
    if comp.engine and not comp.ok:
        L.append("## TeX log (tail)\n\n```\n" + comp.log_tail[-2000:] + "\n```\n")
    return "\n".join(L) + "\n"
