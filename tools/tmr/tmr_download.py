#!/usr/bin/env python3
"""Batch-download the assets of a game page on The Models Resource (models.spriters-resource.com).

The opposite of tmr_upload.py:
    python3 path/to/tmr_download.py https://models.spriters-resource.com/playstation/finalfantasy9/
    python3 path/to/tmr_download.py URL --dry-run           list the assets, download nothing
    python3 path/to/tmr_download.py URL --section Enemies   only some sections (repeatable)
    python3 path/to/tmr_download.py URL --extract           also unzip each zip next to it
    python3 path/to/tmr_download.py                         the game of tmr_rip.txt's page line

Each asset is saved as <out>/<section>/<asset name>.<ext> (by default <out> is a folder named
after the game's page, e.g. finalfantasy9/). Downloads are recorded in <out>/tmr_downloaded.tsv
and skipped on the next run, so an interrupted batch can be resumed by running the script again,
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
import os
import re
import sys
import tempfile
import time
import zipfile
from html.parser import HTMLParser
from typing import Callable, Dict, List, NamedTuple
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
    name: str       # as shown on the game page
    section: str    # the game page's section it's in


class Link(NamedTuple):
    href: str                   # absolute URL
    text: str                   # visible text, without icons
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
            self.links.append(Link(urljoin(self.base_url, html.unescape(href)),
                                   " ".join(" ".join(self._link_text).split()),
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


def game_assets(page: str, game_url: str) -> list[Asset]:
    """The assets linked from a game page, in page order (each once)."""
    game_path = urlparse(game_url).path.rstrip("/") + "/"
    found: dict[str, Asset] = {}
    for link in parse_page(page, game_url).links:
        u = urlparse(link.href)
        m = ASSET_LINK.search(u.path)
        if not m or not u.path.startswith(game_path):
            continue
        asset_id = m.group(1)
        name = " ".join(w for w in link.text.split() if w not in ICON_WORDS)
        old = found.get(asset_id)
        if old is None:
            found[asset_id] = Asset(asset_id, u._replace(query="", fragment="").geturl(), name, link.section)
        elif not old.name and name:   # (an image link first, then the name's link)
            found[asset_id] = old._replace(name=name)
    return list(found.values())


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


def read_done(path: str) -> dict[str, str]:
    """The assets already downloaded: {asset id: file}."""
    done: dict[str, str] = {}
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            for line in f.read().splitlines()[1:]:
                cols = line.split("\t")
                if len(cols) >= 4:
                    done[cols[0]] = cols[3]
    return done


def log_done(path: str, asset: Asset, file: str, url: str) -> None:
    new = not os.path.isfile(path)
    with open(path, "a", encoding="utf-8") as f:
        if new:
            f.write("asset_id\tsection\tname\tfile\tsource\ttime\n")
        f.write("\t".join([asset.asset_id, asset.section, asset.name, file, url,
                           datetime.datetime.now().isoformat(timespec="seconds")]) + "\n")


def file_extension(headers: str, url: str, head: bytes) -> str:
    """The downloaded file's extension: from the server's file name, the URL, or the content."""
    names: list[str] = re.findall(r'(?im)^content-disposition:.*?filename\*?=(?:UTF-8\'\')?"?([^";\r\n]+)', headers)
    for name in names[::-1] + [unquote(urlparse(url).path)]:
        ext = os.path.splitext(name.strip())[1].lower()
        if re.fullmatch(r"\.[a-z0-9]{1,5}", ext):
            return ext
    for sig, ext in ((b"PK", ".zip"), (b"\x89PNG", ".png"), (b"glTF", ".glb"), (b"7z\xbc\xaf", ".7z"),
                     (b"Rar!", ".rar"), (b"GIF8", ".gif")):
        if head.startswith(sig):
            return ext
    return ".bin"


def extract(zip_path: str) -> str:
    """Unzip into a folder named like the zip; returns that folder. Refuses paths leaving it."""
    folder = os.path.splitext(zip_path)[0]
    root = os.path.realpath(folder)
    with zipfile.ZipFile(zip_path) as z:
        for member in z.namelist():
            target = os.path.realpath(os.path.join(folder, member))
            if target != root and not target.startswith(root + os.sep):
                raise ValueError("unsafe path in the zip: %s" % member)
        z.extractall(folder)
    return folder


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

    def file(self, url: str, dest_stem: str, referer: str) -> tuple[str, str]:
        """Download url to dest_stem + its extension; returns (that path, the final URL)."""
        folder = os.path.dirname(dest_stem) or "."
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
                ext = file_extension(f.read(), final_url, head)
            dest = dest_stem + ext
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
    ap.add_argument("--extract", action="store_true",
        help="also unzip each zip, into a folder next to it")
    ap.add_argument("--auth", default=AUTH,
        help="file with your Cookie and User-Agent headers (optional)")
    ap.add_argument("--rip-info", default=RIP_INFO,
        help="where to find the page line, without a page argument")
    ap.add_argument("--timeout", type=float, default=STALL_TIMEOUT,
        help="give up when nothing is received for this many seconds (default %d)" % STALL_TIMEOUT)
    ap.add_argument("--debug", action="store_true",
        help="save the pages loaded, in <out>/%s/" % DEBUG_DIR)
    args = ap.parse_args()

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
        assets = game_assets(fetch.page(game_url, "game"), game_url)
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
    done = read_done(log)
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
            name = asset.name or info.get("name", "") or asset.asset_id
            stem = os.path.join(out, safe_name(asset.section or "(no section)"), safe_name(name))
            if any(os.path.exists(stem + e) for e in (".zip", ".png", ".glb", ".bin", ".7z", ".rar", ".gif")):
                stem += " (%s)" % asset.asset_id   # (two assets with the same name)
            path, url = fetch.file(link, stem, asset.url)
            size = os.path.getsize(path)
            print("  saved: %s (%s)" % (path, "%.1f MB" % (size / 1e6) if size >= 1e5
                                          else "%d KB" % (size // 1000) if size >= 1000 else "%d bytes" % size))
            if args.extract and path.endswith(".zip"):
                print("  extracted: %s/" % extract(path))
            log_done(log, asset, os.path.relpath(path, out), url)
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
