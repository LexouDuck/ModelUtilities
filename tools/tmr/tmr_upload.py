#!/usr/bin/env python3
"""Batch-upload model folders to The Models Resource (models.spriters-resource.com).

Run it from the root folder of the rip, after zip.sh has made the zips:
    cd ff9_models
    python3 path/to/tmr_upload.py --dry-run          check everything, send nothing
    python3 path/to/tmr_upload.py --limit 1          send one, then check it on the site
    python3 path/to/tmr_upload.py                    send the rest
    python3 path/to/tmr_upload.py ENEMY              only folders under ENEMY/

For each row of uploads.tsv (same table as zip.sh, columns named by its header row) it
sends the same form as the site's "Submit an Asset" page:
    name            the "name" column
    asset           <folder>.zip, next to the folder (made by zip.sh)
    icon            <folder>/icon-small.png   (148x125)
    preview-icon    <folder>/icon-large.png   (750x650)
    preview-model   <folder>/preview.glb
    section         the "category" column, matched to the game's existing sections
                    (case-insensitive, or as tmr_rip.txt's section lines say); otherwise a
                    new section
Optional columns: "notes" (overrides --notes), "credits", "tags" (tag IDs, comma-separated).

The game: tmr_rip.txt (made by zip.sh --init, "key=value" lines) says which one:
    page=https://models.spriters-resource.com/playstation/finalfantasy9/
                    the game's page on The Models Resource: uploads go to its "Add Asset" page
    game_id=4535    the game's and its platform's IDs on the site, sent with each upload.
    cat=12          Only needed if the upload page doesn't give them (they're read from its form):
                    then copy them from the "game" and "cat" fields of an upload sent by hand
                    (browser's network tab, the addasset request's payload).
    section=Summons -> Eidolon
                    uploads.tsv category -> name of an existing section on the game's page,
                    when they differ (one line each; categories that match no existing
                    section become new sections)

Your login: the script needs your browser's Cookie and User-Agent headers, in a file
(tmr_auth.txt by default) that you create and keep to yourself. Easiest: open the
upload page while logged in, open the browser's network tab, reload, right-click the
page request > Copy > Copy as cURL, and paste that into the file. A file with just
two lines, "Cookie: ..." and "User-Agent: ...", works too. The cookies are passed to
curl through stdin, never on the command line. Log out of the site when you are done:
that ends the session the cookies belong to.

Uploads already sent are recorded in tmr_uploaded.tsv and skipped on the next run,
so an interrupted batch can be resumed by running the script again. The site's
response to each upload is saved in tmr_responses/. If the network is lost, the script stops
after --timeout seconds (180 by default) without any data going through.
"""

from __future__ import annotations

import argparse
import datetime
import html
import os
import re
import struct
import subprocess
import sys
import time
from typing import Dict, Tuple

Row = Dict[str, str]                         # a row of uploads.tsv: column name -> value
Sections = Dict[str, Tuple[str, str]]        # lowercase section name -> (form value, displayed name)
Field = Tuple[str, str]                      # form field: (name, value)
FileField = Tuple[str, str, str]             # form file: (field name, path, MIME type)

SITE = "https://models.spriters-resource.com"
POST_URL = "https://upload-models.spriters-resource.com/process/addasset/"
SOURCE_SITE = "models"   # the form's "source_site" field
ID_FIELDS = (("game", "game_id"), ("cat", "cat"))   # form fields with the game's IDs, and their tmr_rip.txt keys

TABLE = "uploads.tsv"
RIP_INFO = "tmr_rip.txt"
AUTH = "tmr_auth.txt"
DONE_LOG = "tmr_uploaded.tsv"
RESPONSES = "tmr_responses"

MAX_ZIP = 250 * 1024 * 1024
ICONS: tuple[tuple[str, str, tuple[int, int]], ...] = (
    ("icon", "icon-small.png", (148, 125)),
    ("preview-icon", "icon-large.png", (750, 650))
)
PREVIEW = "preview.glb"


DEFAULT_NOTES = ""

# network timeouts (curl has none by default, so a lost connection made it wait forever)
CONNECT_TIMEOUT = 30    # seconds to reach the site
STALL_TIMEOUT = 180     # seconds without any data sent or received before giving up (--timeout)
# curl exit codes for network failures, and what they mean for an upload
CURL_ERRORS: dict[int, str] = {
    6: "could not resolve the site's address (no network?)",
    7: "could not connect to the site (no network?)",
    28: "the connection stalled (network lost?)",
    52: "the site closed the connection without answering",
    55: "the connection was lost while sending",
    56: "the connection was lost while receiving the answer",
}


# ---------------------------------------------------------------- table

def read_table(path: str) -> list[Row]:
    """Rows of the table as dicts, keyed by the header row's (lowercase) column names."""
    rows: list[Row] = []
    header: list[str] | None = None
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.rstrip("\r\n")
            if not line.strip() or line.startswith("#"):
                continue
            cells = line.split("\t")
            if header is None:
                names = [c.strip().lower() for c in cells]
                if "folder" in names:
                    header = names
                    continue
                header = ["category", "name", "folder"]
            row = {h: (cells[i].strip() if i < len(cells) else "") for i, h in enumerate(header)}
            rows.append(row)
    return rows


def read_done(path: str) -> set[str]:
    """The folders already uploaded (first column of the log)."""
    done: set[str] = set()
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip() and not line.startswith("#"):
                    done.add(line.split("\t")[0].strip())
    return done


def log_done(path: str, folder: str, status: str, location: str) -> None:
    new = not os.path.exists(path)
    with open(path, "a", encoding="utf-8") as f:
        if new:
            f.write("folder\ttime\thttp_status\tredirect\n")
        f.write("%s\t%s\t%s\t%s\n" % (folder, datetime.datetime.now().isoformat(timespec="seconds"),
                                      status, location))


# ---------------------------------------------------------------- the rip's details

def read_rip_info(path: str) -> tuple[dict[str, str], dict[str, str]]:
    """tmr_rip.txt's values ({key: value}, the last one of each key), and its section lines
    ({lowercase category: section name})."""
    info: dict[str, str] = {}
    aliases: dict[str, str] = {}
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key, value = key.strip().lower(), value.strip()
            if key == "section":
                category, sep, section = value.partition("->")
                if sep and category.strip() and section.strip():
                    aliases[category.strip().lower()] = section.strip()
            else:
                info[key] = value
    return info, aliases


def form_page_url(page: str) -> str:
    """The "Add Asset" page of a game, from the URL of the game's page (or of its Add Asset page)."""
    m = re.match(r"https?://models\.spriters-resource\.com(/[^?#]*)", page.strip())
    if not m or m.group(1).strip("/") == "":
        raise ValueError("not a page of %s: %r" % (SITE, page))
    path = "/" + m.group(1).strip("/") + "/"
    return SITE + (path if path.startswith("/addasset/") else "/addasset" + path)


# ---------------------------------------------------------------- login

def read_auth(path: str) -> tuple[str, str]:
    """Cookie and User-Agent from a pasted 'Copy as cURL' command or plain header lines."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    cookie: str | None = None
    agent: str | None = None
    m: re.Match[str] | None
    for m in re.finditer(r"""(?im)(?:-H\s+['"]|^\s*)(cookie|user-agent)\s*:\s*([^'"\r\n]+)""", text):
        if m.group(1).lower() == "cookie":
            cookie = m.group(2).strip()
        else:
            agent = m.group(2).strip()
    m = re.search(r"""(?:^|\s)(?:-b|--cookie)\s+(['"])(.*?)\1""", text, re.S)
    if m and not cookie:
        cookie = m.group(2).strip()
    m = re.search(r"""(?:^|\s)(?:-A|--user-agent)\s+(['"])(.*?)\1""", text, re.S)
    if m and not agent:
        agent = m.group(2).strip()
    if not cookie:
        sys.exit("%s: no Cookie header found." % path)
    if not agent:
        sys.exit("%s: no User-Agent header found (the site's Cloudflare cookie only works "
                 "with the browser's own User-Agent)." % path)
    return cookie, agent


def curl_config(cookie: str, agent: str, referer: str | None = None, timeout: float = STALL_TIMEOUT) -> str:
    """curl options passed on stdin (-K -), so the cookies don't show up in the process list.
    timeout: give up after this many seconds without any data sent or received."""
    def q(s: str) -> str:
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
    lines = ["header = " + q("Cookie: " + cookie), "user-agent = " + q(agent),
             "connect-timeout = %d" % CONNECT_TIMEOUT,
             # under 1 byte/s for that long: the connection is dead (while the site processes an
             # upload, nothing flows either: hence the generous default)
             "speed-limit = 1", "speed-time = %d" % max(1, round(timeout))]
    if referer:
        lines.append("referer = " + q(referer))
        lines.append("header = " + q("Origin: " + SITE))
    return "\n".join(lines) + "\n"


def run_curl(args: list[str], config: str) -> tuple[int, bytes, str]:
    """Runs curl with the options in config (on stdin); returns (exit code, output, error message)."""
    p = subprocess.run(["curl", "-sS", "-K", "-"] + args, input=config.encode(),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return p.returncode, p.stdout, p.stderr.decode(errors="replace").strip()


def looks_blocked(body: str) -> bool:
    # Cloudflare's challenge page (normal pages also load a challenge-platform script)
    return "<title>Just a moment...</title>" in body or "cf-chl-opt" in body


def fetch_form(form_page: str, cookie: str, agent: str,
               timeout: float = STALL_TIMEOUT) -> tuple[str, Sections, dict[str, str]]:
    """The upload page: checks the login, gives the session_key, the existing sections, and the
    form's hidden fields ({name: value})."""
    code, out, err = run_curl(["-w", "\n%{http_code}", form_page], curl_config(cookie, agent, timeout=timeout))
    if code:
        sys.exit("Could not load %s: %s" % (form_page, CURL_ERRORS.get(code, err)))
    body, _, status = out.decode("utf-8", "replace").rpartition("\n")
    if looks_blocked(body):
        sys.exit("Cloudflare blocked the request (HTTP %s). Copy fresh headers from the browser "
                 "into %s and try again." % (status, AUTH))
    if status == "404":
        sys.exit("%s: page not found. Is the page line of %s right?" % (form_page, RIP_INFO))
    if status != "200":
        sys.exit("Loading the upload page gave HTTP %s." % status)
    m = re.search(r'name="session_key"[^>]*value="([^"]*)"', body) \
        or re.search(r'value="([^"]*)"[^>]*name="session_key"', body)
    key = m.group(1) if m else ""
    if not key:  # the site's own script uses the "session" cookie's value
        m = re.search(r"(?:^|;\s*)session=([A-Za-z0-9]+)", cookie)
        key = m.group(1) if m else ""
    if not key or 'id="addasset"' not in body:
        sys.exit("The upload page has no upload form: are the cookies from a logged-in browser?")
    sections: Sections = {}
    m = re.search(r'<select name="section".*?</select>', body, re.S)
    for value, label in re.findall(r'<option value="(\d+)"[^>]*>([^<]*)</option>', m.group(0) if m else ""):
        sections[html.unescape(label).strip().lower()] = (value, html.unescape(label).strip())
    return key, sections, hidden_fields(body)


def hidden_fields(page: str) -> dict[str, str]:
    """The hidden fields of the upload form ({name: value}), or of the whole page if it isn't found."""
    m = re.search(r'<form[^>]*id="addasset".*?</form>', page, re.S)
    fields: dict[str, str] = {}
    for tag in re.findall(r"<input\b[^>]*>", m.group(0) if m else page, re.I):
        attrs = {k.lower(): html.unescape(v1 or v2) for k, v1, v2 in
                 re.findall(r'([\w-]+)\s*=\s*(?:"([^"]*)"|'"'"'([^'"'"']*)'"'"')', tag)}
        if attrs.get("type", "").lower() == "hidden" and attrs.get("name"):
            fields[attrs["name"]] = attrs.get("value", "")
    return fields


def game_ids(hidden: dict[str, str], info: dict[str, str]) -> dict[str, str]:
    """The form fields identifying the game ({'game': ..., 'cat': ...}): the upload form's hidden
    fields if it has them, else tmr_rip.txt's values. Exits if one is missing."""
    ids: dict[str, str] = {}
    for field, key in ID_FIELDS:
        value = hidden.get(field) or info.get(key, "")
        if not value:
            sys.exit("The upload page doesn't give the game's \"%s\" ID: add a \"%s=...\" line to %s.\n"
                     "(See --help: it's in the payload of an upload sent by hand, in the browser's "
                     "network tab.)" % (field, key, RIP_INFO))
        if info.get(key) and hidden.get(field) and info[key] != hidden[field]:
            print("  note: %s=%s in %s, but the upload page says %s: using %s"
                  % (key, info[key], RIP_INFO, hidden[field], hidden[field]))
        ids[field] = value
    return ids


# ---------------------------------------------------------------- checks

def png_size(path: str) -> tuple[int, int] | None:
    """(width, height) of a PNG file, or None if it isn't one."""
    with open(path, "rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    width, height = struct.unpack(">II", head[16:24])
    return width, height


def resolve_section(category: str, sections: Sections, aliases: dict[str, str]) -> tuple[str, str, str]:
    """(section, section-new, label) for a category. aliases: {lowercase category: section name}"""
    key = category.strip().lower()
    key = aliases.get(key, key).lower()
    if key in sections:
        value, label = sections[key]
        return value, "", label
    return "new", category.strip(), "NEW: " + category.strip()


def prepare(
    row: Row,
    sections: Sections,
    aliases: dict[str, str],
    args: argparse.Namespace,
) -> tuple[str, list[Field], list[FileField], str]:
    """The form for one row: (folder, fields, files, section label), or raises ValueError with the
    reason it can't be sent."""
    folder = row.get("folder", "").strip().strip("/")
    name = row.get("name", "").strip()
    category = row.get("category", "").strip()
    if not name:
        raise ValueError("no name")
    if not category:
        raise ValueError("no category")
    if not os.path.isdir(folder):
        raise ValueError("folder not found")
    zip_path = folder + ".zip"
    if not os.path.isfile(zip_path):
        raise ValueError("%s not found (run zip.sh first)" % zip_path)
    if os.path.getsize(zip_path) > MAX_ZIP:
        raise ValueError("%s is over 250 MB" % zip_path)
    if os.path.getmtime(zip_path) < os.path.getmtime(folder):
        print("  warning: %s is older than its folder; run zip.sh again?" % zip_path)

    files: list[FileField] = [("asset", zip_path, "application/zip")]
    for field, fname, size in ICONS:
        path = os.path.join(folder, fname)
        if not os.path.isfile(path):
            print("  warning: no %s" % fname)
            continue
        got = png_size(path)
        if got != size:
            raise ValueError("%s is %s, should be a %dx%d PNG" % (fname, "x".join(map(str, got)) if got else "not a PNG", *size))
        files.append((field, path, "image/png"))
    glb = os.path.join(folder, PREVIEW)
    if os.path.isfile(glb):
        files.append(("preview-model", glb, "model/gltf-binary"))
    else:
        print("  warning: no %s" % PREVIEW)

    section, section_new, label = resolve_section(category, sections, aliases)
    fields: list[Field] = [("name", name), ("section", section)]
    if section_new:
        fields.append(("section-new", section_new))
    credits = row.get("credits", "") or args.credits
    if credits:
        fields.append(("credits", credits))
    for tag in re.split(r"[,\s]+", row.get("tags", "")):
        if tag:
            if not tag.isdigit():
                raise ValueError("tag %r is not a tag ID" % tag)
            fields.append(("atags[]", tag))
    notes = row.get("notes", "") or args.notes
    if notes:
        fields.append(("notes", notes.replace("\\n", "\n")))
    return folder, fields, files, label


def file_arg(field: str, path: str, mime: str) -> str:
    # quoted so that commas, semicolons and spaces in paths are taken literally
    p = path.replace("\\", "\\\\").replace('"', '\\"')
    return "%s=@\"%s\";type=%s" % (field, p, mime)


# ---------------------------------------------------------------- upload

def upload(
    form_page: str,
    folder: str,
    fields: list[Field],
    files: list[FileField],
    key: str,
    cookie: str,
    agent: str,
    timeout: float = STALL_TIMEOUT,
) -> tuple[str, str, str]:
    """Sends the form; returns (http status, redirect URL, response body).
    Raises RuntimeError if it couldn't be sent, or no answer came back."""
    args = ["-w", "\n%{http_code}\t%{redirect_url}", POST_URL]
    for k, v in fields + [("session_key", key), ("source_site", SOURCE_SITE)]:
        args += ["--form-string", "%s=%s" % (k, v)]
    for field, path, mime in files:
        args += ["-F", file_arg(field, path, mime)]
    code, out, err = run_curl(args, curl_config(cookie, agent, form_page, timeout))
    if code in (6, 7):   # nothing was sent
        raise RuntimeError(CURL_ERRORS[code] + "; nothing was sent")
    if code in CURL_ERRORS:
        raise RuntimeError(
            "%s (%s).\n  The upload may still have reached the site: check your submissions there before "
            "running the script again,\n  or it would be sent twice (if it did arrive, add its folder to %s)."
            % (CURL_ERRORS[code], err, DONE_LOG))
    if code:
        raise RuntimeError("curl failed: %s" % err)
    body, _, tail = out.decode("utf-8", "replace").rpartition("\n")
    status, _, location = tail.partition("\t")
    os.makedirs(RESPONSES, exist_ok=True)
    with open(os.path.join(RESPONSES, folder.replace("/", "__") + ".html"), "w", encoding="utf-8") as f:
        f.write(body)
    return status, location, body


def page_message(body: str) -> str:
    """Short readable text from an HTML response (error messages, mostly)."""
    m = re.search(r'class="[^"]*(?:error|warning|success|notice)[^"]*"[^>]*>(.*?)</', body, re.S | re.I)
    text = m.group(1) if m else body
    text = re.sub(r"<(script|style).*?</\1>", " ", text, flags=re.S | re.I)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"\s+", " ", text).strip()[:300]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("prefix", nargs="?", default="",
        help="only folders starting with this path, e.g. ENEMY")
    ap.add_argument("--table", default=TABLE,
        help="a TSV table describing each uploaded asset's name, section, and optionally notes (default %s)" % TABLE)
    ap.add_argument("--auth", default=AUTH,
        help="file with your Cookie and User-Agent headers")
    ap.add_argument("--rip-info", default=RIP_INFO,
        help="file with the game's page, IDs and sections (made by zip.sh --init)")
    ap.add_argument("--dry-run", action="store_true",
        help="check every row and show what would be sent")
    ap.add_argument("--offline", action="store_true",
        help="with --dry-run: don't load the upload page (all categories shown as new sections)")
    ap.add_argument("--limit", type=int, default=0,
        help="stop after sending this many")
    ap.add_argument("--delay", type=float, default=20,
        help="seconds between uploads (default 20)")
    ap.add_argument("--timeout", type=float, default=STALL_TIMEOUT,
        help="give up when nothing is sent or received for this many seconds, e.g. when the network is lost (default %d)" % STALL_TIMEOUT)
    ap.add_argument("--notes", default=DEFAULT_NOTES,
        help="notes for every submission (a notes column in the table overrides it)")
    ap.add_argument("--notes-file",
        help="read --notes from a file")
    ap.add_argument("--credits", default="",
        help="contributors for every submission")
    args = ap.parse_args()
    if args.notes_file:
        with open(args.notes_file, encoding="utf-8") as f:
            args.notes = f.read().strip()
    if args.offline and not args.dry_run:
        ap.error("--offline only works with --dry-run")

    rows = read_table(args.table)
    prefix = args.prefix.strip("/")
    if prefix:
        rows = [r for r in rows if r.get("folder", "").strip("/") == prefix
                or r.get("folder", "").startswith(prefix + "/")]
    done = read_done(DONE_LOG)
    todo = [r for r in rows if r.get("folder", "").strip().strip("/") not in done]
    print("%d row(s), %d already uploaded, %d to go." % (len(rows), len(rows) - len(todo), len(todo)))

    if not os.path.isfile(args.rip_info):
        sys.exit("No %s here: run zip.sh --init first (it asks for the game's details)." % args.rip_info)
    info, aliases = read_rip_info(args.rip_info)
    form_page = ""
    if info.get("page"):
        try:
            form_page = form_page_url(info["page"])
        except ValueError as e:
            sys.exit("%s: %s" % (args.rip_info, e))
    elif not args.offline:
        sys.exit("%s has no page line: add the URL of the game's page on The Models Resource, e.g.\n"
                 "page=%s/playstation/finalfantasy9/" % (args.rip_info, SITE))

    sections: Sections
    ids: dict[str, str] = {}
    if args.offline:
        key, sections, cookie, agent = "", {}, "", ""
    else:
        cookie, agent = read_auth(args.auth)
        key, sections, hidden = fetch_form(form_page, cookie, agent, args.timeout)
        ids = game_ids(hidden, info)
        print("Logged in. Uploading to %s (game %s, cat %s)" % (form_page, ids["game"], ids["cat"]))
        print("Existing sections: %s" % ", ".join(v[1] for v in sections.values()))

    sent = failed = skipped = 0
    new_sections: dict[str, int] = {}
    for row in todo:
        if args.limit and sent >= args.limit:
            break
        folder = row.get("folder", "").strip().strip("/")
        if not row.get("name", "").strip():
            skipped += 1
            continue
        print("%s  ->  %s" % (folder, row.get("name", "")))
        try:
            folder, fields, files, label = prepare(row, sections, aliases, args)
            fields += list(ids.items())
        except ValueError as e:
            print("  skipped: %s" % e)
            skipped += 1
            continue
        if label.startswith("NEW: "):
            new_sections[label[5:]] = new_sections.get(label[5:], 0) + 1
        print("  section: %s;  files: %s" % (label, ", ".join(os.path.basename(p) for _, p, _ in files)))
        if args.dry_run:
            sent += 1
            continue
        if sent:
            time.sleep(args.delay)
        try:
            status, location, body = upload(form_page, folder, fields, files, key, cookie, agent, args.timeout)
        except RuntimeError as e:
            print("  FAILED: %s" % e)
            failed += 1
            break
        if looks_blocked(body):
            print("  FAILED: Cloudflare blocked the upload (HTTP %s). Copy fresh headers into %s." % (status, args.auth))
            failed += 1
            break
        if status not in ("200", "301", "302", "303") or "login" in location.lower():
            print("  FAILED: HTTP %s %s  %s" % (status, location, page_message(body)))
            failed += 1
            break
        log_done(DONE_LOG, folder, status, location)
        sent += 1
        print("  sent: HTTP %s%s" % (status, ("  ->  " + location) if location else ""))
        msg = page_message(body)
        if msg and status == "200":
            print("  site says: %s" % msg)

    verb = "would be sent" if args.dry_run else "sent"
    print("\n%d %s, %d skipped, %d failed." % (sent, verb, skipped, failed))
    if new_sections:
        print("New sections requested: " + ", ".join("%s (%d)" % kv for kv in sorted(new_sections.items())))
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
