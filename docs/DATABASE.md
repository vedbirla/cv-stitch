# cv-stitch database format (schema_version 1)

A cv-stitch *database* is a folder of plain YAML files: one folder per **section**, one file per **entry**, plus a
few fixed folders. It holds every true thing about your work in your own exact words, each with the file it came from.
`rdb check` enforces everything on this page. All examples use a fictional person, Alex Rivera.

```
my-db/
  meta.yaml                 settings: section order and titles, tag vocabulary, export mapping
  contact/contact.yaml      one file per entry, named <id>.yaml
  education/example-university.yaml
  experience/acme-labs.yaml
  projects/...              any other folder is a section too
  cover-letters/...         optional section with style: letter
  selections/default.yaml   presets: which entries/bullets one resume prints
  templates/resume-base.tex          the look of the resume (and cover-letter-base.tex)
  sources/                  your original documents; every `source:` points here
  build/                    generated previews and PDFs (git-ignored, safe to delete)
```

`rdb init <dir>` creates a minimal valid database like this. A section is any top-level folder except
`tools/ templates/ selections/ tests/ build/ sources/ migrations/` and folders starting with `.` or `_`.
Adding a section needs no code change: make the folder, put entry files in it, optionally list it in `meta.yaml`.

## Entry file

```yaml
# experience/acme-labs.yaml - comments are fine anywhere (line edits by rdb keep them)
id: acme-labs                   # REQUIRED. Must equal the file name. Lowercase letters, digits, '.', '-', '~'
title: Acme Labs                # REQUIRED. The bold first line of the entry on a resume
org: Acme Labs                  # organisation (may equal title)
role: Software Intern           # second line of the entry (the degree line for education)
location: Springfield, ST
start: '2026-06'                # 'YYYY', 'YYYY-MM', 'YYYY-MM-DD' or present. Always quote it
end: '2026-08'
dates_display: June 2026 -- Aug 2026   # exact date text printed on a resume (overrides start/end)
order: 3                        # optional position inside the section (else newest first, then file name)
tags: [software, python]        # tags from meta.yaml
used_in: [software]             # informational: presets that print it
source:                         # REQUIRED. Where the header facts come from: 'file:Lline'. String or list
  - alex-rivera-cv.md:L9
as_of: '2026-08-31'             # optional: the date the source was true
inferred: [end]                 # optional: header fields NO source states (you guessed). Review these
bullets: [...]                  # see below (may be empty: bullets: [])
facts: [...]                    # other true facts (people, numbers, dates) for bios and letters
links:                          # list of {label, url, source, note}
  - {label: 'Acme Labs', url: 'https://acme.example.com', source: alex-rivera-cv.md:L9}
notes:                          # free text for humans
  - Anything worth knowing.
job: {...}                      # cover-letter entries only, see Cover letters
```

Unknown fields are errors (typos are caught). Allowed entry fields: `id title org role location start end
dates_display tags bullets facts links notes source as_of inferred used_in job order`.

## Bullet

```yaml
bullets:
- id: acme-labs.log-checker      # REQUIRED. '<entry id>.<name>'. Never reuse; presets refer to it
  label: Automation              # optional bold lead-in, printed 'Label: text'
  text: Built a Python tool that checks sensor logs and cut manual review time from 3 hours to 20 minutes.
                                 # REQUIRED. Your exact wording. Plain text; math as \( ... \)
  source: alex-rivera-cv.md:L10  # REQUIRED (unless text is a conflict). String or list
  as_of: '2026-08-31'            # optional
  tags: [python]                 # optional, same vocabulary
  links: {sensor logs: 'https://example.com/logs'}   # optional: anchor text -> URL (first whole-word match is linked)
  format: resumeItemEmph         # optional: LaTeX command that prints this bullet (see below)
  verbatim: false                # set when the wording is a summary/rendering, not your exact words
  inferred: true                 # set when the content itself is not stated by any source (explain in notes)
  used_in: [software]            # presets that print the primary text
  notes: [...]
  block: opening                 # only in letter sections
  variants: [...]                # other real wordings, see below
```

Allowed bullet fields: `id label text variants tags source as_of used_in links notes inferred verbatim block format`.

Text conventions: write plain text (`&`, not `\&`; `%`, not `\%`): everything is LaTeX-escaped when printed, so raw
LaTeX never reaches the output (except in cover-letter blocks, which are kept as LaTeX). Inline math is
`\( t_0 m^2 \)` and prints as `$t_0 m^2$`. `--` prints as an en dash. Keep printed bullets ASCII where you can.
Quote YAML values that contain `: ` or start with a special character; in flow lists quote items with commas.

### `format:` (per-bullet LaTeX command)

By default a bullet prints as `\resumeItemPlain{text}` (or `\resumeItem{label}{text}` with a label). With
`format: <name>` it prints `\<name>{text}` instead.

Rules:

- `<name>` is letters only (`^[A-Za-z]+$`), no digits, dashes or backslash. Anything else is an error in `rdb check`.
- The command must be defined in `templates/resume-base.tex` of the database with `\newcommand`, `\renewcommand`,
  `\providecommand`, `\NewDocumentCommand`, `\RenewDocumentCommand`, `\ProvideDocumentCommand`, `\DeclareDocumentCommand`
  or `\DeclareRobustCommand`. Commented-out definitions do not count. Otherwise `rdb check` reports an error.
- The command takes **one** argument: the escaped text (it should start the list item itself, e.g.
  `\newcommand{\resumeItemEmph}[1]{\item\small{\textit{#1}}}`).
- A bullet with a `format` cannot have a `label` (an error in `rdb check`; `build-tex` stops).
- The names the builder prints itself (`resumeItem`, `resumeItemPlain`, `resumeItemListStart`, `resumeItemListEnd`,
  `resumeSubheading`, `resumeSubHeadingListStart`, `resumeSubHeadingListEnd`) cannot be used as a format.
- The text is escaped as usual: `format` changes the command, never lets raw LaTeX in.
- A variant inherits the bullet's `format` (and label) unless it sets its own `format`.
- In `style: lines` sections the format applies to a line with a single part; `inline: true` groups ignore it.
- `rdb export --adjuster` ignores `format` (the cv-stitch tailoring tool prints its own template).
- In `rdb ui` (Edit tab) each bullet has a **Format** dropdown listing the commands found in `resume-base.tex`, plus
  "default" (which removes the `format:` line).

### Variants

Other REAL wordings of the same fact, each from some source:

```yaml
  variants:
  - id: acme-labs.log-checker~short   # REQUIRED. '<bullet id>~<name>'
    label: ...                        # optional, only if the variant prints a different lead-in
    text: Wrote a Python tool that cut log review from 3 hours to 20 minutes.   # REQUIRED
    source: alex-resume-short.tex:L12 # REQUIRED
    used_in: [software]               # presets that print this wording
    note: wording of the one-page version
    verbatim: false                   # optional, as for bullets
    format: resumeItemEmph            # optional
    links: {...}                      # optional
```

Allowed variant fields: `id label text source as_of used_in note verbatim inferred links format`. Presets choose a
variant by listing its id instead of the bullet id.

## Facts

For information that is not printed on a resume but useful for bios and cover letters:

```yaml
facts:
  - key: team_size                  # short snake_case name
    value: 4 engineers              # a string (or a conflict mapping)
    source: alex-rivera-cv.md:L12   # REQUIRED
    as_of: '2026-08-31'             # optional; also note, verbatim, inferred
```

## Conflicts

When two sources disagree, do not choose: the value becomes a mapping with every candidate. It can sit anywhere a
value can: a bullet's `text`, an entry's `end`, a link URL, a fact's `value`.

```yaml
end:
  conflict: cf-acme-end         # REQUIRED unique id, starts with cf-
  status: open                  # open | resolved
  default: 1                    # candidate number used while open (pre-set to the newest source)
  chosen: null                  # candidate number once resolved
  resolved_by: null             # who decided, e.g. owner
  resolved_at: null             # 'YYYY-MM-DD'
  note: The CV and the website give different end months.
  candidates:                   # at least 2, numbered from 1 in this order
  - value: '2026-08'
    source: alex-rivera-cv.md:L9
  - value: '2026-09'
    source: website.md:L4
    verbatim: false             # optional
```

The value in use is `candidates[chosen]` once resolved, else `candidates[default]`. Tools never guess.

- `rdb conflicts [--all]` lists them; `rdb resolve <id> <n> --note "why"` chooses candidate n.
- None of the candidates right? `rdb resolve <id> --custom "text" --note "why"` appends
  `{value: <text>, source: owner <YYYY-MM-DD>}` as a new candidate and chooses it. It works for dates and links too.
  `check` runs afterwards; if your value causes a new error (for example `soon` as a date), the file is put back.
- `rdb ui` Conflicts tab: **Choose** next to a candidate, or the text box + **Use my own**.
- These edit only the conflict's own lines (`status chosen resolved_by resolved_at note`, plus the new candidate), so
  comments and layout survive. Candidates whose `source` starts with `owner ` are your own words and are not
  wording-checked.

## Sections, `meta.yaml`, tags

```yaml
schema_version: 1
inputs_dir: sources            # where `source:` files live, relative to this folder (default: sources/)
section_order: [contact, education, experience, projects]
sections:
  contact:    {title: Contact}
  education:  {title: Education, style: entries}
  experience: {title: Experience, style: entries}
  skills:     {title: Technical Skills, style: lines}
tags:
  job: [software, data]                  # kinds of job you apply for
  special: [bio, hidden, needs-review]   # change tool behaviour (below); keep all three
  topic: [python, testing]               # any topics; check rejects tags not listed anywhere here
export:
  adjuster_sections: {experience: experience, projects: projects}   # folder -> section of the cv-stitch resume.yaml
```

- `style: entries`: heading lines (title, location, role, dates) plus a bullet list.
- `style: lines`: one `Label: text` line per bullet (a skills block).
- `style: letter`: cover-letter blocks; never printed on a resume.
- A folder missing from `section_order` still works (shown last, with a warning).
- Tags are lowercase letters, digits, `-`, `+`, `.`.

Special tags:

| tag | meaning | `export --adjuster` | `build-tex` (no bullet list given in the preset) |
|---|---|---|---|
| `bio` | not for a resume; for bios and cover letters | skipped (`--include-bio`) | skipped |
| `hidden` | you commented it out of every resume | skipped (`--include-hidden`) | skipped |
| `needs-review` | wording not written or approved by you (for example drafted by an AI) | skipped (`--include-review`) | printed if selected |

## Selections (presets): `selections/<name>.yaml`

```yaml
name: software
description: One page for software roles
based_on: old-resumes/software.tex    # optional: an original to compare with (relative to inputs_dir)
contact: {phone: true}                # false = header without the phone number
titles: {projects: Software Projects} # optional section title overrides
sections:                             # printed in meta.yaml section_order, whatever order you write here
  education:
  - id: example-university
    bullets: [example-university.coursework]   # bullet ids (primary text) or variant ids, in print order
  skills:
  - {id: sk-programming, bullets: [sk-programming.line~short]}
  - {id: sk-languages, bullets: [{id: sk-languages.line, inline: true}]}   # same line as the previous
  experience:
  - id: acme-labs                     # no `bullets:` = all bullets not tagged hidden/bio, primary wording
```

Every id must exist (`check` verifies). Build with `rdb build-tex --select selections/software.yaml --out build/software.tex --pdf`;
`rdb presets` builds every preset.

## Cover letters (`style: letter` sections)

One file per approved letter. Each bullet is one paragraph ("block") kept as the letter's **LaTeX**, so a letter can
be rebuilt exactly.

```yaml
id: cl-acme-software-intern           # file name
title: Acme Labs, Software Intern
org: Acme Labs
role: Software Intern
tags: [software]
source: [letters/acme-software-intern.tex:L24-30]    # file names may contain spaces
job:                                  # the job the blocks were written for (all optional)
  number: 1
  company: Acme Labs
  role: Software Intern
  role_forms: [Software Intern]       # every way the letter writes the role; swapped when you retarget a letter
  location: Springfield, ST
  resume: software                    # preset used for this job
  file: acme-software-intern.tex
  source: [...]
  note: ...
bullets:
- id: cl-acme-software-intern.opening
  block: opening                      # REQUIRED here: opening | why-company | experience | closing
  text: I am applying for the Software Intern role at Acme Labs. ...
  source: letters/acme-software-intern.tex:L24
facts:                                # your answers for this job, worded as in the source
- {key: start_date, value: June 2027., source: answers.md:L3}
```

A letter is the chosen blocks, one paragraph each, as `<<BODY>>` of `templates/cover-letter-base.tex` (`<<DATE_LINE>>` is
an optional date). Retargeting to a new company/role replaces `job.company` (also possessives) and every `job.role_forms`
entry in the text. Entries without blocks (for example application preferences) just hold facts.

## Sources and what `rdb check` verifies

Every entry, bullet, variant, fact and conflict candidate carries a `source:`: `file:Lline` or `file:Lfrom-to`, a
URL or section name for web text, a list for several. Source files live in `sources/` (or `inputs_dir`). Suggested
sources: CV/resume `.tex`, text copied from a website, a LinkedIn export saved as text, project write-ups. PDFs
cannot be searched; save their text as `.md`/`.txt`.

Errors (exit code 1):

- YAML syntax errors; a file that is not a mapping; unknown fields; missing `id`, `title`, `text` or `source`.
- Ids: bad characters, duplicates, an entry id different from its file name, a bullet id not starting with
  `<entry id>.`, a variant id not starting with `<bullet id>~`.
- Tags not listed in `meta.yaml`; bad dates (must be quoted `YYYY`, `YYYY-MM`, `YYYY-MM-DD` or `present`); start after end.
- Unbalanced `\(` `\)` in text; `block` missing or invalid in letter sections.
- `format` invalid, undefined in `templates/resume-base.tex`, structural, or combined with a label.
- Conflicts: fewer than 2 candidates, missing value/source, bad status/default/chosen, resolved without
  `resolved_by`/`resolved_at`.
- Selections naming unknown entries, bullets or variants.

Warnings:

- The wording of a bullet, variant, letter block or conflict candidate is **not found** in its source file (whitespace
  and LaTeX markup are normalised; commented-out `.tex` lines count). Set `verbatim: false` for text that is a
  summary, or `inferred: true` when no source states it.
- A `source:` names a file that is not in `inputs_dir`; `inputs_dir` itself is missing (then wording is not verified);
  a section folder not in `section_order`; `schema_version` other than 1.

`rdb check --no-sources` skips the source checks.

## Templates

- `templates/resume-base.tex`: the whole LaTeX document with markers `<<NAME>> <<PHONE_LINE>> <<EMAIL>>
  <<LINKEDIN_URL>> <<LINKEDIN_LABEL>> <<WEBSITE_URL>> <<WEBSITE_LABEL>> <<BODY>>`. The header values come from
  `contact/contact.yaml` facts (`name`, `email`, `phone`) and links (a label containing `linkedin`; a label containing
  `website` or `github.io`, else the first other link). The body is built from a preset using the commands
  `\resumeSubHeadingListStart/End`, `\resumeSubheading{title}{location}{role}{dates}`, `\resumeItemListStart/End`,
  `\resumeItem{label}{text}`, `\resumeItemPlain{text}` and any `format` commands you define.
- `templates/cover-letter-base.tex`: letter markers `<<NAME>> <<PHONE>> <<EMAIL>> <<LINKEDIN_URL>> <<LINKEDIN_LABEL>>
  <<WEBSITE_URL>> <<WEBSITE_LABEL>> <<DATE_LINE>> <<BODY>>`.
- Both can be edited in `rdb ui` (Template tab).

## Other commands

`rdb render` writes `RENDERED.md` (everything readable, conflicts flagged); `rdb export --adjuster out.yaml [--tags ...]
[--include-bio|--include-hidden|--include-review|--site-variants]` writes the `resume.yaml` that `cv-stitch` reads;
`rdb migrate` runs format migrations (shipped with the app) when `schema_version` changes.
