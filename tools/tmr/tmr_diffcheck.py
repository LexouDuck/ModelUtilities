#!/usr/bin/env python3
"""Run modeldiff on each pair of models listed in a table, and save the reports in diff_summary.txt
files, in the folders of the models of the first column.

    python3 path/to/tmr_diffcheck.py pairs.tsv
    python3 path/to/tmr_diffcheck.py pairs.tsv --limit 30     list up to 30 changed parts per kind

pairs.tsv: two tab-separated columns, one pair per line:
    ENEMY/Goblin/Goblin.gltf	finalfantasy9/Enemies/Goblin/goblin.gltf
    ENEMY/Bat/Bat.dae	finalfantasy9/Enemies/Bat/bat.dae
The first column is the base of the comparison (modeldiff's first file): the report says how the
second one differs from it. Paths are relative to the table's folder. Two folders are compared
file by file, like modeldiff --dirs does. Empty lines, lines starting with #, and columns after
the second are ignored; a first line that names no existing files is taken as a header.

Each folder of a first-column model gets a diff_summary.txt with the reports of its pairs (several
pairs with models in the same folder share it). They are rewritten each time.
"""

from __future__ import annotations

import argparse
import datetime
import os
import subprocess
import sys
from typing import List, NamedTuple

HERE = os.path.dirname(os.path.abspath(__file__))
MODELDIFF = os.path.join(HERE, os.pardir, "modeldiff", "modeldiff.py")
SUMMARY = "diff_summary.txt"


class Pair(NamedTuple):
    line: int       # line number in the table
    base: str       # absolute paths
    other: str


def read_pairs(path: str) -> tuple[list[Pair], list[str]]:
    """The table's pairs (with absolute paths), and the problems with its lines."""
    folder = os.path.dirname(os.path.abspath(path))
    pairs: list[Pair] = []
    problems: list[str] = []
    with open(path, encoding="utf-8-sig") as f:
        lines = f.read().splitlines()
    first = True
    for n, line in enumerate(lines, 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        cols = [c.strip() for c in line.split("\t")]
        if len(cols) < 2 or not cols[0] or not cols[1]:
            problems.append("line %d: needs 2 tab-separated paths: %r" % (n, line))
            first = False
            continue
        base, other = (os.path.normpath(os.path.join(folder, c)) for c in cols[:2])
        if first and not os.path.exists(base) and not os.path.exists(other):
            first = False
            continue   # a header
        first = False
        pairs.append(Pair(n, base, other))
    return pairs, problems


def summary_folder(pair: Pair) -> str:
    """Where a pair's report goes: the folder of its first model (or that folder itself)."""
    return pair.base if os.path.isdir(pair.base) else os.path.dirname(pair.base)


def compare(pair: Pair, folder: str, extra: List[str]) -> str:
    """modeldiff's report for a pair, with the paths relative to the summary's folder."""
    for p in (pair.base, pair.other):
        if not os.path.exists(p):
            return "--- %s\n+++ %s\n  ! not found: %s" % (
                os.path.relpath(pair.base, folder), os.path.relpath(pair.other, folder), os.path.relpath(p, folder))
    base, other = os.path.relpath(pair.base, folder), os.path.relpath(pair.other, folder)
    if os.path.isdir(pair.base) != os.path.isdir(pair.other):
        return "--- %s\n+++ %s\n  ! can't compare a folder with a file" % (base, other)
    args = ["--dirs", base, other] if os.path.isdir(pair.base) else [base, other]
    proc = subprocess.run([sys.executable, MODELDIFF, "--color", "never"] + extra + args, cwd=folder,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out = proc.stdout.decode("utf-8", errors="replace").rstrip()
    if proc.returncode:
        err = proc.stderr.decode("utf-8", errors="replace").strip().splitlines()
        out += "\n  ! modeldiff failed: %s" % (err[-1] if err else "exit code %d" % proc.returncode)
    return out.strip("\n")


# report lines that aren't differences
SAME = ("geometry: identical", "geometry: same", "no difference found")


def count_changes(report: str) -> tuple[int, int]:
    """(number of differences, number of problems) in a report: its entries (lines indented by 2
    spaces; the items of a list, indented further, belong to their entry), apart from the notes
    that things are the same, and the problems (lines starting with "!")."""
    entries = [l[2:] for l in report.splitlines() if l.startswith("  ") and not l.startswith("   ")]
    problems = sum(1 for e in entries if e.startswith("!"))
    changes = sum(1 for e in entries if not e.startswith("!") and not e.startswith(SAME))
    return changes, problems


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("table",
        help="TSV table of the pairs of models to compare: base, then the model to compare with it")
    ap.add_argument("--name", default=SUMMARY,
        help="name of the summary files (default %s)" % SUMMARY)
    ap.add_argument("--limit", type=int,
        help="list at most N changed meshes / nodes... per comparison (modeldiff's default: 12)")
    args = ap.parse_args()

    if not os.path.isfile(MODELDIFF):
        sys.exit("modeldiff.py not found (expected at %s)" % os.path.normpath(MODELDIFF))
    if not os.path.isfile(args.table):
        sys.exit("No such table: %s" % args.table)
    pairs, problems = read_pairs(args.table)
    for problem in problems:
        print("%s: %s" % (args.table, problem))
    if not pairs:
        sys.exit("No pairs to compare in %s." % args.table)
    extra = ["--limit", str(args.limit)] if args.limit is not None else []

    # the reports of each summary file, in table order
    reports: dict[str, list[str]] = {}
    total_problems = 0
    for i, pair in enumerate(pairs, 1):
        folder = summary_folder(pair)
        report = compare(pair, folder, extra)
        reports.setdefault(folder, []).append(report)
        changes, problems_found = count_changes(report)
        total_problems += problems_found
        results = ["%d difference(s)" % changes] if changes else [] if problems_found else ["no difference"]
        if problems_found:
            results.append("%d problem(s)" % problems_found)
        print("[%d/%d] %s  vs  %s: %s" % (i, len(pairs), os.path.relpath(pair.base), os.path.relpath(pair.other),
                                         ", ".join(results)))

    stamp = "# modeldiff reports, made by tmr_diffcheck.py from %s on %s\n\n" % (
        os.path.basename(args.table), datetime.date.today().isoformat())
    for folder, folder_reports in reports.items():
        path = os.path.join(folder, args.name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(stamp + "\n\n".join(folder_reports) + "\n")
    print("\n%d pair(s) compared, %d %s file(s) written." % (len(pairs), len(reports), args.name))
    if total_problems or problems:
        sys.exit(1)


if __name__ == "__main__":
    main()
