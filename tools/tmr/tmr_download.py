#!/usr/bin/env python3
"""Batch-download the assets of a game page on The Models Resource (models.spriters-resource.com).

The opposite of tmr_upload.py:
    python3 path/to/tmr_download.py https://models.spriters-resource.com/playstation/finalfantasy9/
    python3 path/to/tmr_download.py URL --dry-run           list the assets, download nothing
    python3 path/to/tmr_download.py URL --section Enemies   only some sections (repeatable)
    python3 path/to/tmr_download.py URL --no-extract        keep the zips as they are
    python3 path/to/tmr_download.py --unzip-only FOLDER     only unzip the zips already in FOLDER
    python3 path/to/tmr_download.py                         the game of tmr_rip.txt's page line

Each asset is saved as <out>/<section>/<asset name>.<ext> (by default <out> is a folder named
after the game's page, e.g. finalfantasy9/), named after the asset page's Name, without the game's
name that the site may add at the end ("Abadon", not "Abadon - Final Fantasy VIII"); with
--original-names, under the name the site gives the file. Two assets with the same name in a
section: "Abadon (2).zip". Each zip is unzipped next to it (as is if it holds one folder, else
into a folder named like the zip), then deleted (--keep-zips keeps it). Downloads are recorded
in <out>/tmr_downloaded.tsv, with each asset's uploader and submission date, and skipped on the
next run, so an interrupted batch can be resumed by running the script again,
and running it again later only gets the assets added since.

The site has no "download all" button (zipping a whole game on the server would be too heavy),
so this downloads one asset after the other, waiting --delay seconds in between (5 by default):
please keep it that way.

Your login: like tmr_upload.py, the script uses your browser's Cookie and User-Agent headers from
tmr_auth.txt if there is one (see tmr_upload.py --help): the site is behind Cloudflare, which may
refuse requests without the cookies of a browser that passed its check. Without the file, it
tries without cookies.

If it finds no assets, or no download link on an asset's page, the site's layout may differ from
what this script expects: run it again with --debug, which saves the pages it loads in
<out>/tmr_debug/, to see what they contain.
"""

from __future__ import annotations

import argparse
import datetime
import html
import io
import os
import re
import sys
import tempfile
import time
import zipfile
from html.parser import HTMLParser
from collections import Counter
from typing import Callable, Dict, List, NamedTuple, Tuple
from urllib.parse import unquote, urljoin, urlparse

from tmr_upload import (AUTH, CURL_ERRORS, RIP_INFO, STALL_TIMEOUT, curl_config, looks_blocked,
                        read_auth, read_rip_info, run_curl)

DONE_LOG = "tmr_downloaded.tsv"
DEBUG_DIR = "tmr_debug"
DEFAULT_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0"
DEFAULT_DELAY = 5.0   # seconds between assets

# links to an asset's page: <game page>/asset/<id>/ (older layouts: /model/<id>/, /sheet/<id>/...)
ASSET_LINK = re.compile(r"/(?:asset|model|sheet|texture|sound)/(\d+)/?$")
# Material icon names, shown as text by icon fonts (not part of names)
ICON_WORDS = {"arrow_drop_down", "arrow_right", "arrow_left", "arrow_back", "arrow_forward",
              "expand_more", "expand_less", "folder_zip", "download", "comment", "undo", "favorite",
              "view_in_ar", "visibility", "image", "zoom_in", "zoom_out"}

Cells = List[str]                       # the texts of a table row's cells
Info = Dict[str, str]                   # asset page's info table: lowercase label -> value


class Asset(NamedTuple):
    asset_id: str
    url: str        # its page
    name: str       # as shown on the game page (cleaned up: see clean_name)
    section: str    # the game page's section it's in
    raw_name: str = ""   # its link's whole text, as the first versions of this script named files


class Link(NamedTuple):
    href: str                   # absolute URL
    text: str                   # visible text, without icons
    pieces: Tuple[str, ...]     # its pieces of text, and images' alt texts, in order
    icon: str                   # icon text (Material icon names) inside the link
    attrs: Dict[str, str]       # the <a> tag's attributes
    section: str                # the section (header) it comes after


# ---------------------------------------------------------------- HTML

class _PageParser(HTMLParser):
    """Collects a page's links (with the section header they come after), and its table rows."""

    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source",
            "track", "wbr"}

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.links: list[Link] = []
        self.rows: list[Cells] = []
        self.title = ""
        self.section = ""
        self._stack: list[tuple[str, str]] = []    # open elements: (tag, role)
        self._link: dict[str, str] | None = None    # the <a> being read: its attributes
        self._link_text: list[str] = []
        self._link_icon: list[str] = []
        self._cells: Cells | None = None
        self._cell: list[str] | None = None
        self._in_title = False

    def _inside(self, role: str) -> bool:
        return any(r == role for _t, r in self._stack)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        classes = a.get("class", "").lower().split()
        role = ""
        if any(c.startswith("material") for c in classes):
            role = "icon"
        elif "section" in classes or "section-header" in classes:
            role = "section"
        elif tag == "a" and self._link is None:
            role = "a"
            self._link, self._link_text, self._link_icon = a, [], []
        elif tag == "tr":
            self._cells = []
        elif tag in ("td", "th") and self._cells is not None:
            role, self._cell = "cell", []
        elif tag == "title":
            self._in_title = True
        if tag == "img" and self._link is not None:   # an image link: its alt text names it
            self._link_text.append(a.get("alt", ""))
        if tag not in self.VOID:
            self._stack.append((tag, role))

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        if not any(t == tag for t, _r in self._stack):
            return   # (a stray end tag)
        while self._stack:
            t, role = self._stack.pop()
            if role == "a" and self._link is not None:
                self._end_link()
            elif role == "cell" and self._cells is not None and self._cell is not None:
                self._cells.append(" ".join(" ".join(self._cell).split()))
                self._cell = None
            if t == "tr" and self._cells is not None:
                self.rows.append(self._cells)
                self._cells = None
            if t == tag:
                break

    def _end_link(self) -> None:
        assert self._link is not None
        href = self._link.get("href", "")
        if href and not href.startswith(("#", "javascript:", "mailto:")):
            pieces = tuple(" ".join(t.split()) for t in self._link_text if t.strip())
            self.links.append(Link(urljoin(self.base_url, html.unescape(href)), " ".join(pieces), pieces,
                                   " ".join(self._link_icon).strip(), self._link, self.section))
        self._link = None

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        text = data.strip()
        if not text:
            return
        if self._inside("icon"):
            if self._link is not None:
                self._link_icon.append(text)
            return
        if self._link is not None:
            self._link_text.append(text)
        elif self._inside("section"):
            # the header's last piece of text is its name (without its asset count: "[12] Enemies")
            words = [w for w in text.split() if w not in ICON_WORDS]
            name = re.sub(r"^\[\d+\]\s*|\s*\[\d+\]$", "", " ".join(words))
            if name and not re.fullmatch(r"\d+", name):
                self.section = name
        if self._cell is not None:
            self._cell.append(text)


def parse_page(page: str, url: str) -> _PageParser:
    p = _PageParser(url)
    p.feed(page)
    p.close()
    return p


def game_suffixes(names: list[str], title: str) -> set[str]:
    """The game's name, as asset names may end with it ("Abadon - Final Fantasy VIII"): the part after
    " - " that most names share (if most do), and the page title's first part."""
    suffixes = {title.split(" - ")[0].strip()} - {""}
    ends = Counter(n.rsplit(" - ", 1)[1].strip() for n in names if " - " in n)
    if ends:
        end, count = ends.most_common(1)[0]
        if count >= max(2, len(names) // 3):
            suffixes.add(end)
    return suffixes


def clean_name(pieces: tuple[str, ...] | list[str], suffixes: set[str]) -> str:
    """An asset's name from the pieces of text of its link (or its page): without the icons, without
    the game name at the end, and each piece once ("Abadon" + "Abadon - Final Fantasy VIII" -> "Abadon")."""
    out: list[str] = []
    for piece in pieces:
        piece = " ".join(w for w in piece.split() if w not in ICON_WORDS)
        for suffix in suffixes:
            if piece.lower().endswith(" - " + suffix.lower()):
                piece = piece[:-len(suffix) - 3].rstrip()
        if piece and piece.lower() not in (p.lower() for p in out):
            out.append(piece)
    name = " ".join(out)
    doubled = re.fullmatch(r"(?i)(.+) \1", name)   # (the same name twice in one piece of text)
    return doubled.group(1) if doubled else name


def game_assets(page: str, game_url: str) -> tuple[list[Asset], set[str]]:
    """The assets linked from a game page, in page order (each once), and the game's name(s) found at
    the end of their names (see game_suffixes)."""
    game_path = urlparse(game_url).path.rstrip("/") + "/"
    parsed = parse_page(page, game_url)
    links = []
    for link in parsed.links:
        u = urlparse(link.href)
        m = ASSET_LINK.search(u.path)
        if m and u.path.startswith(game_path):
            links.append((m.group(1), u._replace(query="", fragment="").geturl(), link))
    suffixes = game_suffixes([p for _i, _u, link in links for p in link.pieces], parsed.title)
    found: dict[str, Asset] = {}
    for asset_id, url, link in links:
        name = clean_name(link.pieces, suffixes)
        raw = " ".join(w for w in link.text.split() if w not in ICON_WORDS)
        old = found.get(asset_id)
        if old is None:
            found[asset_id] = Asset(asset_id, url, name, link.section, raw)
        elif not old.name and name:   # (an image link first, then the name's link)
            found[asset_id] = old._replace(name=name, raw_name=raw)
    return list(found.values()), suffixes


def asset_info(page: str, url: str) -> tuple[Info, str | None]:
    """An asset page's info table ({lowercase label: value}) and its download link (or None)."""
    p = parse_page(page, url)
    info: Info = {}
    for cells in p.rows:
        if len(cells) >= 2 and cells[0] and len(cells[0]) <= 40:
            info.setdefault(cells[0].rstrip(":").strip().lower(), cells[1])
    return info, download_link(p.links)


def download_link(links: list[Link]) -> str | None:
    """The asset's download link: a /download/ URL, or a link marked as a download (download
    attribute, "download" icon, text or title), or a link to the asset's file."""
    def marked(l: Link) -> bool:
        return (l.icon.lower() == "download" or l.text.lower() == "download"
                or "download" in (l.attrs.get("title", "") + l.attrs.get("aria-label", "")).lower())

    tests: list[Callable[[Link], bool]] = [
        lambda l: "/download/" in urlparse(l.href).path,
        lambda l: "download" in l.attrs,
        marked,
        lambda l: "/media/assets/" in l.href and urlparse(l.href).path.lower().endswith(".zip"),
    ]
    for test in tests:
        for link in links:
            if test(link):
                return link.href
    return None


# ---------------------------------------------------------------- files

def safe_name(name: str) -> str:
    """A file / folder name from an asset or section name."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().strip(".")
    return name[:120] or "_"


# tmr_downloaded.tsv's columns (file: what is kept of the download, relative to the log's folder:
# the folder it was unzipped into, or the file)
LOG_COLUMNS = ["asset_id", "section", "name", "file", "source", "time", "uploaded_by", "submitted"]
Row = Dict[str, str]


def read_log(path: str) -> list[Row]:
    """tmr_downloaded.tsv's rows, as {column: value} (also from older logs, with fewer columns)."""
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    if not lines:
        return []
    header = lines[0].split("\t")
    return [dict(zip(header, line.split("\t"))) for line in lines[1:] if line.strip()]


def write_log(path: str, rows: list[Row]) -> None:
    tmp = path + ".new"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\t".join(LOG_COLUMNS) + "\n")
        for row in rows:
            f.write("\t".join(row.get(c, "").replace("\t", " ") for c in LOG_COLUMNS) + "\n")
    os.replace(tmp, path)


def read_done(path: str) -> dict[str, str]:
    """The assets already downloaded: {asset id: file}."""
    return {row["asset_id"]: row.get("file", "") for row in read_log(path) if row.get("asset_id")}


def log_done(path: str, row: Row) -> None:
    """Add a row to the log (rewriting it if it has older columns)."""
    with open(path, encoding="utf-8") if os.path.isfile(path) else io.StringIO() as f:
        header = f.readline().rstrip("\n").split("\t")
    if header == LOG_COLUMNS:
        with open(path, "a", encoding="utf-8") as f:
            f.write("\t".join(row.get(c, "").replace("\t", " ") for c in LOG_COLUMNS) + "\n")
    else:
        write_log(path, read_log(path) + [row])


def find_log(folder: str) -> str | None:
    """The tmr_downloaded.tsv of a folder or of one of its parent folders."""
    d = os.path.abspath(folder)
    while True:
        if os.path.isfile(os.path.join(d, DONE_LOG)):
            return os.path.join(d, DONE_LOG)
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def iso_date(text: str) -> str:
    """The asset page's date ("September 21, 2025") as YYYY-MM-DD; as it is if it isn't one."""
    text = " ".join(text.split())
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%Y-%m-%d", "%d %B %Y", "%B %d, %Y %I:%M %p", "%b %d, %Y %I:%M %p"):
        try:
            return datetime.datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    return text


def info_value(info: Info, *labels: str) -> str:
    """The first of these rows of an asset page's info table that it has (lowercase labels)."""
    return next((info[label] for label in labels if info.get(label)), "")


def server_names(headers: str, url: str) -> list[str]:
    """The names the server gives the downloaded file (Content-Disposition), then the URL's, last first."""
    names: list[str] = re.findall(r'(?im)^content-disposition:.*?filename\*?=(?:UTF-8\'\')?"?([^";\r\n]+)', headers)
    return [unquote(n).strip() for n in names[::-1]] + [os.path.basename(unquote(urlparse(url).path))]


def file_extension(headers: str, url: str, head: bytes) -> str:
    """The downloaded file's extension: from the server's file name, the URL, or the content."""
    for name in server_names(headers, url):
        ext = os.path.splitext(name.strip())[1].lower()
        if re.fullmatch(r"\.[a-z0-9]{1,5}", ext):
            return ext
    for sig, ext in ((b"PK", ".zip"), (b"\x89PNG", ".png"), (b"glTF", ".glb"), (b"7z\xbc\xaf", ".7z"),
                     (b"Rar!", ".rar"), (b"GIF8", ".gif")):
        if head.startswith(sig):
            return ext
    return ".bin"


def free_path(path: str, is_file: bool = True) -> str:
    """path, or "path (2)", "path (3)"... if it already exists (for a file: "name (2).ext")."""
    stem, ext = os.path.splitext(path) if is_file else (path, "")
    n, candidate = 2, path
    while os.path.exists(candidate):
        candidate = "%s (%d)%s" % (stem, n, ext)
        n += 1
    return candidate


def zip_paths(z: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    """A zip's entries, without macOS's __MACOSX/ metadata."""
    return [m for m in z.infolist() if not m.filename.replace("\\", "/").startswith("__MACOSX/")]


def extracted_to(zip_path: str) -> str | None:
    """Where the zip was already unzipped (as extract() does), if all its files are there; else None."""
    parent = os.path.dirname(zip_path) or "."
    with zipfile.ZipFile(zip_path) as z:
        files = [m.filename.replace("\\", "/").lstrip("/") for m in zip_paths(z) if not m.is_dir()]
    if not files:
        return None
    tops = {p.split("/")[0] for p in files}
    # (as is, else in the folder named like the zip, or "name (2)"... if that name was taken)
    stem = os.path.splitext(zip_path)[0]
    candidates = [parent] if len(tops) == 1 and all("/" in p for p in files) else []
    candidates.append(stem)
    n = 2
    while os.path.isdir("%s (%d)" % (stem, n)):
        candidates.append("%s (%d)" % (stem, n))
        n += 1
    for root in candidates:
        if all(os.path.isfile(os.path.join(root, p)) for p in files):
            return os.path.join(root, *tops) if root == parent else root
    return None


def extract(zip_path: str) -> str:
    """Unzip next to the zip: as is if everything in it is in one top-level folder (and there's no
    folder of that name yet), else into a new folder named like the zip. Returns the folder with the
    files. Skips macOS's __MACOSX/ metadata; refuses paths that would leave the folder."""
    parent = os.path.dirname(zip_path) or "."
    with zipfile.ZipFile(zip_path) as z:
        members = zip_paths(z)
        paths = [m.filename.replace("\\", "/").lstrip("/") for m in members]
        tops = {p.split("/")[0] for p in paths}
        if len(tops) == 1 and all("/" in p for p in paths) and not os.path.exists(os.path.join(parent, *tops)):
            root, result = parent, os.path.join(parent, *tops)
        else:
            root = result = free_path(os.path.splitext(zip_path)[0], is_file=False)
        real_root = os.path.realpath(root)
        for p in paths:
            target = os.path.realpath(os.path.join(root, p))
            if target != real_root and not target.startswith(real_root + os.sep):
                raise ValueError("unsafe path in the zip: %s" % p)
        z.extractall(root, members)
    return result


# ---------------------------------------------------------------- network

class Fetcher:
    def __init__(self, cookie: str, agent: str, timeout: float, debug_dir: str | None) -> None:
        self.cookie, self.agent, self.timeout, self.debug_dir = cookie, agent, timeout, debug_dir

    def config(self, referer: str | None = None) -> str:
        config = curl_config(self.cookie, self.agent, None, self.timeout)
        if not self.cookie:   # (no empty Cookie header)
            config = "\n".join(l for l in config.split("\n") if not l.startswith('header = "Cookie:')) + "\n"
        if referer:
            config += 'referer = "%s"\n' % referer.replace('"', "%22")
        return config

    def page(self, url: str, debug_name: str, referer: str | None = None) -> str:
        """A page's HTML; raises RuntimeError if it can't be loaded."""
        code, out, err = run_curl(["-L", "-w", "\n%{http_code}", url], self.config(referer))
        if code:
            raise RuntimeError("%s: %s" % (url, CURL_ERRORS.get(code, err)))
        body, _, status = out.decode("utf-8", errors="replace").rpartition("\n")
        if self.debug_dir:
            os.makedirs(self.debug_dir, exist_ok=True)
            with open(os.path.join(self.debug_dir, debug_name + ".html"), "w", encoding="utf-8") as f:
                f.write(body)
        if looks_blocked(body) or status in ("401", "403"):
            raise PermissionError("%s: HTTP %s, refused (Cloudflare's check?). Put your browser's Cookie "
                                  "and User-Agent headers in %s (see tmr_upload.py --help)." % (url, status, AUTH))
        if status != "200":
            raise RuntimeError("%s: HTTP %s" % (url, status))
        return body

    def file(self, url: str, folder: str, stem: str | None, referer: str) -> tuple[str, str]:
        """Download url into folder, as stem + its extension (stem None: the name the server gives it),
        not replacing an existing file ("name (2).zip"...). Returns (its path, the final URL)."""
        os.makedirs(folder, exist_ok=True)
        fd, part = tempfile.mkstemp(suffix=".part", dir=folder)
        os.close(fd)
        headers = part + ".headers"
        try:
            code, out, err = run_curl(["-L", "-o", part, "-D", headers, "-w",
                                       "%{http_code}\t%{url_effective}\t%{content_type}", url],
                                      self.config(referer))
            if code:
                raise RuntimeError(CURL_ERRORS.get(code, err))
            status, final_url, ctype = (out.decode(errors="replace").split("\t") + ["", ""])[:3]
            with open(part, "rb") as f:
                head = f.read(512)
            if status != "200":
                raise RuntimeError("HTTP %s" % status)
            if not head:
                raise RuntimeError("empty file")
            if "text/html" in ctype or head.lstrip()[:15].lower().startswith((b"<!doctype html", b"<html")):
                raise RuntimeError("got a web page instead of a file (%s)" % final_url)
            with open(headers, encoding="latin-1") as f:
                header_text = f.read()
            ext = file_extension(header_text, final_url, head)
            name = safe_name(stem) + ext if stem is not None else ""
            if not name:
                name = next((safe_name(n) for n in server_names(header_text, final_url) if "." in n), "")
                name = name or "download" + ext
            dest = free_path(os.path.join(folder, name))
            os.replace(part, dest)
            return dest, final_url
        finally:
            for p in (part, headers):
                if os.path.exists(p):
                    os.remove(p)


# ---------------------------------------------------------------- main

def game_url_of(page: str) -> str:
    u = urlparse(page.strip())
    parts = [p for p in u.path.split("/") if p]
    if u.scheme not in ("http", "https") or len(parts) < 2:
        raise ValueError("not a game page's URL: %r" % page)
    if parts[0] == "addasset":   # (tmr_rip.txt's page line may be the Add Asset page)
        parts = parts[1:]
    return "%s://%s/%s/" % (u.scheme, u.netloc, "/".join(parts[:2]))


DOWNLOAD_EXTS = (".zip", ".png", ".glb", ".gltf", ".7z", ".rar", ".gif", ".bin")


def find_download(out: str, asset: Asset, claimed: set[str]) -> str | None:
    """An asset's download in out (its unzipped folder, or its file), found by the names the script
    gives them: "<section>/<name>", or "<name> (2)"... for the next assets of the same name, or the
    longer names of its first versions. None if there's none (that claimed doesn't hold)."""
    folder = os.path.join(out, safe_name(asset.section or "(no section)"))
    if not os.path.isdir(folder):
        return None
    for name in dict.fromkeys(n for n in (asset.name, asset.raw_name) if n):
        stem = os.path.join(folder, safe_name(name))
        n = 1
        while True:
            base = stem if n == 1 else "%s (%d)" % (stem, n)
            found = [p for p in [base] + [base + e for e in DOWNLOAD_EXTS] if os.path.exists(p)]
            if not found:
                break
            for p in found:
                if os.path.abspath(p) not in claimed:
                    return p
            n += 1
    return None


def unlogged_downloads(out: str, log: str, assets: list[Asset]) -> list[tuple[Asset, str]]:
    """The assets downloaded in out (found by find_download) that the log doesn't list:
    [(asset, its folder or file)]."""
    rows = read_log(log)
    logged = {r.get("asset_id") for r in rows}
    claimed = {os.path.abspath(os.path.join(out, r.get("file", ""))) for r in rows if r.get("file")}
    found: list[tuple[Asset, str]] = []
    for asset in assets:
        if asset.asset_id in logged:
            continue
        path = find_download(out, asset, claimed)
        if path is not None:
            claimed.add(os.path.abspath(path))
            found.append((asset, path))
    return found


def update_info(fetch: Fetcher, out: str, log: str, assets: list[Asset], game_url: str, delay: float) -> None:
    """Add the uploader and submission date to the log's rows that don't have them, from the asset pages;
    and add rows for the assets downloaded in out that the log doesn't list (or for all, without a log)."""
    rows = read_log(log)
    added = unlogged_downloads(out, log, assets)
    for asset, path in added:
        rows.append({"asset_id": asset.asset_id, "section": asset.section, "name": asset.name,
                     "file": os.path.relpath(path, out), "source": "", "time": ""})
    if added and os.path.isfile(log):
        print("%d downloaded asset(s) found in %s that %s doesn't list: adding them." % (len(added), out, DONE_LOG))
    elif added:
        print("%d downloaded asset(s) found in %s, without %s: recreating it." % (len(added), out, DONE_LOG))
    urls = {a.asset_id: a.url for a in assets}
    todo = [r for r in rows if not r.get("uploaded_by") and not r.get("submitted") and r.get("asset_id") in urls]
    print("%d downloaded asset(s) without uploader / date." % len(todo))
    if added and not todo:
        write_log(log, rows)
    for i, row in enumerate(todo):
        if i:
            time.sleep(delay)
        try:
            info, _link = asset_info(fetch.page(urls[row["asset_id"]], "asset-" + row["asset_id"], game_url),
                                     urls[row["asset_id"]])
        except (RuntimeError, PermissionError) as e:
            print("  STOPPED: %s" % e)
            break
        row["uploaded_by"] = info_value(info, "uploaded by", "uploader", "submitter", "submitted by")
        row["submitted"] = iso_date(info_value(info, "submitted", "date", "date added", "uploaded"))
        print("[%d/%d] %s: %s, %s" % (i + 1, len(todo), row.get("name") or row["asset_id"],
                                       row["uploaded_by"] or "?", row["submitted"] or "?"))
        write_log(log, rows)   # (after each: an interrupted run keeps what it got)


def unzip_all(folder: str, keep_zips: bool = False) -> None:
    """Unzip the zips in folder (and its subfolders) that aren't unzipped yet, then delete them
    (unless keep_zips), and update tmr_downloaded.tsv's file column."""
    if not os.path.isdir(folder):
        sys.exit("No such folder: %s" % folder)
    log = find_log(folder)
    rows = read_log(log) if log else []
    log_dir = os.path.dirname(log) if log else ""
    # (by name without the extension: "Abadon" before "Abadon (2)", as they were downloaded)
    zips = sorted((os.path.join(d, f) for d, _dirs, files in os.walk(folder) for f in files
                   if f.lower().endswith(".zip")),
                  key=lambda p: (os.path.dirname(p), os.path.splitext(os.path.basename(p))[0].lower()))
    done = skipped = deleted = failed = 0
    for path in zips:
        try:
            target = extracted_to(path)
            if target:
                skipped += 1
            else:
                target = extract(path)
                print("%s -> %s/" % (path, target))
                done += 1
            if not keep_zips:
                os.remove(path)
                deleted += 1
                for row in rows:   # (the log now points to the folder)
                    if log and os.path.abspath(os.path.join(log_dir, row.get("file", ""))) == os.path.abspath(path):
                        row["file"] = os.path.relpath(target, log_dir)
        except (OSError, ValueError, zipfile.BadZipFile) as e:
            print("%s: FAILED: %s" % (path, e))
            failed += 1
    if log and deleted:
        write_log(log, rows)
    print("\n%d zip(s) unzipped, %d already unzipped, %d deleted, %d failed." % (done, skipped, deleted, failed))
    if failed:
        sys.exit(1)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("page", nargs="?",
        help="the game's page (default: the page line of tmr_rip.txt)")
    ap.add_argument("--out",
        help="folder to save into (default: named after the game's page)")
    ap.add_argument("--section", action="append", default=[], metavar="NAME",
        help="only the assets of this section (case-insensitive; repeatable)")
    ap.add_argument("--dry-run", action="store_true",
        help="list the assets, download nothing")
    ap.add_argument("--limit", type=int, default=0,
        help="download at most N assets")
    ap.add_argument("--delay", type=float, default=DEFAULT_DELAY,
        help="seconds to wait between assets (default %g)" % DEFAULT_DELAY)
    ap.add_argument("--no-extract", dest="extract", action="store_false",
        help="keep the zips as they are (by default, each is unzipped next to it, as is if it holds "
             "one folder, else into a folder named like the zip, then deleted)")
    ap.add_argument("--unzip-only", metavar="FOLDER",
        help="download nothing: unzip the zips in FOLDER (and its subfolders) that aren't unzipped yet, "
             "then delete them (unless --keep-zips), "
             "as the downloads are")
    ap.add_argument("--update-info", action="store_true",
        help="download nothing: add the uploader and submission date of the assets already downloaded "
             "to %s, where they're missing (from downloads made before they were recorded); and add the "
             "assets downloaded in <out> that it doesn't list (or recreate it)" % DONE_LOG)
    ap.add_argument("--keep-zips", action="store_true",
        help="keep the zips once unzipped (by default they're deleted)")
    ap.add_argument("--original-names", action="store_true",
        help="save each file under the name the site gives it, instead of the asset's name")
    ap.add_argument("--auth", default=AUTH,
        help="file with your Cookie and User-Agent headers (optional)")
    ap.add_argument("--rip-info", default=RIP_INFO,
        help="where to find the page line, without a page argument")
    ap.add_argument("--timeout", type=float, default=STALL_TIMEOUT,
        help="give up when nothing is received for this many seconds (default %d)" % STALL_TIMEOUT)
    ap.add_argument("--debug", action="store_true",
        help="save the pages loaded, in <out>/%s/" % DEBUG_DIR)
    args = ap.parse_args()

    if args.unzip_only:
        unzip_all(args.unzip_only, args.keep_zips)
        return

    page = args.page
    if not page:
        info, _aliases = read_rip_info(args.rip_info) if os.path.isfile(args.rip_info) else ({}, {})
        page = info.get("page", "")
        if not page:
            sys.exit("Give the game's page (its URL), or run this where %s has a page line." % args.rip_info)
    try:
        game_url = game_url_of(page)
    except ValueError as e:
        sys.exit(str(e))
    out = args.out or urlparse(game_url).path.strip("/").split("/")[-1]
    debug_dir = os.path.join(out, DEBUG_DIR) if args.debug else None

    cookie, agent = "", DEFAULT_AGENT
    if os.path.isfile(args.auth):
        cookie, agent = read_auth(args.auth)
    else:
        print("(no %s: trying without your browser's cookies)" % args.auth)
    fetch = Fetcher(cookie, agent, args.timeout, debug_dir)

    try:
        assets, suffixes = game_assets(fetch.page(game_url, "game"), game_url)
    except (RuntimeError, PermissionError) as e:
        sys.exit("Could not load the game's page: %s" % e)
    if not assets:
        sys.exit("No assets found on %s.\nIf the game has some, the page's layout isn't what this script "
                 "expects: run it again with --debug and look at %s." % (game_url, os.path.join(out, DEBUG_DIR)))
    sections: list[str] = []
    for a in assets:
        if a.section not in sections:
            sections.append(a.section)
    print("%s: %d asset(s) in %d section(s)." % (game_url, len(assets), len(sections)))

    if args.section:
        wanted = {s.strip().lower() for s in args.section}
        unknown = wanted - {s.lower() for s in sections}
        if unknown:
            sys.exit("No section named %s. The sections: %s" % (", ".join(sorted(unknown)), ", ".join(sections)))
        assets = [a for a in assets if a.section.lower() in wanted]

    log = os.path.join(out, DONE_LOG)
    if args.update_info:
        update_info(fetch, out, log, assets, game_url, args.delay)
        return
    unlogged = unlogged_downloads(out, log, assets)
    if unlogged:
        sys.exit("%d asset(s) seem already downloaded in %s, but %s doesn't list them (e.g. %s).\n"
                 "Run with --update-info first, to add them to it (or delete them to download them again)."
                 % (len(unlogged), out, DONE_LOG, unlogged[0][1]))
    done = read_done(log)
    missing_info = sum(1 for row in read_log(log) if not row.get("uploaded_by") and not row.get("submitted"))
    if missing_info:
        print("(%d downloaded asset(s) have no uploader / date in %s: --update-info adds them)" % (missing_info, log))
    todo = [a for a in assets if not (a.asset_id in done and os.path.exists(os.path.join(out, done[a.asset_id])))]
    print("%d to download, %d already downloaded." % (len(todo), len(assets) - len(todo)))
    if args.limit:
        todo = todo[:args.limit]
    if args.dry_run:
        for section in sections:
            names = ["%s (%s)" % (a.name or "?", a.asset_id) for a in todo if a.section == section]
            if names:
                print("\n%s:\n  %s" % (section or "(no section)", "\n  ".join(names)))
        return

    got = failed = 0
    for i, asset in enumerate(todo):
        if i:
            time.sleep(args.delay)
        label = "%s / %s" % (asset.section or "(no section)", asset.name or asset.asset_id)
        print("[%d/%d] %s" % (i + 1, len(todo), label))
        try:
            info, link = asset_info(fetch.page(asset.url, "asset-" + asset.asset_id, game_url), asset.url)
            if link is None:
                raise RuntimeError("no download link on %s" % asset.url)
            # the asset page's Name row, else the game page's link (both without the game's name)
            name = clean_name([info.get("name", "")], suffixes) or asset.name or asset.asset_id
            folder = os.path.join(out, safe_name(asset.section or "(no section)"))
            path, url = fetch.file(link, folder, None if args.original_names else name, asset.url)
            size = os.path.getsize(path)
            print("  saved: %s (%s)" % (path, "%.1f MB" % (size / 1e6) if size >= 1e5
                                          else "%d KB" % (size // 1000) if size >= 1000 else "%d bytes" % size))
            kept = path
            if args.extract and path.endswith(".zip"):
                kept = extract(path)
                if not args.keep_zips:
                    os.remove(path)
                print("  extracted: %s/%s" % (kept, "" if args.keep_zips else " (zip deleted)"))
                if args.keep_zips:
                    kept = path
            log_done(log, {
                "asset_id": asset.asset_id, "section": asset.section, "name": name,
                "file": os.path.relpath(kept, out), "source": url,
                "time": datetime.datetime.now().isoformat(timespec="seconds"),
                "uploaded_by": info_value(info, "uploaded by", "uploader", "submitter", "submitted by"),
                "submitted": iso_date(info_value(info, "submitted", "date", "date added", "uploaded")),
            })
            got += 1
        except PermissionError as e:
            print("  STOPPED: %s" % e)
            failed += 1
            break
        except RuntimeError as e:
            if any(msg in str(e) for msg in CURL_ERRORS.values()):   # network: stop, resume later
                print("  STOPPED (network): %s" % e)
                failed += 1
                break
            print("  FAILED: %s" % e)
            failed += 1
        except (OSError, ValueError, zipfile.BadZipFile) as e:
            print("  FAILED: %s" % e)
            failed += 1
    print("\n%d downloaded, %d failed." % (got, failed))
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
