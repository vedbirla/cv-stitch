# Build your own database

This guide takes you from nothing to a tailored resume PDF. You will create a *database*: a folder of small YAML
files holding every true thing about your work, in your exact words, each with the document it came from. The examples
use a fictional person, Alex Rivera. Format reference: [DATABASE.md](DATABASE.md).

## 1. Install

You need Python 3.10+ and a terminal.

```bash
git clone <this repo> cv-stitch && cd cv-stitch
python3 -m venv .venv && . .venv/bin/activate      # Windows: py -m venv .venv  then  .venv\Scripts\activate
pip install -e .
```

macOS: if the repo is in an iCloud-synced folder (for example `~/Documents`) and later commands fail with
`No module named ...`, use `pip install .` instead (rerun after each `git pull`) or keep the venv outside that folder.
See the README.

Optional, for PDFs: a TeX engine (`pdflatex` from TeX Live / MacTeX / MiKTeX, or `tectonic`). Without one you still get
the `.tex`. `poppler-utils` (`pdftoppm`) adds PNG page previews in the UI.

## 2. Create the database folder

Keep your data **outside** the cv-stitch code folder, in its own folder:

```bash
rdb init ~/my-resume-db
cd ~/my-resume-db
rdb check          # OK: no errors
```

`rdb init` writes a small valid database for the fictional Alex Rivera: `meta.yaml`, `templates/resume-base.tex`
(the default look), `contact/`, `education/`, `experience/` with example entries, `sources/` with a README and the
example's source text, and `selections/default.yaml` (a preset). Try `rdb ui` now to see how it looks, then replace
the example with your own data (delete the Alex files, or overwrite them).

## 3. Put your source documents in `sources/`

Copy every document that states something about you into `sources/`:

- your CV or resumes (`.tex`, or text saved from a Word/PDF file as `.md`/`.txt`; every version you used)
- text copied from your website or portfolio pages (`website.md`)
- your LinkedIn export or profile text (`linkedin.md`)
- project write-ups, reports, award letters, old cover letters

Use plain text where you can: `rdb check` searches these files to confirm the wording in your database really comes
from them. PDFs cannot be searched, so save their text.

## 4. Fill the database: with an AI assistant or by hand

### Option A: AI import prompt

1. Open [../prompts/build-db.md](../prompts/build-db.md) and copy the prompt into any capable AI assistant.
2. Paste (or attach) all your material below it.
3. The assistant answers with one block per file, each headed by its path (`experience/acme-labs.yaml`), and ends with a
   list of open questions. Save each block at that path in your database folder.
4. Answer the open questions yourself, then fix the files. Everything marked `inferred` and tagged `needs-review`
   needs your decision: confirm it (remove the tag) or delete it.

The AI is told to keep your exact words, never to invent, and to record conflicts instead of choosing. Still read
what it wrote: `rdb check` finds wording that is not in your sources, but not every mistake.
Do not paste anything you are not comfortable sending to that service.

### Option B: by hand

For each entry (a job, a degree, a project, a skills line), copy a file in the right folder, rename it (the file
name is the `id`), and change the fields and bullets. Bullet ids are `<entry-id>.<name>`. Copy the bullet's wording
from your source and note the line in `source:` (for example `my-cv.tex:L42`). Add a section by making a new folder
(and listing it in `meta.yaml` `section_order` and `sections:`); add a tag under `tags: topic:` in `meta.yaml`.
When two documents disagree, write a `conflict` with both candidates (see DATABASE.md) rather than choosing.

Per-bullet LaTeX format (optional): define a one-argument command in `templates/resume-base.tex`, for example
`\newcommand{\resumeItemEmph}[1]{\item\small{\textit{#1}}}`, then write `format: resumeItemEmph` on a bullet (or choose
it in the Edit tab's **Format** dropdown).

## 5. Check

```bash
rdb check
```

Fix every error. Warnings mean a bullet's wording was not found in its source: correct the source reference, restore
your wording, or mark the bullet `verbatim: false` (a summary) or `inferred: true` (not stated anywhere).
`rdb conflicts` lists open conflicts; resolve them with `rdb resolve <id> <n>`, or write your own answer with
`rdb resolve <id> --custom "text"`.

## 6. Open the UI and make a resume

```bash
rdb ui          # http://127.0.0.1:8765/  (local only)
```

- **Resume** tab: pick a preset, tick the entries and bullets you want, choose a wording per bullet, watch the page
  count, **Save selection as...** to keep it as `selections/<name>.yaml`, download the `.tex` or `.pdf`.
- **Edit** tab: change fields, bullets and their Format; add entries and sections.
- **Conflicts** tab: choose a candidate or **Use my own**.
- **Template** tab: edit the LaTeX look.

Or from the command line:

```bash
rdb build-tex --select selections/default.yaml --out build/default.tex --pdf
```

To tailor a resume to a specific job posting automatically, export the database and give it to `cv-stitch`:

```bash
rdb export --adjuster build/resume.yaml
cv-stitch --job https://example.com/jobs/123 --db build/resume.yaml --out runs/acme/
```

## 7. Keep it private with git

Your database is personal data. Keep it in its own **private** repository, separate from the cv-stitch code:

```bash
cd ~/my-resume-db
git init && git add -A && git commit -m "my resume database"
# create an empty PRIVATE repository on your git host, then:
git remote add origin <private repo url> && git push -u origin main
```

`rdb init` already writes a `.gitignore` for `build/`. Never push the database (or your `sources/`) to a public repo.
After edits: `rdb check`, then `git add -A && git commit -m "what changed" && git push`.
