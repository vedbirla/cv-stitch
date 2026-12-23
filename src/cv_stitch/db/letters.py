"""Cover letters from the database: list letters and blocks, and build a letter .tex from chosen blocks.

A letter section (meta.yaml `sections.<name>.style: letter`) holds one file per approved letter. Each bullet is one
paragraph ("block") of LaTeX copied from the letter, with `block:` opening | why-company | experience | closing.
The entry's `job:` names the company and role the blocks were written for (`role_forms`: every way the role is
written in the letter, longest first). Building a letter for another company/role swaps those names in.
"""
from __future__ import annotations

import re

from .core import DB, BLOCK_TYPES, effective, tex_escape

DEFAULT_TEMPLATE = "templates/cover-letter-base.tex"


def letter_entries(db: DB):
    for sec, path, e in db.entries():
        if db.is_letter_section(sec):
            yield sec, path, e


def list_letters(db: DB) -> dict:
    letters, blocks = [], []
    for sec, path, e in letter_entries(db):
        job = e.get("job") or {}
        bl = [b for b in e.get("bullets") or [] if b.get("block")]
        item = {"id": e.get("id"), "section": sec, "file": str(path.relative_to(db.root)),
                "title": effective(e.get("title")), "tags": e.get("tags") or [], "job": job,
                "facts": [{"key": f.get("key"), "value": effective(f.get("value")), "source": f.get("source")}
                          for f in e.get("facts") or [] if isinstance(f, dict)],
                "notes": e.get("notes") or [], "blocks": [b["id"] for b in bl]}
        letters.append(item)
        for b in bl:
            blocks.append({"id": b["id"], "letter": e.get("id"), "block": b.get("block"),
                           "text": effective(b.get("text")), "source": b.get("source"),
                           "tags": b.get("tags") or e.get("tags") or [],
                           "company": job.get("company"), "role": job.get("role")})
    order = {t: i for i, t in enumerate(BLOCK_TYPES)}
    blocks.sort(key=lambda b: (order.get(b["block"], 99), b["letter"]))
    return {"letters": letters, "blocks": blocks, "block_types": list(BLOCK_TYPES)}


def _possessive(name: str) -> str:
    return name + ("'" if name.endswith("s") else "'s")


def retarget(text: str, job: dict, company: str | None, role: str | None) -> str:
    """Swap the letter's own company / role names for new ones (plain text in, LaTeX-escaped)."""
    old_c = (job or {}).get("company")
    if company and old_c and company != old_c:
        new = tex_escape(company)
        # possessives first: "Acme's" / "Acme Widgets'" -> "<New>'s" (or "<News>'" when the new name ends in s)
        text = re.sub(re.escape(old_c) + r"(?:'s|')(?![A-Za-z])", lambda _m: _possessive(new), text)
        text = re.sub(r"(?<![A-Za-z])" + re.escape(old_c) + r"(?![A-Za-z])", lambda _m: new, text)
    forms = list((job or {}).get("role_forms") or [])
    if (job or {}).get("role") and job["role"] not in forms:
        forms.append(job["role"])
    if role and forms and role not in forms:
        new = tex_escape(role)
        pat = "|".join(re.escape(f) for f in sorted(forms, key=len, reverse=True))
        text = re.sub(r"(?<![A-Za-z])(?:" + pat + r")(?![A-Za-z])", lambda _m: new, text)
    return text


def build_letter(db: DB, req: dict) -> dict:
    """req: {letter: <entry id>} and/or {blocks: [block ids in order]}, plus optional company, role, date,
    template. Returns {tex, warnings, blocks}."""
    entries = {e.get("id"): e for _s, _p, e in letter_entries(db)}
    bmap = {}
    for e in entries.values():
        for b in e.get("bullets") or []:
            bmap[b.get("id")] = (e, b)
    ids = list(req.get("blocks") or [])
    if not ids and req.get("letter"):
        e = entries.get(req["letter"])
        if not e:
            raise ValueError(f"unknown letter {req['letter']!r}")
        ids = [b["id"] for b in e.get("bullets") or [] if b.get("block")]
    if not ids:
        raise ValueError("choose a letter or at least one block")
    company = (req.get("company") or "").strip() or None
    role = (req.get("role") or "").strip() or None
    warnings, paras = [], []
    for bid in ids:
        if bid not in bmap:
            raise ValueError(f"unknown block {bid!r}")
        e, b = bmap[bid]
        job = e.get("job") or {}
        paras.append(retarget(effective(b["text"]), job, company, role))
        if b.get("block") == "closing" and company and company != job.get("company"):
            warnings.append(f"{bid}: this closing was written for {job.get('company')}; check its location / "
                            "start date / citizenship line (cover-letters/RULES.md: location only if confirmed).")
    companies = {(bmap[b][0].get("job") or {}).get("company") for b in ids}
    if len(companies) > 1 and not company:
        warnings.append("blocks come from letters for different companies: " + ", ".join(sorted(map(str, companies)))
                        + ". Set Company and Role so the names match.")
    tpl_rel = req.get("template") or DEFAULT_TEMPLATE
    tpl = (db.root / tpl_rel).resolve()
    if db.root not in tpl.parents or not tpl.exists():
        raise ValueError(f"template not found: {tpl_rel}")
    contact = next((e for s, _p, e in db.entries() if s == "contact"), {})
    facts = {f["key"]: effective(f["value"]) for f in contact.get("facts") or [] if isinstance(f, dict)}
    links = {(ln.get("label") or "").lower(): ln for ln in contact.get("links") or []}
    li = next((ln for k, ln in links.items() if "linkedin" in k), {"url": "", "label": ""})
    web = next((ln for k, ln in links.items() if "github.io" in k or "website" in k), {"url": "", "label": ""})
    date = (req.get("date") or "").strip()
    fill = {"<<NAME>>": tex_escape(str(facts.get("name") or effective(contact.get("title")) or "")),
            "<<PHONE>>": tex_escape(str(facts.get("phone") or "")), "<<EMAIL>>": str(facts.get("email") or ""),
            "<<LINKEDIN_URL>>": li.get("url", ""), "<<LINKEDIN_LABEL>>": tex_escape(li.get("label") or ""),
            "<<WEBSITE_URL>>": web.get("url", ""), "<<WEBSITE_LABEL>>": tex_escape(web.get("label") or ""),
            "<<DATE_LINE>>": (tex_escape(date) + "\n\n") if date else "",
            "<<BODY>>": "\n\n".join(paras)}
    tex = tpl.read_text(encoding="utf-8")
    for k, v in fill.items():
        tex = tex.replace(k, v)
    # file name (RULES: "<Company> <Role>.tex"): the approved letter's own name when nothing was retargeted
    jobs = [bmap[b][0].get("job") or {} for b in ids]
    same = len({j.get("company") for j in jobs}) == 1 and jobs[0].get("file") \
        and company in (None, jobs[0].get("company")) and role in (None, jobs[0].get("role"))
    if same:
        filename = re.sub(r"\.tex$", "", str(jobs[0]["file"]))
    else:
        filename = suggested_filename(company or jobs[0].get("company"), role or jobs[0].get("role"))
    return {"tex": tex, "warnings": warnings, "blocks": ids, "filename": filename}


def suggested_filename(company: str | None, role: str | None, fallback: str = "cover-letter") -> str:
    """RULES.md: "<Company> <Role>.tex". Characters that are unsafe in file names are dropped."""
    name = " ".join(x for x in (company, role) if x)
    name = re.sub(r"[^A-Za-z0-9 ._()-]+", " ", name)
    name = re.sub(r"\s+", " ", name).strip()
    return name or fallback
