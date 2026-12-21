#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Install this skill into an Agent Skills compatible directory.

Usage:
    python scripts/install.py --agent workbuddy
    python scripts/install.py --agent claude-code
    python scripts/install.py --agent cursor
    python scripts/install.py --target "D:/myagent/skills/condition-order-skill"
    python scripts/install.py --agent workbuddy --dry-run
"""

import argparse
import shutil
import sys
from pathlib import Path

SKILL_FOLDER = "condition-order-skill"
AGENT_PATHS = {
    "workbuddy": ".workbuddy/skills",
    "claude-code": ".claude/skills",
    "cursor": ".cursor/skills",
}
INCLUDE_DIRS = ("references", "scripts", "assets", "samples")
INCLUDE_FILES = ("SKILL.md",)


def parse_args():
    p = argparse.ArgumentParser(description="Install condition-order skill")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--agent", choices=sorted(AGENT_PATHS),
                   help="install into this agent's personal skills directory")
    g.add_argument("--target", help="explicit target directory (overrides --agent)")
    p.add_argument("--home-root", default=None,
                   help="home directory for --agent mode (default: current user home)")
    p.add_argument("--force", action="store_true", help="overwrite existing installation")
    p.add_argument("--dry-run", action="store_true", help="show destination, do not copy")
    return p.parse_args()


def main():
    args = parse_args()
    src = Path(__file__).resolve().parent.parent

    if not (src / "SKILL.md").is_file():
        print("error: SKILL.md not found next to scripts/install.py", file=sys.stderr)
        return 1

    if args.target:
        dest = Path(args.target).expanduser()
    else:
        home = Path(args.home_root).expanduser() if args.home_root else Path.home()
        dest = home / AGENT_PATHS[args.agent] / SKILL_FOLDER

    print("source:", src)
    print("dest:  ", dest)
    if args.dry_run:
        print("dry run: no files copied")
        return 0

    if dest.exists() and any(dest.iterdir()) and not args.force:
        print("error: destination not empty; use --force to overwrite", file=sys.stderr)
        return 1

    dest.mkdir(parents=True, exist_ok=True)
    for name in INCLUDE_FILES:
        shutil.copy2(src / name, dest / name)

    for name in INCLUDE_DIRS:
        sub = src / name
        if not sub.is_dir():
            continue
        target_sub = dest / name
        if target_sub.exists():
            shutil.rmtree(target_sub)
        shutil.copytree(sub, target_sub,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

    count = sum(1 for p in dest.rglob("*") if p.is_file())
    print("installed: %d files" % count)
    return 0


if __name__ == "__main__":
    sys.exit(main())
