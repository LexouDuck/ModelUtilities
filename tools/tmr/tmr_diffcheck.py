#!/usr/bin/env python3
"""Run modeldiff on each pair of models listed in a table, and save the reports in diff_summary.txt
files, in the folders of the models of the first column.

    python3 path/to/tmr_diffcheck.py pairs.tsv
    python3 path/to/tmr_diffcheck.py pairs.tsv --limit 30     list up to 30 changed parts per kind

pairs.tsv: two tab-separated columns, one pair per line:
    ENEMY/Goblin/Goblin.gltf	finalfantasy9/Enemies/Goblin/goblin.gltf
    ENEMY/Bat/Bat.dae	finalfantasy9/Enemies/Bat/bat.dae
The first column is the base of the comparison (modeldiff's first file): the report says how the
second one differs from it. Paths are relative to the table's folder. Empty lines, lines starting
with #, and columns after the second are ignored; a first line that names no existing files is
taken as a header.

Two folders (e.g. a model folder of your rip, and the same model downloaded by tmr_download.py):
  - each model format (.obj, .dae, .gltf/.glb, .fbx) is compared with the same format in the other
    folder, by modeldiff; formats that one folder has and the other doesn't are listed;
  - textures (.png, .tga, .dds...) are matched by file name, else by content: the same picture
    under another name (even saved differently, e.g. by another program), else a similar picture
    (e.g. at another resolution). Those that differ, or that only one folder has, are listed;
  - so are all the other files that one has and the other doesn't (.smd, .rda, .txt...), those
    with the same content under another name being listed as renamed.
Pictures are compared with Pillow if it's installed, else PNGs only (other formats: by file).
The files that are never uploaded (preview.glb, icon-small.png, icon-large.png, readme.txt, .blend,
.zip, diff_summary.txt) are left out. Subfolders are included: files are matched by name.

Each folder of a first-column model gets a diff_summary.txt with the reports of its pairs (several
pairs with models in the same folder share it). They are rewritten each time.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import os
import subprocess
import sys
from difflib import SequenceMatcher
from typing import Callable, Dict, List, NamedTuple

HERE = os.path.dirname(os.path.abspath(__file__))
MODELDIFF = os.path.join(HERE, os.pardir, "modeldiff", "modeldiff.py")
sys.path.insert(0, os.path.join(HERE, os.pardir, "modeldiff"))
from modeldiff_lib import image_size as read_image_size  # noqa: E402  (modeldiff's image readers)
from modeldiff_lib.images import Fingerprint, difference, fingerprint, same_picture  # noqa: E402
SUMMARY = "diff_summary.txt"

# model formats compared in folders: (name, extensions); .mtl / .bin files go with their model
MODEL_FORMATS = (("OBJ", (".obj",)), ("COLLADA", (".dae",)), ("glTF", (".gltf", ".glb")), ("FBX", (".fbx",)))
COMPANIONS = (".mtl", ".bin")
TEXTURES = (".png", ".tga", ".dds", ".bmp", ".jpg", ".jpeg", ".gif", ".tif", ".tiff", ".webp")
# files that are never uploaded (zip.sh leaves them out, or uploads them separately)
IGNORED_NAMES = {"preview.glb", "icon-small.png", "icon-large.png", "readme.txt"}
IGNORED_EXTS = (".blend", ".blend1", ".zip")

Files = Dict[str, str]   # lowercase file name -> path relative to the folder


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


def compare(pair: Pair, folder: str, extra: List[str], summary_name: str = SUMMARY) -> str:
    """The report for a pair (modeldiff's, for 2 models), with the paths relative to the summary's folder."""
    for p in (pair.base, pair.other):
        if not os.path.exists(p):
            return "--- %s\n+++ %s\n  ! not found: %s" % (
                os.path.relpath(pair.base, folder), os.path.relpath(pair.other, folder), os.path.relpath(p, folder))
    base, other = os.path.relpath(pair.base, folder), os.path.relpath(pair.other, folder)
    if os.path.isdir(pair.base) != os.path.isdir(pair.other):
        return "--- %s\n+++ %s\n  ! can't compare a folder with a file" % (base, other)
    if os.path.isdir(pair.base):
        return compare_folders(pair, folder, extra, summary_name)
    return compare_files(base, other, folder, extra)


def compare_files(base: str, other: str, folder: str, extra: List[str]) -> str:
    """modeldiff's report for 2 model files (paths relative to folder, where it runs)."""
    proc = subprocess.run([sys.executable, MODELDIFF, "--color", "never"] + extra + [base, other], cwd=folder,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out = proc.stdout.decode("utf-8", errors="replace").rstrip()
    if proc.returncode:
        err = proc.stderr.decode("utf-8", errors="replace").strip().splitlines()
        out += "\n  ! modeldiff failed: %s" % (err[-1] if err else "exit code %d" % proc.returncode)
    return out.strip("\n")


# report lines that aren't differences
SAME = ("geometry: identical", "geometry: same", "no difference found", "textures:", "same files")


def list_files(folder: str, summary_name: str) -> Files:
    """The files of a folder and its subfolders that count: {lowercase name: path in the folder}."""
    files: Files = {}
    for d, dirs, names in os.walk(folder):
        dirs[:] = sorted(x for x in dirs if not x.startswith("."))
        for name in sorted(names):
            low = name.lower()
            if (low in IGNORED_NAMES or low == summary_name.lower() or low.endswith(IGNORED_EXTS)
                    or name.startswith(".")):
                continue
            files.setdefault(low, os.path.relpath(os.path.join(d, name), folder))
    return files


def pair_names(names_a: list[str], names_b: list[str],
               same: Callable[[str, str], bool] | None = None) -> tuple[list[tuple[str, str]], list[str], list[str]]:
    """Pair two lists of file names: same name, else same name without the extension, else same
    content (same(a, b)), else the only one of each, else the most similar names.
    Returns (pairs, names_a left, names_b left)."""
    a, b = list(names_a), list(names_b)
    pairs: list[tuple[str, str]] = []
    keys: list[Callable[[str], str]] = [lambda n: n, lambda n: os.path.splitext(n)[0]]
    for key in keys:
        for x in list(a):
            y = next((y for y in b if key(y) == key(x)), None)
            if y is not None:
                pairs.append((x, y))
                a.remove(x)
                b.remove(y)
    if same is not None:
        for x in list(a):
            y = next((y for y in b if same(x, y)), None)
            if y is not None:
                pairs.append((x, y))
                a.remove(x)
                b.remove(y)
    if len(a) == 1 and len(b) == 1:
        pairs.append((a.pop(), b.pop()))
    scored = sorted(((SequenceMatcher(None, os.path.splitext(x)[0], os.path.splitext(y)[0]).ratio(), x, y)
                     for x in a for y in b), reverse=True)
    for ratio, x, y in scored:
        if ratio >= 0.5 and x in a and y in b:
            pairs.append((x, y))
            a.remove(x)
            b.remove(y)
    return pairs, a, b


def file_note(path: str, fp: Fingerprint | None = None) -> str:
    """A file's size (and an image's dimensions), for the report."""
    size = os.path.getsize(path)
    text = "%d KB" % round(size / 1000) if size >= 1000 else "%d bytes" % size
    dims = fp.size if fp is not None and fp.size else image_size(path)
    return "%dx%d, %s" % (dims[0], dims[1], text) if dims else text


def image_size(path: str) -> tuple[int, int] | None:
    """An image's (width, height), with modeldiff's reader (PNG, BMP, GIF, DDS, JPEG, TGA)."""
    with open(path, "rb") as f:
        return read_image_size(f.read(), path)


_md5s: dict[str, str] = {}
_fingerprints: dict[str, Fingerprint] = {}


def md5(path: str) -> str:
    if path not in _md5s:
        with open(path, "rb") as f:
            _md5s[path] = hashlib.md5(f.read()).hexdigest()
    return _md5s[path]


def image_fingerprint(path: str) -> Fingerprint:
    if path not in _fingerprints:
        with open(path, "rb") as f:
            _fingerprints[path] = fingerprint(f.read())
    return _fingerprints[path]


def compare_textures(dir_a: str, files_a: Files, dir_b: str, files_b: Files) -> list[str]:
    """Report lines for the textures of 2 folders: matched by name, else the same picture under another
    name, else a similar picture; then those that only one folder has."""
    out: list[str] = []
    a = sorted(n for n in files_a if n.endswith(TEXTURES))
    b = sorted(n for n in files_b if n.endswith(TEXTURES))

    def fp_a(n: str) -> Fingerprint:
        return image_fingerprint(os.path.join(dir_a, files_a[n]))

    def fp_b(n: str) -> Fingerprint:
        return image_fingerprint(os.path.join(dir_b, files_b[n]))

    def note(x: str, y: str) -> str:
        return "%s -> %s" % (file_note(os.path.join(dir_a, files_a[x]), fp_a(x)),
                             file_note(os.path.join(dir_b, files_b[y]), fp_b(y)))

    same = resaved = 0
    # 1. same file name
    for n in [n for n in a if n in b]:
        a.remove(n)
        b.remove(n)
        fa, fb = fp_a(n), fp_b(n)
        if same_picture(fa, fb):
            same += 1
            resaved += fa.file_md5 != fb.file_md5
            continue
        d = difference(fa, fb)
        how = ("similar picture" if d is not None and d <= 0.04 else
               "different picture" if fa.thumb is not None and fb.thumb is not None else "different file")
        out.append('  ~ texture "%s": %s, %s' % (files_a[n], how, note(n, n)))
    # 2. the same picture under another name
    for x in list(a):
        y = next((y for y in b if same_picture(fp_a(x), fp_b(y))), None)
        if y is not None:
            a.remove(x)
            b.remove(y)
            how = "same picture" + (", saved differently" if fp_a(x).file_md5 != fp_b(y).file_md5 else "")
            out.append('  ~ renamed texture: "%s" -> "%s" (%s)' % (files_a[x], files_b[y], how))
    # 3. a similar picture (another resolution, small edits...): the closest first
    scored = sorted((d, x, y) for x in a for y in b
                    for d in [difference(fp_a(x), fp_b(y))] if d is not None and d <= 0.04)
    for d, x, y in scored:
        if x in a and y in b:
            a.remove(x)
            b.remove(y)
            out.append('  ~ texture "%s" -> "%s": similar picture, %s' % (files_a[x], files_b[y], note(x, y)))
    if b:
        out.insert(0, "  + textures:" + _names(b, files_b))
    if a:
        out.insert(1 if b else 0, "  - textures:" + _names(a, files_a))
    if same:
        out.append("  textures: %d the same%s" % (same, " (%d saved differently)" % resaved if resaved else ""))
    elif resaved:
        out.append("  textures: %d saved differently" % resaved)
    return out


def _names(names: list[str], files: Files) -> str:
    """Names for a report line: the files' paths in their folder."""
    return "\n      " + "\n      ".join(files[n] for n in sorted(names))


def compare_folders(pair: Pair, folder: str, extra: List[str], summary_name: str) -> str:
    """The report for 2 folders: their files, then modeldiff's report for each model format."""
    base, other = os.path.relpath(pair.base, folder), os.path.relpath(pair.other, folder)
    files_a, files_b = list_files(pair.base, summary_name), list_files(pair.other, summary_name)
    out = ["--- %s%s" % (base, os.sep), "+++ %s%s" % (other, os.sep)]
    models: list[tuple[str, str]] = []
    def same_file(x: str, y: str) -> bool:
        return md5(os.path.join(pair.base, files_a[x])) == md5(os.path.join(pair.other, files_b[y]))

    # models, by format
    for fmt, exts in MODEL_FORMATS:
        a = [n for n in files_a if n.endswith(exts)]
        b = [n for n in files_b if n.endswith(exts)]
        pairs, only_a, only_b = pair_names(a, b, same_file)
        models += [(os.path.normpath(os.path.join(base, files_a[x])), os.path.normpath(os.path.join(other, files_b[y])))
                   for x, y in pairs]
        if only_b:
            out.append("  + %s model%s:%s" % (fmt, "s" if len(only_b) > 1 else "", _names(only_b, files_b)))
        if only_a:
            out.append("  - %s model%s:%s" % (fmt, "s" if len(only_a) > 1 else "", _names(only_a, files_a)))
    out += compare_textures(pair.base, files_a, pair.other, files_b)

    # the other files: by name, else the same content under another name
    def others(files: Files) -> list[str]:
        return sorted(n for n in files if not n.endswith(TEXTURES + COMPANIONS)
                      and not any(n.endswith(exts) for _f, exts in MODEL_FORMATS))
    others_a, others_b = others(files_a), others(files_b)
    only_b = [n for n in others_b if n not in others_a]
    only_a = [n for n in others_a if n not in others_b]
    for x in list(only_a):
        y = next((y for y in only_b if same_file(x, y)), None)
        if y is not None:
            only_a.remove(x)
            only_b.remove(y)
            out.append('  ~ renamed file: "%s" -> "%s" (same content)' % (files_a[x], files_b[y]))
    if only_b:
        out.append("  + other files:" + _names(only_b, files_b))
    if only_a:
        out.append("  - other files:" + _names(only_a, files_a))
    if len(out) == 2:
        out.append("  same files")
    # each model format's comparison
    for model_a, model_b in models:
        out.append("\n" + compare_files(model_a, model_b, folder, extra))
    if not models and not any(n.endswith(exts) for n in list(files_a) + list(files_b)
                              for _f, exts in MODEL_FORMATS):
        out.append("  ! no models in either folder")
    return "\n".join(out)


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
        report = compare(pair, folder, extra, args.name)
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
