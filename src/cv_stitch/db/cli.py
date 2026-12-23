"""rdb - command line for a resume database folder (YAML tree; see the database's README.md and schema.md).

  rdb check      --db PATH [--no-sources]       validate everything (exit 1 on errors)
  rdb conflicts  --db PATH [--all]              list open conflicts
  rdb resolve    --db PATH <id> <n> [--note T]  choose candidate n of a conflict (edits the YAML in place)
  rdb resolve    --db PATH <id> --custom "text" [--note T]   write your own answer (new candidate, chosen)
  rdb init       DIR                            create a minimal valid database skeleton in DIR
  rdb render     --db PATH [--out RENDERED.md]  one readable document of everything
  rdb export     --db PATH --adjuster out.yaml  resume.yaml for cv-stitch
  rdb build-tex  --db PATH --select S.yaml --out x.tex [--pdf] [--compare orig.tex]
  rdb presets    --db PATH [--no-pdf]           build every selections/*.yaml into build/
  rdb migrate    --db PATH [--dry-run]          run format migrations
  rdb ui         --db PATH [--port 8765]        local web app on http://127.0.0.1:PORT

--db defaults to $RDB_DB, else the current folder.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import core


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", "--root", dest="db", default=argparse.SUPPRESS,
                        help="resume database folder (default: $RDB_DB or the current folder)")
    ap = argparse.ArgumentParser(prog="rdb", description=__doc__.split("\n")[0], parents=[common],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, help_):
        return sub.add_parser(name, help=help_, parents=[common])

    p = sub.add_parser("init", help="create a minimal valid database skeleton in DIR")
    p.add_argument("dir", help="new or empty folder")
    p = add("check", "validate every file")
    p.add_argument("--no-sources", action="store_true", help="skip checking wording against the source files")
    p = add("conflicts", "list open conflicts")
    p.add_argument("--all", action="store_true")
    p = add("resolve", "choose a conflict candidate")
    p.add_argument("id")
    p.add_argument("candidate", type=int, nargs="?", help="candidate number (or use --custom)")
    p.add_argument("--custom", metavar="TEXT", help="write your own answer: added as a new candidate and chosen")
    p.add_argument("--note")
    p.add_argument("--by", default="owner")
    p.add_argument("--date", help="resolution date (default today)")
    p = add("render", "write RENDERED.md")
    p.add_argument("--out")
    p = add("export", "export for the cv-stitch tool")
    p.add_argument("--adjuster", metavar="OUT.yaml")
    p.add_argument("--tags", nargs="*", help="only research/projects/leadership/work entries with any of these tags")
    p.add_argument("--include-bio", action="store_true", help="also export entries/bullets tagged bio")
    p.add_argument("--include-hidden", action="store_true", help="also export entries/bullets tagged hidden")
    p.add_argument("--site-variants", action="store_true", help="also export non-verbatim site renderings as variants")
    p.add_argument("--include-review", action="store_true", help="also export entries/bullets tagged needs-review")
    p = add("build-tex", "render a resume from a selection")
    p.add_argument("--select", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--pdf", action="store_true", help="also compile (pdflatex, else tectonic)")
    p.add_argument("--compare", metavar="ORIG.tex", help="compare the body with an existing .tex")
    p = add("presets", "build all selections and compare with their originals")
    p.add_argument("--no-pdf", action="store_true")
    p = add("migrate", "run schema migrations")
    p.add_argument("--dry-run", action="store_true")
    p = add("ui", "local web app (binds to 127.0.0.1 only)")
    p.add_argument("--port", type=int, default=8765, help="port (default 8765)")
    p.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "init":
        return core.cmd_init(args)
    root = Path(getattr(args, "db", None) or os.environ.get("RDB_DB") or ".")
    db = core.DB(root)
    if args.cmd == "ui":
        from . import server
        return server.serve(db.root, port=args.port, open_browser=not args.no_browser)
    return {"check": core.cmd_check, "conflicts": core.cmd_conflicts, "resolve": core.cmd_resolve,
            "render": core.cmd_render, "export": core.cmd_export, "build-tex": core.cmd_build_tex,
            "presets": core.cmd_presets, "migrate": core.cmd_migrate}[args.cmd](args, db)


if __name__ == "__main__":
    sys.exit(main())
