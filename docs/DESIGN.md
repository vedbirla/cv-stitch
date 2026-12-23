# cv-stitch: design

Goal: given a job posting and a database of true resume material, produce the best-fitting
one-page LaTeX resume **with plain, inspectable, deterministic code**. Same inputs + same
`--today` ⇒ byte-identical `resume.tex`.

## Pipeline

```
posting URL/file ──fetch.py──▶ Posting(text, title, company)        (cached, treated as data)
                   analyze.py ─▶ JobAnalysis(sections, concepts+level, weighted query, degree/seniority)
resume.yaml ─models.py (pydantic) ─┐
rules.yaml  ───────────────────────┤
                   score.py  ──▶ score of every bullet variant (BM25 + taxonomy boosts + priority + recency)
                   select.py ──▶ entries / bullets / variant per bullet under a line budget
                   render.py ──▶ resume.tex (Jinja2) ─▶ compile ─▶ page count ─▶ trim or fill ─▶ recompile
                   report.py ──▶ report.md        cli.py ──▶ job.json
```

### 1. Ingestion (`fetch.py`)
* URL patterns → public ATS JSON: Greenhouse `boards-api.greenhouse.io/v1/boards/{board}/jobs/{id}`,
  Lever `api.lever.co/v0/postings/{company}/{id}`, Ashby `api.ashbyhq.com/posting-api/job-board/{org}`
  (then pick the job id), SmartRecruiters `api.smartrecruiters.com/v1/companies/{c}/postings/{id}`.
  Detection is a pure function (`detect_ats`) so it is unit-tested without network.
* Other URLs: schema.org `JobPosting` JSON-LD if the page has it (many career sites do), else a
  readability-style extractor: drop script/style/nav/footer/cookie banners, let each
  paragraph/list item vote for its parent (full) and grandparent (half), penalise link density,
  include high-scoring siblings. Pure stdlib `html.parser`.
* `--text file` for pasted text or saved HTML. Cache: `.cache/postings/<sha256(url)>.json`.
* Safety: only http(s); posting text is never executed or interpreted as instructions, and never
  reaches the LaTeX output (only database text does). In `report.md` it is flattened and
  markdown-neutralised.

### 2. Analysis (`analyze.py`, `textutil.py`, `taxonomy.yaml`)
* Normalise (NFKC, quotes, dashes), tokenise keeping `c++`, `c#`, `node.js`; light suffix stemmer.
* Headings: markdown `#`, `Heading:`, or short Title/ALL-CAPS lines matching known patterns →
  `required` / `preferred` / `responsibility` / `ignore` (benefits, EEO, about us) / `other`.
  Lines inside a section can override (“… is a plus” → preferred; “must …” → required).
  If no required/preferred heading exists, every concept is treated as required (reported).
* Taxonomy: canonical concept → synonyms (case-insensitive, token-boundary, plural-insensitive,
  longest match first) and `abbrevs` (case-sensitive: `ML`, `Go`, `R`, `C`, `RF`). Users extend it
  with `--taxonomy`. Each concept keeps the highest level it appears at.
* The BM25 query is the bag of posting terms weighted by section (required 2.0, preferred 1.2,
  responsibilities 1.0, other 0.4, ignored 0).
* Degree (BS/MS/PhD), seniority (intern, new grad, entry, senior) and “N years” are reported.

### 3. Scoring (`score.py`)
For every bullet *variant* (bold label + text + keywords + tags):
`total = section_weight × (bm25_weight·BM25/max + concept_boost + priority + recency − length_penalty)`
* BM25 (k1 = 1.2, b = 0.75) implemented directly; corpus = all variants in the database, so IDF
  rewards terms that distinguish your bullets.
* Concept boost: +1.0 per required, +0.5 per preferred, +0.2 per other concept hit, capped at 3.
* Priority (1–5) of the bullet and entry; recency = 0.5^(age/3 years) of the entry end date.
* Entry header (role, org, entry skills) gets a smaller concept bonus.
* Best variant per bullet = highest total (shorter one wins ties via the length penalty).
* Entry score (for reports/ordering) = header bonus + decaying sum of its best bullets.
All weights live in `rules.yaml → scoring`.

### 4. Selection (`select.py`)
A knapsack over lines. Fixed cost = header + education + skills + awards (estimated from text
length); variable cost = section headings + entry headers + bullet lines (ceil(chars/width)).
1. Seed with `must_include` / `always` items; forced entries get their best bullets up to `min_bullets`.
2. Greedy: repeatedly add the action with the best value per line (next bullet of a chosen entry,
   or a new entry with its best `min_bullets` bullets, paying for the section heading if new).
3. Local improvement until no gain: swap a chosen bullet for any unchosen one; switch a bullet to
   a shorter variant and refill; drop a whole entry and refill.
4. Rules: max/min bullets per entry, per-section entry caps, never_include, sections not in
   `sections_order` are excluded. Skills inside each group and coursework are reordered so
   matched items come first (required > preferred > mentions), original order otherwise.

### 5. Render and fit (`render.py`, `templates/resume.tex.j2`)
* Jinja2 with LaTeX-safe delimiters `((* *))`, `((( )))`, `((# #))`; every value is escaped by a
  `finalize` hook unless explicitly `Raw`. Inline math `\( … \)` from the database is passed through
  (commands like `\input`/`\write` are refused). Bold labels and links are built in Python.
* Engine: latexmk → pdflatex → tectonic (or `--tex-bin`), always without shell-escape.
* Page count via pypdf (fallback `pdfinfo`, then a byte scan).
* Trim: while pages > limit, drop the bullet with the lowest marginal value (removing the entry
  if it falls below `min_bullets`) and recompile.
* Fill: the template prints `\pagegoal − \pagetotal` to the log; while that free space is ≥ 1
  line, add the next best item whose estimated cost fits, recompile, and revert if it overflows.
  This makes the crude line model self-correcting.

### 6. Report (`report.md`)
Coverage % (required, preferred, weighted with required ×2) computed on what is **printed**;
tables of required/preferred keywords (in resume? in database at all?); “in your database but
not printed”; frequent posting terms the taxonomy does not know (to grow `taxonomy.yaml`);
chosen bullets with score breakdown; not-chosen bullets with reason; compile notes and pages.

### 7. Optional AI hooks (`ai.py`, off by default)
* Provider interface `complete(system, prompt)`; default `ClaudeProvider` (Anthropic SDK, optional
  extra `[ai]`, model from `CV_STITCH_MODEL` (old `RESUME_ADJUSTER_MODEL` still read)).
* `--ai-extract`: only when heuristics find < 5 required/preferred concepts; the model returns
  short phrases (JSON) that are added to the query and mapped through the taxonomy.
* `--ai-suggest`: writes `suggestions.review.yaml` with rephrasings of top bullets for a human to
  copy into `variants:`. A deterministic **fact guard** marks as rejected any suggestion that adds a
  number or a taxonomy skill not already in the bullet/entry, or is much longer. The database is
  never modified.
* The posting is passed inside `<posting>` tags with an instruction to treat it as data.

## Why this design
* **Truth first.** Only database text is printed. Variants are human-written alternatives of the
  same fact; the AI can only *suggest* them.
* **Inspectable.** Every choice has a score breakdown in the report; tuning is in YAML.
* **BM25 + taxonomy** covers both exact vocabulary overlap and synonyms/abbreviations, without
  embeddings or model downloads.
* **Measure, then correct.** Line estimates are cheap but imperfect; compiling and reading the
  page count / free space closes the loop.

## Known limitations / next steps
* Line estimate ignores proportional font widths; the compile loop corrects it, but without a TeX
  engine the fit is only an estimate.
* Heading detection is English-only and pattern based; very messy postings may land all in
  “required” (reported) — the AI extract hook or a cleaned `--text` file helps.
* Not implemented: Workday/iCIMS/Taleo APIs (they fall back to HTML, which is often JS-rendered
  → use `--text`), multi-page resumes beyond page counting, cover letters, two-column templates.

## Open questions for the owner
1. Should current positions always be printed (pin with `must_include`), even when a posting
   scores them low? The selector will otherwise drop a whole current entry if others score higher.
2. Preferred trade-off: more entries with fewer bullets, or fewer entries with full detail?
   (`min_bullets_per_entry`, `max_bullets_per_entry`, section weights.)
3. Keep the original section/date style exactly (e.g. mixed “Sept” / “August” / “Jun”), or
   normalise all dates with `date_format`?
4. Which AI provider/model (if any) should the opt-in hooks use, and is sending bullet text to an
   API acceptable?
5. Field-specific vocabulary: which terms should be added to the taxonomy for the roles you target?
6. Should skills that match nothing be hidden (`drop_unmatched_skills: true`) to save space?

## Resume database tools (`cv_stitch.db`, command `rdb`)

The adjuster's `resume.yaml` is generated from a richer *resume database* (one YAML file per entry, sources and
conflicts kept). That database is data only, in its own repo; the code that manages it is here.

* `core.py`: load (`DB(root)`: one folder per section, `meta.yaml` for order/titles/tags), `check` (schema, ids,
  tags, dates, conflicts, selections, and that every bullet's wording appears in its `source:` file under
  `inputs_dir`, which is resolved against the database root so a clone anywhere still verifies), `render`,
  `export --adjuster`, `build-tex` (selection + `templates/resume-base.tex`), `resolve_in_file` / `resolve_custom` (line edits; "write my own" answers), `init_db` (new database skeleton),
  and the per-bullet `format:` (`format_commands`, `_format_item`).
* `edit.py`: form saves as line edits; every edit is re-parsed and must equal the intended data, otherwise the file
  is rewritten whole (header comments kept) and the UI says so.
* `letters.py`: sections with `style: letter` hold cover-letter paragraphs (LaTeX, verbatim from approved letters)
  with `block:` types; a letter is the chosen blocks in `templates/cover-letter-base.tex`, with company/role swapped.
* `texbuild.py`: pdflatex → tectonic; page count from the log (or `pdfinfo`); last-page fill from
  `\pagetotal/\pagegoal` printed at `\end{document}` (pdflatex) or the lowest inked row (`pdftoppm`).
* `server.py`: `ThreadingHTTPServer` on 127.0.0.1; JSON API + static files; Host/Origin checks against DNS
  rebinding and cross-site POSTs; previews cached in `<db>/build/ui/<sha256 of the .tex>/`.
* No personal data in this repo: tests use `tests/fixtures/alex-db` (fictional "Alex Example").

