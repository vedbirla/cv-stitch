# Schema migrations (for `rdb migrate`)

A resume database's file format is versioned by `schema_version` in its `meta.yaml` (now **1**). Any change to the
format (renaming a field, splitting a section, changing how conflicts look) is done by a script, never by hand
across many files, so it is repeatable and reviewable.

`rdb migrate --db <db>` runs every `NNNN_*.py` here (shipped with the code) and in `<db>/migrations/` (one-off
scripts kept with the data) whose number is greater than the database's `schema_version`, in order, then sets
`schema_version` to the last one.

## How to add one
1. Copy `example_migration.py.txt` to `NNNN_short_name.py`, where `NNNN` is the NEW schema version
   (e.g. `0002_rename_org_to_organization.py`).
2. Write `migrate(root)`: load each YAML file, change it, write it back. Prefer small text edits
   (like `rdb resolve` does) when you want to keep comments; `core.dump_yaml` rewrites a whole file.
3. Update `cv_stitch/db/core.py` (field lists, `check`) and the database's `schema.md` for the new format.
4. Commit first, then run:
   ```
   rdb migrate --db <db> --dry-run
   rdb migrate --db <db>
   rdb check --db <db>
   python3 -m unittest      # in both repos
   ```
