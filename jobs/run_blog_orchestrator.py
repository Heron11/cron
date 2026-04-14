#!/usr/bin/env python3
"""
Launch Cursor Agent in the Otter landing repo with an orchestrator prompt:
research recent AI events, then orchestrate five new blog posts per ORCHESTRATOR.md.
"""
# @cron: interval=3h

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

# This file lives in Cron/jobs/; otterlanding is ../..//ottercode/otterlanding (sibling of Cron).
_CRON_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_OTTERLANDING = (_CRON_ROOT.parent / "ottercode" / "otterlanding").resolve()

DEFAULT_WORKSPACE = Path(
    os.environ.get("OTTERLANDING_ROOT", _DEFAULT_OTTERLANDING)
).expanduser().resolve()

MACOS_CURSOR_CLI = Path(
    "/Applications/Cursor.app/Contents/Resources/app/bin/cursor"
)

ORCHESTRATOR_PROMPT = """You are the orchestrator for the Otter Code blog in this workspace.

First: do mandatory topic discovery for **five** new posts. Use web search and official sources (labs, arXiv, GitHub releases, Hugging Face, API docs). Do **not** rely on memory alone for names, dates, or what launched when. Each of the five candidates must be anchored in a **recent** (roughly last ~8–12 weeks unless justified), **citable** AI landscape event: e.g. model/weight release, API or product change, benchmark news, vendor announcement, open-weight or tooling release, paper/standard with traction, or industry news developers recognize. For each candidate record: working title, what happened (specifics), at least one **primary URL**, and why it fits Otter / terminal-agent / developer readers. Replace any candidate you cannot source.

Then orchestrate the batch per the repo instructions in:
  posts/agent-instructions/ORCHESTRATOR.md
Writers follow:
  posts/agent-instructions/STYLE_GUIDE.md

Your responsibilities: assign unique slugs; produce or delegate creation of **only** `posts/{slug}.md` for each post (writers must **not** edit `manifest.json`). After all five Markdown files exist, **you** merge **once** into `posts/manifest.json` (or one scripted merge). Validate with `python3 -m json.tool posts/manifest.json`, run `python3 scripts/generate_sitemap.py`, and spot-check the site.

Execute the work; do not stop after planning unless blocked."""


def resolve_cursor_bin(explicit: str | None) -> str:
    if explicit:
        return explicit
    which = shutil.which("cursor")
    if which:
        return which
    if MACOS_CURSOR_CLI.is_file():
        return str(MACOS_CURSOR_CLI)
    sys.stderr.write(
        "Could not find `cursor`. Install the Cursor CLI or pass --cursor-bin.\n"
    )
    sys.exit(1)


def main() -> None:
    p = argparse.ArgumentParser(
        description="Spawn Cursor Agent to orchestrate 5 new blog posts (research + ORCHESTRATOR workflow)."
    )
    p.add_argument(
        "--workspace",
        type=Path,
        default=DEFAULT_WORKSPACE,
        help=(
            "Repository root for the agent (default: sibling "
            f"{_DEFAULT_OTTERLANDING} or $OTTERLANDING_ROOT)"
        ),
    )
    p.add_argument(
        "--cursor-bin",
        default=os.environ.get("CURSOR_CLI"),
        help="Path to `cursor` executable (default: PATH, else macOS app bundle)",
    )
    p.add_argument(
        "--force",
        "--yolo",
        action="store_true",
        dest="force",
        help="Auto-approve agent shell commands (--force / --yolo)",
    )
    p.add_argument(
        "--no-trust",
        action="store_true",
        help="Skip --trust (non-interactive runs will fail until the workspace is trusted)",
    )
    p.add_argument(
        "--no-print",
        action="store_true",
        help="Interactive agent TTY instead of --print (script will wait on you)",
    )
    p.add_argument(
        "--output-format",
        choices=("text", "json", "stream-json"),
        default="text",
        help="With --print: output format (default: text)",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the command and exit",
    )
    args = p.parse_args()

    ws = args.workspace.expanduser().resolve()
    if not ws.is_dir():
        sys.stderr.write(f"Workspace is not a directory: {ws}\n")
        sys.exit(1)

    cursor = resolve_cursor_bin(args.cursor_bin)
    cmd: list[str] = [
        cursor,
        "agent",
        *(["--print", "--output-format", args.output_format] if not args.no_print else []),
        "--workspace",
        str(ws),
    ]
    # Headless `--print` requires trusting the workspace (see Cursor CLI: --trust).
    if not args.no_print and not args.no_trust:
        cmd.append("--trust")
    if args.force:
        cmd.append("--force")

    cmd.append(ORCHESTRATOR_PROMPT)

    if args.dry_run:
        print(subprocess.list2cmdline(cmd))
        return

    # Non-interactive --print should not wait on stdin.
    stdin = subprocess.DEVNULL if not args.no_print else None
    result = subprocess.run(cmd, stdin=stdin)
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
