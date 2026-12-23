"""Text normalisation, tokenisation, light stemming and the skills taxonomy matcher.

Everything here is deterministic plain Python.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Iterable, Optional

import yaml

# Tokens keep '+', '#' suffixes (c++, c#) and internal dots (node.js, 3.5).
TOKEN_RE = re.compile(r"[a-z0-9]+(?:\.[a-z0-9]+)*[+#]*")
MATH_RE = re.compile(r"\\\((.*?)\\\)", re.S)
LATEX_CMD_RE = re.compile(r"\\[a-zA-Z]+")

STOPWORDS = frozenset("""
a about above after again against all also am an and any are as at be because been before being
below between both but by can could did do does doing down during each etc few for from further
had has have having he her here hers herself him himself his how i if in into is it its itself
just me more most my myself no nor not now of off on once only or other our ours ourselves out
over own same she should so some such than that the their theirs them themselves then there these
they this those through to too under until up very was we were what when where which while who
whom why will with would you your yours yourself yourselves us via within across using use used
able well new work working including include includes e.g i.e per strong excellent good great
experience experienced year years plus ideal ideally candidate candidates role team teams
""".split())


def normalize(text: str) -> str:
    """NFKC, unify quotes/dashes, collapse whitespace (keeps case)."""
    text = unicodedata.normalize("NFKC", text or "")
    text = (text.replace("’", "'").replace("‘", "'").replace("“", '"')
            .replace("”", '"').replace("–", "-").replace("—", "-")
            .replace(" ", " "))
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def plain(text: str) -> str:
    """Strip resume markup (inline math, LaTeX commands) to plain words for matching."""
    text = MATH_RE.sub(lambda m: " " + LATEX_CMD_RE.sub(" ", m.group(1)) + " ", text)
    return text


def tokenize(text: str) -> list[str]:
    return TOKEN_RE.findall(normalize(plain(text)).lower())


def stem(tok: str) -> str:
    """Very small suffix stripper (good enough for BM25 on short bullets)."""
    if len(tok) <= 3 or not tok.isalpha():
        return tok
    for suf, rep in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if tok.endswith(suf) and len(tok) - len(suf) >= 3:
            if suf == "s" and tok.endswith("ss"):
                return tok
            if suf == "es" and not re.search(r"(ch|sh|x|z|ss)es$", tok):
                continue
            base = tok[: -len(suf)] + rep
            if suf in ("ing", "ed") and len(base) > 3 and base[-1] == base[-2] and base[-1] not in "lsz":
                base = base[:-1]
            return base
    return tok


def terms(text: str) -> list[str]:
    """Tokens -> stemmed, stop-word-free terms (BM25 vocabulary)."""
    return [stem(t) for t in tokenize(text) if t not in STOPWORDS and len(t) > 1 or t in ("c", "r")]


# --------------------------------------------------------------------------- taxonomy

@dataclass
class Concept:
    key: str
    label: str
    category: str = ""
    phrases: list[tuple[str, ...]] = field(default_factory=list)   # lower-case token tuples
    abbrevs: list[str] = field(default_factory=list)                # matched case-sensitively


@dataclass
class Match:
    concept: str
    start: int   # token index (or char index for abbreviation hits)
    surface: str


class Taxonomy:
    """canonical skill -> synonyms / abbreviations, matched on token sequences."""

    def __init__(self, data: dict):
        self.concepts: dict[str, Concept] = {}
        self._first: dict[str, list[tuple[tuple[str, ...], str]]] = {}
        self._abbrev_res: list[tuple[re.Pattern, str]] = []
        for key, spec in (data or {}).items():
            spec = spec or {}
            c = Concept(key=str(key), label=spec.get("label") or str(key),
                        category=spec.get("category", ""))
            c.abbrevs = [str(a) for a in spec.get("abbrevs") or []]
            # a key that is also an abbreviation (go, r, c) is matched case-sensitively only
            keys = [] if str(key).lower() in {a.lower() for a in c.abbrevs} else [str(key)]
            for phrase in [*keys, *(spec.get("synonyms") or [])]:
                toks = tuple(stem(t) for t in tokenize(str(phrase)))
                if toks and toks not in c.phrases:
                    c.phrases.append(toks)
            c.abbrevs = [str(a) for a in spec.get("abbrevs") or []]
            self.concepts[c.key] = c
            for toks in c.phrases:
                self._first.setdefault(toks[0], []).append((toks, c.key))
            for ab in c.abbrevs:
                self._abbrev_res.append(
                    (re.compile(r"(?<![A-Za-z0-9])" + re.escape(ab) + r"(?![A-Za-z0-9+#&])"), c.key))
        for lst in self._first.values():
            lst.sort(key=lambda x: -len(x[0]))   # longest phrase first

    @classmethod
    def load(cls, extra: Optional[str | Path] = None) -> "Taxonomy":
        data = yaml.safe_load(resources.files("cv_stitch").joinpath("taxonomy.yaml").read_text("utf-8"))
        if extra:
            with open(extra, encoding="utf-8") as fh:
                data.update(yaml.safe_load(fh) or {})
        return cls(data)

    def label(self, key: str) -> str:
        c = self.concepts.get(key)
        return c.label if c else key

    def find(self, text: str) -> list[Match]:
        """All concept hits in text (longest-match, non-overlapping, plural-insensitive)."""
        orig = tokenize(text)
        toks = [stem(t) for t in orig]
        out: list[Match] = []
        i = 0
        while i < len(toks):
            hit = None
            for phrase, key in self._first.get(toks[i], ()):
                if tuple(toks[i:i + len(phrase)]) == phrase:
                    hit = (phrase, key)
                    break
            if hit:
                out.append(Match(hit[1], i, " ".join(orig[i:i + len(hit[0])])))
                i += len(hit[0])
            else:
                i += 1
        raw = normalize(plain(text))
        for rx, key in self._abbrev_res:
            for m in rx.finditer(raw):
                out.append(Match(key, -1 - m.start(), m.group(0)))
        return out

    def concepts_in(self, text: str) -> set[str]:
        return {m.concept for m in self.find(text)}

    def canonical(self, phrase: str) -> Optional[str]:
        """Map a single phrase (e.g. a skills-list item) to a concept key, if any."""
        hits = self.find(phrase)
        return hits[0].concept if hits else None


def concepts_of(tax: Taxonomy, texts: Iterable[str]) -> set[str]:
    found: set[str] = set()
    for t in texts:
        found |= tax.concepts_in(t)
    return found
