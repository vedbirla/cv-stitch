# cv-stitch

*(formerly resume-adjuster: the package was `resume_adjuster`, the command `resume-adjust`; see the install notes for the alias and the old environment variable names.)*

Tailor a one-page LaTeX resume to a specific job posting, **deterministically**.

You keep every true thing about your work in one YAML database (`resume.yaml`): entries,
many bullets per entry, and optional alternative phrasings of each bullet. Given a job
posting (URL or pasted text), `cv-stitch` scores every bullet against the posting,
picks the best set that fits your page budget, renders LaTeX, compiles it, checks the
page count, and writes a report of matched / missing keywords.

No AI is needed. Optional AI hooks exist but are **off by default**, and they never edit your
database or invent facts (see [docs/DESIGN.md](docs/DESIGN.md)).

## Build your database

New here? The tool works from a database of everything true about your work. You can build one from scratch,
with or without an AI assistant:

- [docs/BUILD-YOUR-DB.md](docs/BUILD-YOUR-DB.md): step by step (install, `rdb init`, add your documents, check, make a resume).
- [prompts/build-db.md](prompts/build-db.md): a copy-paste prompt that makes any AI assistant turn your CV, website and
  LinkedIn export into database files, without inventing anything.
- [docs/DATABASE.md](docs/DATABASE.md): the complete file format.

## Install

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'          # add ,ai for the optional Claude hooks
```

This installs three commands: `cv-stitch` (tailor a resume to a posting), `rdb` (the database tool, below) and
`resume-adjust`, a **deprecated alias** of `cv-stitch` that is kept for one release and then removed.

**macOS note (iCloud-synced folders).** If the repo sits in an iCloud-synced folder (for example `~/Documents`),
`pip install -e .` can succeed but then fail with `No module named ...` (for example `cv_stitch`). macOS marks the
editable-install `.pth` file as hidden there, and Python 3.13+ skips hidden `.pth` files. Either use a regular
install, `pip install .` (and rerun it after each `git pull`), or keep the virtual environment outside the synced
folder (for example `python3 -m venv ~/.venvs/cv-stitch`).

A TeX engine is optional but recommended: `latexmk`/`pdflatex` (TeX Live) or
[tectonic](https://tectonic-typesetting.github.io/) (single binary; point
`CV_STITCH_TECTONIC=/path/to/tectonic` at it or put it on `PATH`). Without one, the
tool still writes `resume.tex` and says so.

Environment variables (the old `RESUME_ADJUSTER_*` names are still read as a fallback; the new name wins when both are set):

| New | Old (fallback) | Meaning |
|---|---|---|
| `CV_STITCH_TECTONIC` | `RESUME_ADJUSTER_TECTONIC` | path to a tectonic binary |
| `CV_STITCH_MODEL` | `RESUME_ADJUSTER_MODEL` | model for the optional AI hooks |

The `rdb` tools have their own variables: `RDB_DB`, `RDB_TEX_ENGINE`, `RDB_TECTONIC`.

## Use

```bash
cv-stitch --job https://boards.greenhouse.io/acme/jobs/123 \
              --db examples/resume.yaml --rules examples/rules.yaml --out runs/acme/
cv-stitch --text saved-posting.txt --db my.yaml --rules rules.yaml     # pasted text
```

Outputs in `--out` (default `runs/<company-title-slug>/`):

| file | what |
|---|---|
| `resume.tex` | the tailored resume |
| `resume.pdf` | compiled PDF (if a TeX engine is available), trimmed/filled to the page limit |
| `report.md` | required/preferred keywords matched or missing, coverage %, chosen and dropped bullets with scores, page count |
| `job.json` | the posting text and its analysis (cached postings live in `.cache/postings/`) |

Useful flags: `--today YYYY-MM-DD` (reproducible recency), `--engine none|tectonic|latexmk|pdflatex`,
`--taxonomy extra.yaml` (add your field's vocabulary), `--template my.tex.j2`, `--refresh` (ignore cache).

Supported job URLs (public JSON APIs, detected from the URL): Greenhouse, Lever, Ashby,
SmartRecruiters. Any other URL is fetched as HTML and reduced to its main text
(schema.org `JobPosting` data if present, otherwise readability-style heuristics). If a site
blocks fetching, paste the text into a file and use `--text`.

## The database

See [`examples/resume.yaml`](examples/resume.yaml) (a fictional person) and the pydantic models in
[`src/cv_stitch/models.py`](src/cv_stitch/models.py)
(`python -m cv_stitch.models --schema` prints a JSON schema).

```yaml
experience:
  - id: exp-acme
    org: Acme Instruments
    role: Test Engineering Intern
    start: "2026-06"          # YYYY, YYYY-MM or present
    end: "2026-08"
    dates_display: Summer 2026  # optional exact text to print
    skills: [Python, LabVIEW]
    bullets:
      - id: acme-auto
        label: Automation       # optional bold lead-in
        text: Automated a test station in Python, cutting operator time from 40 to 12 minutes.
        variants:               # other TRUE phrasings of the same fact
          - Wrote Python test automation that cut hands-on time per unit from 40 to 12 minutes.
        keywords: [test automation]   # matching hints, never printed
        priority: 5             # 1..5
        always: false           # true = always print this bullet (and its entry)
        links: {here: "https://..."}  # optional: turn a word of the bullet into a link
```

Sections: `education`, `experience`, `research`, `projects`, `leadership`, `skills`
(groups of items), `coursework`, `awards`. Inline math: write `\( t_0 m^2 \)`; every other
character is LaTeX-escaped. In YAML flow lists, quote items containing commas:
`["Python (NumPy, SciPy)", C++]`.

`rules.yaml` controls page limit, section order/titles, max/min bullets per entry,
`must_include` / `never_include` ids, section weights, per-section entry caps, font size
(9–12pt), bullet style and the line-estimate layout model. Every key is optional.

## The resume database tools: `rdb` and its web UI

`pip install -e .` also installs **`rdb`**, the tool for a *resume database*: a folder of small YAML files (one per
entry, each bullet with its source and alternative wordings, conflicts between sources kept until you decide).
Your real database lives in its own (private) repo; this repo holds only code. The format is described in
[docs/DATABASE.md](docs/DATABASE.md). A small made-up example is in [`tests/fixtures/alex-db/`](tests/fixtures/alex-db).

```bash
rdb init      path/to/new-db                  # new database skeleton that passes check (see docs/BUILD-YOUR-DB.md)
rdb check     --db path/to/resume-db          # validate (and check every bullet's wording against its source)
rdb conflicts --db path/to/resume-db          # open conflicts; rdb resolve <id> <n> --note "why"
rdb resolve   <id> --custom "my text" --db path/to/resume-db   # none of the candidates is right: write your own
rdb build-tex --db path/to/resume-db --select selections/x.yaml --out build/x.tex --pdf
rdb export    --db path/to/resume-db --adjuster build/resume.yaml   # -> input for cv-stitch
rdb ui        --db path/to/resume-db          # local web app at http://127.0.0.1:8765/ (--port to change)
```
(`--db` defaults to `$RDB_DB`, else the current folder. Also: `render`, `presets`, `migrate`.)

**`rdb ui`** is a local web app: Python's standard-library `http.server` plus static HTML/JS/CSS in
`src/cv_stitch/db/static/` (no Node, no build step, no extra dependency: only PyYAML, which `rdb` needs
anyway). It binds to **127.0.0.1 only**, refuses other `Host`/`Origin` headers, and writes only inside the database
folder (`build/ui/` for previews). Tabs:

- **Resume**: tree (section → entry → bullet) with search, job-type tag filter and ⚠ on entries with open conflicts;
  selection pane with a checkbox per entry and bullet, a wording dropdown per bullet, presets (`selections/*.yaml`),
  "Save selection as…", drag or ↑/↓ to reorder entries; live preview: `build-tex`, then `pdflatex` (or `tectonic`),
  page count, last-page fill, PNG pages (`pdftoppm`) or the embedded PDF, Download .tex / .pdf. Without a TeX engine
  it shows the .tex and says so.
- **Edit**: entry fields and bullets in a form (each bullet has a **Format** dropdown, see below); add bullet / entry / section. Saves are minimal line edits (comments
  survive, like `resolve`), then `check` runs and its errors are shown.
- **Conflicts**: candidates with sources; one click resolves (optional note). Or type your own answer into the
  text box and press **Use my own**: it is added as a new candidate (`source: owner <date>`) and chosen.
- **Template**: view and edit `templates/resume-base.tex` and `templates/cover-letter-base.tex`.
- **Cover letters**: start from an approved letter or pick blocks (opening / why-company / experience / closing),
  set company, role and date, preview, download.

**Per-bullet LaTeX format.** A bullet or variant can carry `format: <name>` (letters only). `build-tex` then prints
`\<name>{<escaped text>}` instead of `\resumeItemPlain{...}`. `<name>` must be a command defined in the database's
`templates/resume-base.tex` (`\newcommand`, `\renewcommand`, `\providecommand`, `\NewDocumentCommand`,
`\DeclareRobustCommand`, ...). Rules: the command takes **one argument** (the text), a bullet with `format` cannot have a
`label`, and the text is still escaped (no raw LaTeX). `rdb check` reports undefined or invalid names. The `resumeItem...`
and `resumeSubheading` commands the builder prints itself cannot be used as formats. In `style: lines` sections the
format applies to lines with a single part (not to `inline: true` groups). `export --adjuster` ignores `format`.
Full format: [docs/DATABASE.md](docs/DATABASE.md).

**"Write my own" for conflicts.** `rdb resolve <id> --custom "text" [--note ...]` appends the candidate
`{value: <text>, source: owner <date>}` to the conflict (line edit, comments kept) and resolves to it. Dates and links
go through the same path; afterwards `check` runs, and if it reports a new error the file is restored.

TeX engine: `pdflatex` if found, else `tectonic`; force with `RDB_TEX_ENGINE=pdflatex|tectonic|none`
(`RDB_TECTONIC=/path/to/tectonic` for a binary that is not on PATH). Code: `src/cv_stitch/db/`
(`core.py` load/check/init/render/export/build-tex, `edit.py` minimal YAML edits, `letters.py`, `texbuild.py`,
`server.py`, `cli.py`).

## Development

```bash
python3 -m unittest -v   # stdlib only: the rdb tests; pytest-only tests are reported as skipped if pytest is missing
pytest -q                # everything (needs '.[dev]'); no network; compile tests run only if a TeX engine is found
```

Keep your own data out of the repo (`.gitignore` already ignores `private/` and `runs/`).
