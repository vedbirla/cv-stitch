"""Data model for the resume database (resume.yaml) and the rules file (rules.yaml).

Validated with pydantic.  ``python -m cv_stitch.models --schema`` prints the
JSON schema so editors can validate the YAML files as well.
"""
from __future__ import annotations

import datetime as _dt
import re
from pathlib import Path
from typing import Literal, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

DATE_RE = re.compile(r"^(\d{4})(?:-(\d{2}))?$")
ENTRY_SECTIONS = ("experience", "research", "projects", "leadership")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def parse_date(value: Optional[str], today: Optional[_dt.date] = None) -> Optional[_dt.date]:
    """'2024-06' -> date(2024, 6, 1); '2024' -> date(2024, 1, 1); 'present' -> today."""
    if value is None:
        return None
    v = str(value).strip().lower()
    if v in ("present", "now", "current", "ongoing"):
        return today or _dt.date.today()
    m = DATE_RE.match(v)
    if not m:
        raise ValueError(f"bad date {value!r}; use YYYY, YYYY-MM or 'present'")
    return _dt.date(int(m.group(1)), int(m.group(2) or 1), 1)


def _check_date(v: Optional[str]) -> Optional[str]:
    if v is not None:
        parse_date(v)
    return v


class Link(_Strict):
    label: str
    url: str


class Contact(_Strict):
    name: str
    email: Optional[str] = None
    phone: Optional[str] = None
    location: Optional[str] = None
    links: list[Link] = Field(default_factory=list)


class Bullet(_Strict):
    id: str
    label: Optional[str] = Field(None, description="Optional bold lead-in printed as 'Label: text'.")
    text: str = Field(description="Primary phrasing. Inline math may be written as \\( ... \\).")
    variants: list[str] = Field(default_factory=list,
                                description="Alternative phrasings of the SAME true fact.")
    tags: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list,
                                description="Extra matching terms (not printed).")
    priority: int = Field(3, ge=1, le=5, description="1 = filler, 3 = normal, 5 = flagship")
    always: bool = False
    links: dict[str, str] = Field(default_factory=dict,
                                  description="anchor text -> URL; first occurrence in the bullet becomes a link")

    def all_texts(self) -> list[str]:
        return [self.text, *self.variants]


class Entry(_Strict):
    id: str
    org: str
    role: Optional[str] = None
    location: Optional[str] = None
    start: Optional[str] = None
    end: Optional[str] = None
    dates_display: Optional[str] = Field(None, description="Exact date text to print; overrides start/end formatting.")
    subtitle: Optional[str] = Field(None, description="Optional second-line text printed instead of role.")
    link: Optional[str] = None
    tags: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    priority: int = Field(3, ge=1, le=5)
    always: bool = False
    bullets: list[Bullet] = Field(default_factory=list)

    @field_validator("start", "end")
    @classmethod
    def _v_dates(cls, v):
        return _check_date(v)


class Education(_Strict):
    id: str
    institution: str
    degree: str
    location: Optional[str] = None
    start: Optional[str] = None
    end: Optional[str] = None
    dates_display: Optional[str] = None
    gpa: Optional[str] = None
    honors: list[str] = Field(default_factory=list)
    details: list[str] = Field(default_factory=list)
    coursework: list[str] = Field(default_factory=list)

    @field_validator("start", "end")
    @classmethod
    def _v_dates(cls, v):
        return _check_date(v)


class SkillGroup(_Strict):
    group: str
    items: list[str]

    @field_validator("items")
    @classmethod
    def _balanced(cls, items):
        for it in items:
            if it.count("(") != it.count(")") or it.count("[") != it.count("]"):
                raise ValueError(f"skill item {it!r} has unbalanced brackets - in a YAML flow list "
                                 "[a, b (c, d)] commas split items; quote it: \"b (c, d)\"")
        return items


class Award(_Strict):
    id: str
    title: str
    org: Optional[str] = None
    date: Optional[str] = None
    dates_display: Optional[str] = None
    description: Optional[str] = None
    tags: list[str] = Field(default_factory=list)
    priority: int = Field(3, ge=1, le=5)


class ResumeDB(_Strict):
    contact: Contact
    education: list[Education] = Field(default_factory=list)
    experience: list[Entry] = Field(default_factory=list)
    research: list[Entry] = Field(default_factory=list)
    projects: list[Entry] = Field(default_factory=list)
    leadership: list[Entry] = Field(default_factory=list)
    skills: list[SkillGroup] = Field(default_factory=list)
    coursework: list[str] = Field(default_factory=list,
                                  description="Top-level coursework (in addition to per-education lists).")
    awards: list[Award] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_ids(self) -> "ResumeDB":
        seen: set[str] = set()
        for ident in self.all_ids():
            if ident in seen:
                raise ValueError(f"duplicate id {ident!r}")
            seen.add(ident)
        return self

    def all_ids(self) -> list[str]:
        ids = [e.id for e in self.education] + [a.id for a in self.awards]
        for sec, entry in self.iter_entries():
            ids.append(entry.id)
            ids.extend(b.id for b in entry.bullets)
        return ids

    def iter_entries(self):
        for sec in ENTRY_SECTIONS:
            for entry in getattr(self, sec):
                yield sec, entry


class Layout(_Strict):
    """Line-budget model used to estimate page fill before compiling."""
    lines_per_page: int = 60
    chars_per_line: int = 118          # bullet text width in characters at the template's font size
    bullet_indent_chars: int = 4
    header_lines: float = 3.2          # name + contact line + spacing
    section_heading_lines: float = 2.4 # incl. space above and the rule
    entry_header_lines: float = 2.3    # org/dates line + role/location line + gap
    skills_line_chars: int = 125
    safety_lines: float = 1.0
    fill_passes: int = 6               # after compiling, try adding items while LaTeX reports free space


class Scoring(_Strict):
    bm25_k1: float = 1.2
    bm25_b: float = 0.75
    bm25_weight: float = 2.0
    required_boost: float = 1.0
    preferred_boost: float = 0.5
    mention_boost: float = 0.2
    concept_cap: float = 3.0
    priority_weight: float = 0.4
    recency_weight: float = 0.5
    recency_half_life_years: float = 3.0
    variant_length_penalty: float = 0.02   # per extra line vs. the shortest variant


class Rules(_Strict):
    page_limit: int = Field(1, ge=1)
    sections_order: list[str] = Field(default_factory=lambda: [
        "education", "skills", "experience", "research", "projects", "leadership", "awards"])
    section_titles: dict[str, str] = Field(default_factory=lambda: {
        "education": "Education", "skills": "Technical Skills", "experience": "Experience",
        "research": "Research Experience", "projects": "Projects",
        "leadership": "Leadership", "awards": "Awards"})
    max_bullets_per_entry: int = 3
    min_bullets_per_entry: int = 1
    max_entries_per_section: dict[str, int] = Field(default_factory=dict)
    must_include: list[str] = Field(default_factory=list)
    never_include: list[str] = Field(default_factory=list)
    section_weights: dict[str, float] = Field(default_factory=dict)
    entry_order: Literal["date", "score", "db"] = "date"
    bullet_order: Literal["db", "score"] = "db"
    reorder_skills: bool = True
    drop_unmatched_skills: bool = False
    max_coursework: Optional[int] = None
    max_awards: Optional[int] = None
    min_bullet_score: float = 0.0
    date_format: str = "%b %Y"
    font_size: Literal["9pt", "10pt", "11pt", "12pt"] = "10pt"   # 9pt uses extarticle
    bullet_style: Literal["bullet", "circle", "dash"] = "bullet"
    margin_in: float = 0.5
    layout: Layout = Field(default_factory=Layout)
    scoring: Scoring = Field(default_factory=Scoring)


def load_yaml(path: str | Path) -> dict:
    with open(path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return data or {}


def load_db(path: str | Path) -> ResumeDB:
    return ResumeDB.model_validate(load_yaml(path))


def load_rules(path: str | Path | None) -> Rules:
    if path is None:
        return Rules()
    return Rules.model_validate(load_yaml(path))


def check_rule_ids(db: ResumeDB, rules: Rules) -> list[str]:
    """Return warnings for must/never ids that do not exist in the database."""
    ids = set(db.all_ids())
    warn = []
    for key in ("must_include", "never_include"):
        for ident in getattr(rules, key):
            if ident not in ids:
                warn.append(f"rules.{key}: unknown id {ident!r}")
    return warn


if __name__ == "__main__":  # pragma: no cover
    import json
    import sys
    if "--schema" in sys.argv:
        print(json.dumps({"resume": ResumeDB.model_json_schema(),
                          "rules": Rules.model_json_schema()}, indent=2))
