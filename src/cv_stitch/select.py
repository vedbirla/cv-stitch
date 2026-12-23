"""Selection: pick entries, bullets and one variant per bullet to maximise total score under
the page (line) budget, honouring rules.  Greedy by value/line, then local improvement
(bullet swaps, shorter variants, entry replacement), then greedy refill."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from .analyze import LEVEL_RANK, JobAnalysis
from .models import ResumeDB, Rules, parse_date
from .score import BulletScore, EntryScore
from .textutil import Taxonomy

State = dict  # entry_id -> {bullet_id: variant_index}


@dataclass
class Selection:
    state: State
    entries: dict[str, EntryScore]
    bullets: dict[tuple[str, str], BulletScore]
    forced_bullets: set[tuple[str, str]]
    forced_entries: set[str]
    budget: float
    fixed_lines: float
    skills: list[dict]                       # [{group, items:[{name, level}]}]
    coursework: dict[str, list[str]]         # education id -> ordered coursework
    top_coursework: list[str]
    awards: list[str]                        # award ids in print order
    excluded: list[dict] = field(default_factory=list)   # never_include etc.
    dropped_after_compile: list[dict] = field(default_factory=list)
    added_after_compile: list[dict] = field(default_factory=list)
    ctx: object = None

    # ---- helpers
    def value(self) -> float:
        return _value(self.state, self.entries, self.bullets)

    def lines(self, rules: Rules) -> float:
        return self.fixed_lines + _var_cost(self.state, self.entries, self.bullets, rules)

    def ordered(self, rules: Rules) -> dict[str, list[tuple[EntryScore, list[tuple[BulletScore, int]]]]]:
        """section -> [(entry, [(bullet, variant)])] in print order."""
        out: dict[str, list] = {}
        for eid, bmap in self.state.items():
            es = self.entries[eid]
            items = [(self.bullets[(eid, bid)], vi) for bid, vi in bmap.items()]
            if rules.bullet_order == "score":
                items.sort(key=lambda x: (-x[0].variants[x[1]].total, x[0].order))
            else:
                items.sort(key=lambda x: x[0].order)
            out.setdefault(es.section, []).append((es, items))
        for sec, lst in out.items():
            if rules.entry_order == "date":
                lst.sort(key=lambda x: _date_key(x[0]), reverse=True)
            elif rules.entry_order == "score":
                lst.sort(key=lambda x: -x[0].score)
            else:
                lst.sort(key=lambda x: x[0].bullets[0].order if x[0].bullets else 0)
        return out


def _date_key(es: EntryScore):
    e = es.entry
    end = parse_date(e.end) if e.end else (parse_date(e.start) if e.start else None)
    start = parse_date(e.start) if e.start else end
    return (end.toordinal() if end else 0, start.toordinal() if start else 0)


# --------------------------------------------------------------------------- cost / value

def _bullet_lines(b: BulletScore, vi: int) -> int:
    return b.variants[vi].lines


def _var_cost(state: State, entries, bullets, rules: Rules) -> float:
    lay = rules.layout
    secs = {entries[eid].section for eid in state}
    cost = lay.section_heading_lines * len(secs)
    for eid, bmap in state.items():
        cost += lay.entry_header_lines
        cost += sum(_bullet_lines(bullets[(eid, bid)], vi) for bid, vi in bmap.items())
    return cost


def _value(state: State, entries, bullets) -> float:
    v = 0.0
    for eid, bmap in state.items():
        v += entries[eid].bonus
        v += sum(bullets[(eid, bid)].variants[vi].total for bid, vi in bmap.items())
    return v


def _copy(state: State) -> State:
    return {k: dict(v) for k, v in state.items()}


# --------------------------------------------------------------------------- fixed sections

def _skill_rank(tax: Taxonomy, job: JobAnalysis, item: str) -> tuple[int, Optional[str]]:
    best, level = 0, None
    for c in tax.concepts_in(item):
        hit = job.concepts.get(c)
        if hit and LEVEL_RANK[hit.level] > best:
            best, level = LEVEL_RANK[hit.level], hit.level
    return best, level


def order_skills(db: ResumeDB, job: JobAnalysis, tax: Taxonomy, rules: Rules) -> list[dict]:
    groups = []
    for g in db.skills:
        ranked = [(i, name, *_skill_rank(tax, job, name)) for i, name in enumerate(g.items)]
        if rules.reorder_skills:
            ranked.sort(key=lambda x: (-x[2], x[0]))
        items = [{"name": n, "level": lvl} for _, n, r, lvl in ranked
                 if r > 0 or not rules.drop_unmatched_skills]
        if items:
            groups.append({"group": g.group, "items": items})
    return groups


def order_coursework(courses: list[str], job: JobAnalysis, tax: Taxonomy, rules: Rules) -> list[str]:
    ranked = [(i, c, _skill_rank(tax, job, c)[0]) for i, c in enumerate(courses)]
    if rules.reorder_skills:
        ranked.sort(key=lambda x: (-x[2], x[0]))
    out = [c for _, c, _ in ranked]
    return out[: rules.max_coursework] if rules.max_coursework else out


def _text_lines(chars: int, width: int) -> int:
    return max(1, math.ceil(chars / max(20, width)))


def fixed_lines(db: ResumeDB, rules: Rules, skills: list[dict], coursework: dict[str, list[str]],
                top_course: list[str], award_ids: list[str]) -> float:
    lay = rules.layout
    total = lay.header_lines + lay.safety_lines
    order = rules.sections_order
    if "education" in order and db.education:
        total += lay.section_heading_lines
        for ed in db.education:
            total += 2
            for d in ed.details:
                total += _text_lines(len(d) + 4, lay.chars_per_line)
            if coursework.get(ed.id):
                total += _text_lines(len(", ".join(coursework[ed.id])) + 24, lay.chars_per_line)
    if "coursework" in order and top_course:
        total += lay.section_heading_lines + _text_lines(len(", ".join(top_course)), lay.skills_line_chars)
    if "skills" in order and skills:
        total += lay.section_heading_lines
        for g in skills:
            chars = len(g["group"]) + 2 + sum(len(i["name"]) + 2 for i in g["items"])
            total += _text_lines(chars + 4, lay.skills_line_chars)
    if "awards" in order and award_ids:
        total += lay.section_heading_lines + len(award_ids)
    return total


# --------------------------------------------------------------------------- main

def select(db: ResumeDB, scores: list[EntryScore], job: JobAnalysis, tax: Taxonomy,
           rules: Rules) -> Selection:
    never = set(rules.never_include)
    must = set(rules.must_include)
    order = set(rules.sections_order)
    entries: dict[str, EntryScore] = {}
    bullets: dict[tuple[str, str], BulletScore] = {}
    excluded: list[dict] = []
    for es in scores:
        if es.entry.id in never:
            excluded.append({"id": es.entry.id, "kind": "entry", "reason": "never_include", "score": es.score})
            continue
        if es.section not in order:
            excluded.append({"id": es.entry.id, "kind": "entry", "reason": f"section '{es.section}' not in sections_order",
                             "score": es.score})
            continue
        entries[es.entry.id] = es
        for b in es.bullets:
            if b.bullet_id in never:
                excluded.append({"id": b.bullet_id, "kind": "bullet", "reason": "never_include", "score": b.score})
                continue
            bullets[(es.entry.id, b.bullet_id)] = b

    forced_b = {k for k, b in bullets.items() if b.always or k[1] in must}
    forced_e = {eid for eid, es in entries.items() if es.entry.always or eid in must}
    forced_e |= {k[0] for k in forced_b}

    # fixed parts
    skills = order_skills(db, job, tax, rules)
    coursework = {ed.id: order_coursework(ed.coursework, job, tax, rules) for ed in db.education}
    top_course = order_coursework(db.coursework, job, tax, rules)
    awards = _order_awards(db, job, tax, rules) if "awards" in order else []
    fixed = fixed_lines(db, rules, skills, coursework, top_course, awards)
    budget = rules.page_limit * rules.layout.lines_per_page - fixed

    ctx = _Ctx(entries, bullets, rules, budget, forced_b, forced_e)
    state: State = {}
    for (eid, bid) in sorted(forced_b):
        state.setdefault(eid, {})[bid] = bullets[(eid, bid)].best.index
    for eid in sorted(forced_e):
        if eid not in state:
            state[eid] = {}
    # forced entries without forced bullets get their best bullets up to the minimum
    for eid in sorted(forced_e):
        _top_up(ctx, state, eid)

    state = ctx.fill(state)
    state = ctx.improve(state)
    sel = Selection(state, entries, bullets, forced_b, forced_e, budget, fixed, skills, coursework,
                    top_course, awards, excluded, ctx=ctx)
    return sel


def _order_awards(db: ResumeDB, job: JobAnalysis, tax: Taxonomy, rules: Rules) -> list[str]:
    ranked = []
    for i, a in enumerate(db.awards):
        rel = _skill_rank(tax, job, " ".join(filter(None, [a.title, a.org, a.description, *a.tags])))[0]
        ranked.append((-(rel + a.priority), i, a.id))
    ranked.sort()
    ids = [x[2] for x in ranked]
    return ids[: rules.max_awards] if rules.max_awards else ids


def _top_up(ctx: "_Ctx", state: State, eid: str) -> None:
    es = ctx.entries[eid]
    avail = [b for b in es.bullets if (eid, b.bullet_id) in ctx.bullets and b.bullet_id not in state[eid]]
    avail.sort(key=lambda b: (-b.score, b.order))
    need = min(ctx.rules.min_bullets_per_entry, len(avail) + len(state[eid])) - len(state[eid])
    for b in avail[: max(0, need)]:
        state[eid][b.bullet_id] = b.best.index


class _Ctx:
    def __init__(self, entries, bullets, rules: Rules, budget, forced_b, forced_e):
        self.entries, self.bullets, self.rules = entries, bullets, rules
        self.budget, self.forced_b, self.forced_e = budget, forced_b, forced_e
        self.by_entry: dict[str, list[BulletScore]] = {}
        for (eid, _), b in bullets.items():
            self.by_entry.setdefault(eid, []).append(b)
        for lst in self.by_entry.values():
            lst.sort(key=lambda b: (-b.score, b.order))

    def cost(self, s: State) -> float:
        return _var_cost(s, self.entries, self.bullets, self.rules)

    def value(self, s: State) -> float:
        return _value(s, self.entries, self.bullets)

    def section_count(self, s: State, sec: str) -> int:
        return sum(1 for eid in s if self.entries[eid].section == sec)

    def valid(self, s: State) -> bool:
        r = self.rules
        if self.cost(s) > self.budget + 1e-9:
            return False
        for eid, bmap in s.items():
            if len(bmap) > max(r.max_bullets_per_entry, sum(1 for k in self.forced_b if k[0] == eid)):
                return False
            avail = len(self.by_entry.get(eid, []))
            if len(bmap) < min(r.min_bullets_per_entry, avail):
                return False
        for sec, cap in r.max_entries_per_section.items():
            if self.section_count(s, sec) > max(cap, sum(1 for e in self.forced_e if self.entries[e].section == sec)):
                return False
        if any(k[0] not in s or k[1] not in s[k[0]] for k in self.forced_b):
            return False
        if any(e not in s for e in self.forced_e):
            return False
        return True

    def actions(self, s: State):
        """Candidate additions: (delta_value, delta_cost, new_state)."""
        r = self.rules
        lay = r.layout
        secs = {self.entries[eid].section for eid in s}
        for eid, blist in self.by_entry.items():
            es = self.entries[eid]
            if eid in s:
                if len(s[eid]) >= r.max_bullets_per_entry:
                    continue
                for b in blist:
                    if b.bullet_id in s[eid]:
                        continue
                    ns = _copy(s)
                    ns[eid][b.bullet_id] = b.best.index
                    yield b.score, b.best.lines, ns
                    break   # best remaining bullet of this entry only
            else:
                cap = r.max_entries_per_section.get(es.section)
                if cap is not None and self.section_count(s, es.section) >= cap:
                    continue
                k = max(1, min(r.min_bullets_per_entry, len(blist)))
                chosen = blist[:k]
                ns = _copy(s)
                ns[eid] = {b.bullet_id: b.best.index for b in chosen}
                dv = es.bonus + sum(b.score for b in chosen)
                dc = lay.entry_header_lines + sum(b.best.lines for b in chosen)
                if es.section not in secs:
                    dc += lay.section_heading_lines
                yield dv, dc, ns

    def fill(self, s: State) -> State:
        while True:
            best = None
            for dv, dc, ns in self.actions(s):
                if dv <= self.rules.min_bullet_score:
                    continue
                if not self.valid(ns):
                    continue
                key = (dv / max(dc, 0.5), dv)
                if best is None or key > best[0]:
                    best = (key, ns)
            if best is None:
                return s
            s = best[1]

    def removable(self, s: State):
        for eid, bmap in s.items():
            for bid in bmap:
                if (eid, bid) not in self.forced_b:
                    yield eid, bid

    def _remove(self, s: State, eid: str, bid: str) -> State:
        ns = _copy(s)
        del ns[eid][bid]
        if not ns[eid] and eid not in self.forced_e:
            del ns[eid]
        return ns

    def improve(self, s: State, max_rounds: int = 60) -> State:
        cur_v = self.value(s)
        for _ in range(max_rounds):
            best_s, best_v = None, cur_v + 1e-9
            # 1. swap one selected bullet for one unselected bullet (any entry), then refill
            sel = list(self.removable(s))
            for eid, bid in sel:
                base = self._remove(s, eid, bid)
                for (eid2, bid2), b2 in self.bullets.items():
                    if eid2 in base and bid2 in base[eid2]:
                        continue
                    if (eid2, bid2) == (eid, bid):
                        continue
                    ns = _copy(base)
                    if eid2 not in ns:
                        ns[eid2] = {}
                        _top_up(self, ns, eid2)
                    ns[eid2][bid2] = b2.best.index
                    if not self.valid(ns):
                        continue
                    v = self.value(ns)
                    if v > best_v:
                        best_s, best_v = ns, v
            # 2. switch a bullet to a shorter variant and refill the freed lines
            for eid, bmap in s.items():
                for bid, vi in bmap.items():
                    b = self.bullets[(eid, bid)]
                    for v in b.variants:
                        if v.lines < b.variants[vi].lines:
                            ns = _copy(s)
                            ns[eid][bid] = v.index
                            ns = self.fill(ns)
                            if self.valid(ns):
                                val = self.value(ns)
                                if val > best_v:
                                    best_s, best_v = ns, val
            # 3. drop a whole (non-forced) entry and refill
            for eid in list(s):
                if eid in self.forced_e:
                    continue
                ns = _copy(s)
                del ns[eid]
                ns = self.fill(ns)
                if self.valid(ns):
                    val = self.value(ns)
                    if val > best_v:
                        best_s, best_v = ns, val
            if best_s is None:
                break
            s, cur_v = self.fill(best_s), self.value(best_s)
            cur_v = self.value(s)
        return s


def drop_lowest(sel: Selection, rules: Rules) -> Optional[dict]:
    """Remove the lowest-value non-forced bullet (used when the compiled PDF overflows).
    If that leaves an entry below min_bullets, the entry is removed too."""
    cands = []
    for eid, bmap in sel.state.items():
        for bid, vi in bmap.items():
            if (eid, bid) in sel.forced_bullets:
                continue
            b = sel.bullets[(eid, bid)]
            v = b.variants[vi]
            only = len(bmap) <= rules.min_bullets_per_entry
            if only and eid in sel.forced_entries:
                continue
            marginal = v.total + (sel.entries[eid].bonus if only else 0.0)
            cands.append((marginal, -v.lines, eid, bid))
    if not cands:
        return None
    marginal, _, eid, bid = min(cands)
    del sel.state[eid][bid]
    rec = {"id": bid, "entry": eid, "score": round(marginal, 3), "reason": "page overflow after compile"}
    if len(sel.state[eid]) < min(rules.min_bullets_per_entry, len(sel.entries[eid].bullets)) \
            and eid not in sel.forced_entries:
        for b2 in list(sel.state[eid]):
            sel.dropped_after_compile.append({"id": b2, "entry": eid, "score": None,
                                              "reason": "entry removed (below min bullets)"})
        del sel.state[eid]
        rec["entry_removed"] = True
    sel.dropped_after_compile.append(rec)
    return rec


def grow_candidate(sel: Selection, free_lines: float, tried: set) -> Optional[tuple[State, str]]:
    """Best single addition whose *estimated* cost fits in the measured free space."""
    ctx: _Ctx = sel.ctx
    saved = ctx.budget
    ctx.budget = ctx.cost(sel.state) + free_lines
    best = None
    try:
        for dv, dc, ns in ctx.actions(sel.state):
            added = sorted((e, b) for e, bm in ns.items() for b in bm
                           if e not in sel.state or b not in sel.state[e])
            key = ",".join(f"{e}/{b}" for e, b in added)
            if key in tried or dv <= ctx.rules.min_bullet_score or not ctx.valid(ns):
                continue
            k = (dv / max(dc, 0.5), dv)
            if best is None or k > best[0]:
                best = (k, ns, key)
    finally:
        ctx.budget = saved
    return (best[1], best[2]) if best else None
