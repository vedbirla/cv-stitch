"""Scoring: BM25 of every bullet variant against the weighted posting query, plus taxonomy
boosts (required > preferred > mention), priority and recency."""
from __future__ import annotations

import datetime as _dt
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Optional

from .analyze import JobAnalysis
from .models import Entry, ResumeDB, Rules, Scoring, parse_date
from .textutil import MATH_RE, Taxonomy, terms


class BM25:
    """Okapi BM25 over a small in-memory corpus (one document per bullet variant)."""

    def __init__(self, docs: list[list[str]], k1: float = 1.2, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tfs = [Counter(d) for d in docs]
        self.lens = [len(d) for d in docs]
        self.n = len(docs)
        self.avgdl = (sum(self.lens) / self.n) if self.n else 0.0
        df: Counter = Counter()
        for tf in self.tfs:
            df.update(tf.keys())
        self.idf = {t: math.log(1 + (self.n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def score(self, query: dict[str, float], i: int) -> float:
        tf, dl = self.tfs[i], self.lens[i]
        if not dl:
            return 0.0
        norm = self.k1 * (1 - self.b + self.b * dl / (self.avgdl or 1))
        s = 0.0
        for term, qw in query.items():
            f = tf.get(term)
            if f:
                s += qw * self.idf.get(term, 0.0) * f * (self.k1 + 1) / (f + norm)
        return s


def visible_len(text: str) -> int:
    """Approximate printed width in characters (math collapsed, commands removed)."""
    t = MATH_RE.sub(lambda m: re.sub(r"\\[a-zA-Z]+|[{}^_]", "", m.group(1)).replace(" ", "") + " ", text)
    return len(t)


def estimate_lines(text: str, chars_per_line: int) -> int:
    return max(1, math.ceil(visible_len(text) / max(20, chars_per_line)))


@dataclass
class VariantScore:
    index: int
    text: str
    lines: int
    total: float
    parts: dict[str, float]
    concepts: list[str]


@dataclass
class BulletScore:
    label: Optional[str]
    links: dict
    entry_id: str
    bullet_id: str
    section: str
    always: bool
    order: int                     # position in the database
    variants: list[VariantScore]
    best: VariantScore = field(init=False)

    def __post_init__(self):
        self.best = max(self.variants, key=lambda v: (v.total, -v.index))

    @property
    def score(self) -> float:
        return self.best.total


@dataclass
class EntryScore:
    entry: Entry
    section: str
    bonus: float                   # header-level relevance (skills, role, org)
    concepts: list[str]
    bullets: list[BulletScore]
    score: float = 0.0             # aggregate of best bullets


def _concept_value(concepts: set[str], job: JobAnalysis, sc: Scoring) -> float:
    v = 0.0
    for c in concepts:
        hit = job.concepts.get(c)
        if not hit:
            continue
        v += {"required": sc.required_boost, "preferred": sc.preferred_boost}.get(hit.level, sc.mention_boost)
    return min(v, sc.concept_cap)


def recency_factor(entry: Entry, today: _dt.date, half_life: float) -> float:
    end = parse_date(entry.end, today) if entry.end else (parse_date(entry.start, today) if entry.start else None)
    if end is None:
        return 0.5
    age = max(0.0, (today - end).days / 365.25)
    return 0.5 ** (age / max(0.1, half_life))


def score_db(db: ResumeDB, job: JobAnalysis, tax: Taxonomy, rules: Rules,
             today: Optional[_dt.date] = None) -> list[EntryScore]:
    today = today or _dt.date.today()
    sc = rules.scoring
    width = rules.layout.chars_per_line - rules.layout.bullet_indent_chars

    # corpus: one doc per (bullet, variant)
    docs, index = [], []
    for sec, entry in db.iter_entries():
        for bi, b in enumerate(entry.bullets):
            for vi, text in enumerate(b.all_texts()):
                docs.append(terms(f"{b.label or ''} {text} " + " ".join(b.keywords) + " " + " ".join(b.tags)))
                index.append((entry.id, b.id, vi))
    bm = BM25(docs, sc.bm25_k1, sc.bm25_b)
    raw = {key: bm.score(job.query, i) for i, key in enumerate(index)}
    top = max(raw.values(), default=0.0) or 1.0

    out: list[EntryScore] = []
    for sec, entry in db.iter_entries():
        sw = rules.section_weights.get(sec, 1.0)
        rec = sc.recency_weight * recency_factor(entry, today, sc.recency_half_life_years)
        header_text = " ".join(filter(None, [entry.role, entry.org, entry.subtitle, *entry.skills, *entry.tags]))
        e_concepts = tax.concepts_in(header_text) & set(job.concepts)
        bonus = sw * 0.5 * _concept_value(e_concepts, job, sc)
        bscores = []
        for bi, b in enumerate(entry.bullets):
            kw_concepts = tax.concepts_in(" ".join(b.keywords + b.tags))
            prio = sc.priority_weight * (b.priority - 3) / 2 + sc.priority_weight * (entry.priority - 3) / 4
            variants = []
            lab = f"{b.label}: " if b.label else ""
            line_counts = [estimate_lines(lab + t, width) for t in b.all_texts()]
            for vi, text in enumerate(b.all_texts()):
                concepts = (tax.concepts_in(lab + text) | kw_concepts)
                matched = sorted(concepts & set(job.concepts))
                parts = {
                    "bm25": sc.bm25_weight * raw[(entry.id, b.id, vi)] / top,
                    "concepts": _concept_value(concepts, job, sc),
                    "priority": prio,
                    "recency": rec,
                    "length": -sc.variant_length_penalty * (line_counts[vi] - min(line_counts)),
                }
                total = sw * sum(parts.values())
                variants.append(VariantScore(vi, text, line_counts[vi], round(total, 4),
                                             {k: round(v, 4) for k, v in parts.items()}, matched))
            bscores.append(BulletScore(b.label, b.links, entry.id, b.id, sec, b.always, bi, variants))
        best = sorted((x.score for x in bscores), reverse=True)[: rules.max_bullets_per_entry]
        agg = bonus + sum(s * w for s, w in zip(best, (1.0, 0.8, 0.6, 0.5, 0.4, 0.3)))
        out.append(EntryScore(entry, sec, round(bonus, 4), sorted(e_concepts), bscores, round(agg, 4)))
    return out
