"""Posting analysis: sections (required / preferred / responsibilities / other), taxonomy
concepts with their importance, degree / seniority signals, and the weighted BM25 query."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass, field

from .textutil import STOPWORDS, Taxonomy, normalize, stem, terms, tokenize

LEVELS = ("required", "preferred", "responsibility", "other", "ignore")
LEVEL_RANK = {"required": 4, "preferred": 3, "responsibility": 2, "other": 1, "ignore": 0}
QUERY_WEIGHT = {"required": 2.0, "preferred": 1.2, "responsibility": 1.0, "other": 0.4, "ignore": 0.0}

HEADING_PATTERNS = [
    ("preferred", r"prefer|nice[- ]to[- ]have|bonus|desired|desirable|plus(es)?\b|good to have|ideal(ly)?\b|"
                  r"extra credit|stand out|additional qualifications|it would be great"),
    ("required", r"requirement|required|minimum|basic qualifications|must[- ]have|qualifications|"
                 r"(might|may) be a (good |great )?fit|a (good |great )?fit if|"
                 r"what you (need|bring|have)|you (have|bring|are|will need)|skills|who you are|"
                 r"about you|what we('| a)re looking for|we('| a)re looking for|experience|competenc|"
                 r"education"),
    ("responsibility", r"responsibilit|what you('| wi)ll do|you will|the role|your role|duties|"
                       r"day[- ]to[- ]day|in this role|job description|what you('| wi)ll work on|the job|"
                       r"key activities|projects you"),
    ("ignore", r"benefit|perks|compensation|salary|pay range|equal opportunity|eeo|about us|"
               r"about the company|who we are|our company|our mission|life at|why join|"
               r"accommodation|privacy|how to apply|application process|location|culture|values"),
]
_HEAD_RES = [(lvl, re.compile(pat, re.I)) for lvl, pat in HEADING_PATTERNS]

LINE_PREFERRED = re.compile(r"\b(preferred|nice to have|a plus|is a plus|are a plus|bonus|ideally|"
                            r"desired|desirable|familiarity|exposure to|would be great)\b", re.I)
LINE_REQUIRED = re.compile(r"\b(required|must|minimum of|at least|requires?|necessary|essential)\b", re.I)

DEGREE_RES = {
    "phd": re.compile(r"\b(ph\.?\s?d\.?|doctorate|doctoral)\b", re.I),
    "masters": re.compile(r"\b(master'?s|m\.s\.|m\.sc|\bms\b|msc|m\.eng|meng)\b", re.I),
    "bachelors": re.compile(r"\b(bachelor'?s|b\.s\.|b\.a\.|bsc|b\.sc|\bbs\b|\bba\b|undergraduate degree|"
                            r"4-year degree|four-year degree)\b", re.I),
}
SENIORITY_RES = {
    "intern": re.compile(r"\b(intern|internship|co-op)\b", re.I),
    "new grad": re.compile(r"\b(new grad(uate)?s?|recent grad(uate)?s?|early career|university grad(uate)?)\b", re.I),
    "entry": re.compile(r"\b(entry[- ]level|junior|associate|level i\b|engineer i\b)", re.I),
    "mid": re.compile(r"\b(mid[- ]level|engineer ii\b|level ii\b)", re.I),
    "senior": re.compile(r"\b(senior|sr\.|staff|principal|lead\b|manager)\b", re.I),
}
YEARS_RE = re.compile(r"(\d{1,2})\s*\+?\s*(?:-|to|–)?\s*(\d{1,2})?\s*\+?\s*years?", re.I)


@dataclass
class Section:
    heading: str
    level: str
    text: str


@dataclass
class ConceptHit:
    key: str
    label: str
    level: str
    count: int = 0
    surfaces: list[str] = field(default_factory=list)


@dataclass
class JobAnalysis:
    sections: list[Section]
    concepts: dict[str, ConceptHit]
    query: dict[str, float]                 # stemmed term -> weight
    degrees: list[str]
    seniority: list[str]
    years: list[str]
    salient_terms: list[str]
    sections_detected: bool
    ai_terms: list[str] = field(default_factory=list)

    def by_level(self, level: str) -> list[ConceptHit]:
        return sorted((c for c in self.concepts.values() if c.level == level), key=lambda c: (-c.count, c.key))

    def to_dict(self) -> dict:
        d = asdict(self)
        d["sections"] = [{"heading": s.heading, "level": s.level, "chars": len(s.text)} for s in self.sections]
        return d


def _is_heading(line: str) -> bool:
    s = line.strip()
    if not s or len(s) > 80 or s.startswith(("-", "*", "•", "·")):
        return False
    if s.startswith("#"):
        return True
    words = s.rstrip(":").split()
    if s.endswith(":") and len(words) <= 10:
        return True
    if len(words) <= 9 and not s.endswith((".", ",", ";")):
        letters = [c for c in s if c.isalpha()]
        if letters and (s.isupper() or sum(w[0].isupper() for w in words if w[0].isalpha()) >= max(1, len(words) - 2)):
            return any(rx.search(s) for _, rx in _HEAD_RES)
    return False


def classify_heading(heading: str) -> str:
    for lvl, rx in _HEAD_RES:
        if rx.search(heading):
            return lvl
    return "other"


def split_sections(text: str) -> list[Section]:
    sections: list[Section] = [Section("(intro)", "other", "")]
    for line in normalize(text).split("\n"):
        if _is_heading(line):
            head = line.strip().lstrip("#").strip().rstrip(":")
            sections.append(Section(head, classify_heading(head), ""))
        else:
            sections[-1].text += line + "\n"
    return [s for s in sections if s.text.strip() or s.heading != "(intro)"]


def _line_level(line: str, section_level: str) -> str:
    if section_level in ("required", "responsibility", "other"):
        if LINE_PREFERRED.search(line) and not LINE_REQUIRED.search(line):
            return "preferred"
    if section_level in ("responsibility", "other") and LINE_REQUIRED.search(line):
        return "required"
    return section_level


def analyze(text: str, tax: Taxonomy, extra_terms: list[str] | None = None) -> JobAnalysis:
    sections = split_sections(text)
    detected = any(s.level in ("required", "preferred") for s in sections)
    concepts: dict[str, ConceptHit] = {}
    query: Counter = Counter()

    for sec in sections:
        sec_level = sec.level
        if not detected and sec_level == "other":
            sec_level = "required"      # no structure found: treat everything as requirements
        for line in sec.text.split("\n"):
            if not line.strip():
                continue
            lvl = _line_level(line, sec_level)
            if lvl == "ignore":
                continue
            for t in terms(line):
                query[t] += QUERY_WEIGHT[lvl]
            for m in tax.find(line):
                hit = concepts.get(m.concept)
                if hit is None:
                    hit = concepts[m.concept] = ConceptHit(m.concept, tax.label(m.concept), lvl)
                elif LEVEL_RANK[lvl] > LEVEL_RANK[hit.level]:
                    hit.level = lvl
                hit.count += 1
                if m.surface not in hit.surfaces:
                    hit.surfaces.append(m.surface)
        # heading words count a little too
        for t in terms(sec.heading):
            query[t] += 0.2

    for phrase in extra_terms or []:
        for m in tax.find(phrase):
            concepts.setdefault(m.concept, ConceptHit(m.concept, tax.label(m.concept), "required", 1, [m.surface]))
        for t in terms(phrase):
            query[t] += QUERY_WEIGHT["required"]

    # responsibilities -> treat as "other" mentions for boosts (still in the query)
    full = normalize(text)
    degrees = [k for k, rx in DEGREE_RES.items() if rx.search(full)]
    seniority = [k for k, rx in SENIORITY_RES.items() if rx.search(full)]
    years = sorted({m.group(0).strip() for m in YEARS_RE.finditer(full)
                    if int(m.group(1)) < 25})

    # salient terms not explained by the taxonomy (informational)
    covered = set()
    for c in concepts.values():
        for s in c.surfaces:
            covered.update(stem(t) for t in tokenize(s))
    salient = [t for t, w in query.most_common(80)
               if t not in covered and t not in STOPWORDS and len(t) > 2 and not t.isdigit()][:25]

    return JobAnalysis(sections=sections, concepts=concepts, query=dict(query), degrees=degrees,
                       seniority=seniority, years=years, salient_terms=salient,
                       sections_detected=detected, ai_terms=list(extra_terms or []))
