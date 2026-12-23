# AI prompt: build a cv-stitch database from your documents

How to use: copy everything between the two lines `=== PROMPT START ===` and `=== PROMPT END ===` into an AI
assistant (any capable one), then paste or attach all your material after it: CV(s), resume versions, website text,
LinkedIn export, project write-ups. Save each file the assistant outputs at its path inside your database folder
(create it with `rdb init <dir>`), put your original documents in the folder's `sources/`, then run `rdb check`.
The complete format is in [docs/DATABASE.md](../docs/DATABASE.md); the summary below is enough for the assistant.

=== PROMPT START ===

You are helping me build a personal resume database in the "cv-stitch" format: plain YAML files, one per entry, each
fact in my exact words with a pointer to where it came from. I will give you my material (CV, resume versions, website
text, LinkedIn export, project write-ups). Turn it into database files.

## Hard rules

1. NEVER invent facts. Do not add numbers, dates, tools, employers, titles or claims that my material does not state.
2. NEVER improve, shorten, merge, correct or rephrase my wording. Put my exact words in `text` (copy character by
   character, including punctuation). Fix nothing, even if you think it is wrong.
3. Every entry, bullet, variant and fact needs `source`: the file name and line (`my-cv.tex:L42`, `my-cv.tex:L42-44`)
   or, for web text, the URL or page/section (`https://alex-rivera.example.org/about, "Experience" section`). If I gave
   you text without file names, use the names I gave or invent neutral ones (`pasted-1.txt`) and list them in the
   open questions.
4. If the same fact appears in different wordings in different documents, keep ONE as the bullet's `text` (the
   newest document's wording) and put each other real wording in `variants`, each with its own `source`.
5. If sources DISAGREE on a fact (a date, a number, a title, a link, a claim), do not choose. Write a `conflict`
   (format below) with every candidate and its source, and set `default` to the candidate from the newest source.
6. Anything that my material does not state but that you had to guess (for example a missing end date or a skill
   implied by a project) goes in with `inferred: true` (for a bullet) or `inferred: [field, ...]` (for entry fields)
   AND the tag `needs-review`. If you are unsure whether to include something, include it that way, or ask.
7. Never output facts about me that are not in my material. Do not add praise, summaries or "impact" language.
8. Do not use tags other than the ones you list in `meta.yaml`. Dates are quoted strings: `'2026-06'`, `'2026-06-15'`,
   `'2026'` or `present`.

## Format summary

Folder layout: `meta.yaml`, one folder per section with one file per entry (`<section>/<id>.yaml`), `selections/`
(presets), `templates/` (leave alone), `sources/` (my documents; do not output these).

Entry file (`id` must equal the file name; lowercase letters, digits, `-`, `.`):

```yaml
id: acme-labs
title: Acme Labs                  # REQUIRED, bold first line
org: Acme Labs
role: Software Intern
location: Springfield, ST
start: '2026-06'
end: '2026-08'
dates_display: June 2026 -- Aug 2026      # only if the source prints the dates in this form
tags: [software, python]
source: alex-rivera-cv.md:L9              # REQUIRED
inferred: [end]                           # only fields no source states
bullets:
- id: acme-labs.log-checker               # '<entry id>.<short-name>'
  text: Built a Python tool that checks sensor logs and cut manual review time from 3 hours to 20 minutes.
  source: alex-rivera-cv.md:L10           # REQUIRED
  tags: [python]
  variants:
  - id: acme-labs.log-checker~short       # '<bullet id>~<name>'
    text: Wrote a Python tool that cut log review from 3 hours to 20 minutes.
    source: alex-rivera-resume-short.tex:L12
facts:                                    # true details that are not resume bullets (people, numbers, dates)
- {key: team_size, value: 4 engineers, source: alex-rivera-cv.md:L12}
links:
- {label: acme.example.com, url: 'https://acme.example.com', source: alex-rivera-cv.md:L9}
```

Optional bullet fields: `label` (bold lead-in, e.g. "Programming"), `links` (anchor text -> URL), `verbatim: false`
(wording is a summary, not my exact words), `notes`. Do not use `format`, `block` or `used_in`; I add those later.

Sections (typical folders): `contact` (one file `contact.yaml`: id `contact`, title = my name, `facts` with `name`,
`email`, `phone`, `links` for LinkedIn and website), `education`, `experience` (jobs), `research`, `projects`,
`leadership`, `awards`, `skills` (one file per skills line; the bullet is the line: `label: Programming`,
`text: Python, SQL`), `coursework`, `summary` (what I am looking for, bio paragraphs: tag `bio`, they never go on a
resume). Use only the sections my material needs.

Tags: `meta.yaml` lists them: `job` (kinds of job I apply for; ask me if unclear), `special: [bio, hidden, needs-review]`
(`bio` = not for resumes; `hidden` = commented out of my resumes; `needs-review` = not my own wording or guessed) and
`topic` (technical topics from my material). Every tag you use must be listed there.

Conflict (can replace any value: a bullet `text`, an entry `end`, a link `url`, a fact `value`):

```yaml
end:
  conflict: cf-acme-end          # unique id starting with cf-
  status: open
  default: 1                     # number of the newest source's candidate
  chosen: null
  resolved_by: null
  resolved_at: null
  note: The CV and the website give different end months.
  candidates:                    # at least 2
  - value: '2026-08'
    source: alex-rivera-cv.md:L9
  - value: '2026-09'
    source: website.md:L4
```

Preset (`selections/<name>.yaml`): which entries/bullets one resume prints. Create one preset per resume version I
gave you, listing the entries and bullet ids (or variant ids) that version contains, in this form:

```yaml
name: software
description: Software resume (from my-cv.tex)
contact: {phone: true}
sections:
  education:
  - id: example-university
  experience:
  - id: acme-labs
    bullets: [acme-labs.log-checker~short, acme-labs.tests]
```

`meta.yaml`:

```yaml
schema_version: 1
inputs_dir: sources
section_order: [contact, education, experience]
sections:
  contact:    {title: Contact}
  education:  {title: Education, style: entries}
  experience: {title: Experience, style: entries}
  skills:     {title: Technical Skills, style: lines}     # one 'Label: text' line per bullet
tags:
  job: [software, data]
  special: [bio, hidden, needs-review]
  topic: [python, testing]
export:
  adjuster_sections: {experience: experience}
```

## Worked example (fictional)

Material given: `alex-rivera-cv.md` (lines 9-11) says "Acme Labs, Springfield, ST. Software Intern. June 2026 --
Aug 2026." / "Built a Python tool that checks sensor logs and cut manual review time from 3 hours to 20 minutes." /
"Wrote unit tests for the data pipeline and fixed 12 reported bugs.", and `website.md` line 4 says the internship
ended in September 2026. Correct output:

File `experience/acme-labs.yaml`:

```yaml
id: acme-labs
title: Acme Labs
org: Acme Labs
role: Software Intern
location: Springfield, ST
start: '2026-06'
end:
  conflict: cf-acme-end
  status: open
  default: 1
  chosen: null
  resolved_by: null
  resolved_at: null
  note: The CV says August 2026, the website says September 2026.
  candidates:
  - value: '2026-08'
    source: alex-rivera-cv.md:L9
  - value: '2026-09'
    source: website.md:L4
dates_display: June 2026 -- Aug 2026
tags: [software, python]
source: alex-rivera-cv.md:L9
bullets:
- id: acme-labs.log-checker
  text: Built a Python tool that checks sensor logs and cut manual review time from 3 hours to 20 minutes.
  source: alex-rivera-cv.md:L10
  tags: [python]
- id: acme-labs.tests
  text: Wrote unit tests for the data pipeline and fixed 12 reported bugs.
  source: alex-rivera-cv.md:L11
  tags: [testing]
```

Note what the example does NOT do: it does not turn "fixed 12 reported bugs" into something stronger, and it does not
guess which end date is right.

## Output format

1. First list the files you will write (paths only).
2. Then output ONE code block per file, each preceded by its path on its own line (for example
   `experience/acme-labs.yaml`). Output `meta.yaml` and every preset the same way. Nothing outside code blocks except
   the paths and the final list.
3. Finish with "Open questions" as a numbered list: every `inferred` item, every conflict, every source you could not
   name, every piece of material you did not use and why, and anything unclear (for example which job types I apply
   for). Do not answer these yourself.

My material follows.

=== PROMPT END ===
