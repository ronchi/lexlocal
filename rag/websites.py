"""
Trusted websites as knowledge-base sources.

A site is fetched once (and again whenever it is refreshed): starting from an
address, LexLocal follows links that stay on the same host and under a chosen
path, up to a page limit, honouring the site's robots.txt.  Each web page is
saved as a Markdown file, and each linked PDF as itself, in

    <knowledge-base folder>/websites/<host>/

with a manifest, _lexlocal_site.json, that records the settings and the address
of every saved file.  The knowledge base is then indexed as usual, so questions
are answered from the local copy and nothing about them leaves the machine.

A file is rewritten only when the page has changed, so refreshing re-indexes
only what changed.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from urllib import robotparser
from urllib.parse import urldefrag, urljoin, urlparse, urlunparse

import httpx
from bs4 import BeautifulSoup, NavigableString, Tag
from bs4.element import PreformattedString

MANIFEST = "_lexlocal_site.json"
WEBSITES_DIR = "websites"
USER_AGENT = "Mozilla/5.0 (compatible; LexLocal legal research tool)"
MAX_BYTES = 25_000_000
DELAY_SECONDS = 1.0  # between requests, to be polite to the site

_SKIP_TAGS = {"script", "style", "noscript", "nav", "header", "footer", "aside",
              "form", "button", "svg", "iframe", "template", "select"}
_SKIP_SUFFIXES = {
    ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".ico", ".css", ".js",
    ".zip", ".gz", ".mp3", ".mp4", ".mov", ".avi", ".wav", ".doc", ".xls",
    ".ppt", ".pptx", ".docx", ".xlsx", ".exe", ".dmg", ".xml", ".json", ".rss",
}


# ── Addresses ─────────────────────────────────────────────────────────────────

def normalise_url(url: str) -> str:
    """Drop the fragment and a trailing "index.html"; lower-case the host."""
    url, _ = urldefrag(url.strip())
    p = urlparse(url)
    path = re.sub(r"/index\.html?$", "/", p.path or "/")
    return urlunparse((p.scheme.lower(), p.netloc.lower(), path, "", p.query, ""))


def default_prefix(start_url: str) -> str:
    """
    The path the crawl stays under when none is given: the start page's own
    folder, so https://agency.gov/guidance/index.html stays in /guidance/.
    """
    path = urlparse(normalise_url(start_url)).path
    return path if path.endswith("/") else path.rsplit("/", 1)[0] + "/"


def in_scope(url: str, host: str, prefix: str) -> bool:
    p = urlparse(url)
    if p.scheme not in ("http", "https") or p.netloc.lower() != host:
        return False
    if Path(p.path).suffix.lower() in _SKIP_SUFFIXES:
        return False
    return p.path.startswith(prefix) or p.path + "/" == prefix


def file_name_for(url: str, suffix: str) -> str:
    """A readable, unique file name for a page address."""
    p = urlparse(url)
    stem = p.path.strip("/")
    stem = re.sub(r"\.(html?|php|aspx?|jsp|pdf)$", "", stem, flags=re.I)
    if p.query:
        stem += "_" + p.query
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._") or "index"
    if len(stem) > 120:
        digest = hashlib.sha1(url.encode()).hexdigest()[:10]
        stem = f"{stem[:100]}_{digest}"
    return stem + suffix


def site_folder(kb_folder: str | Path, start_url: str) -> Path:
    return Path(kb_folder) / WEBSITES_DIR / urlparse(normalise_url(start_url)).netloc


# ── Pages to Markdown ─────────────────────────────────────────────────────────

def _inline(node) -> str:
    if isinstance(node, PreformattedString):  # comments, doctypes
        return ""
    if isinstance(node, NavigableString):
        return str(node)
    if not isinstance(node, Tag) or node.name in _SKIP_TAGS:
        return ""
    text = "".join(_inline(c) for c in node.children)
    if node.name == "br":
        return "\n"
    if node.name in ("strong", "b") and text.strip():
        return f"**{text.strip()}**"
    if node.name in ("em", "i") and text.strip():
        return f"*{text.strip()}*"
    return text


def _clean(text: str) -> str:
    return re.sub(r"[ \t\r\f\v]+", " ", text.replace("\xa0", " ")).strip()


def _blocks(node, out: list[str]) -> None:
    """Append Markdown blocks for *node* to *out*."""
    for child in node.children:
        if isinstance(child, PreformattedString):  # comments, doctypes
            continue
        if isinstance(child, NavigableString):
            if text := _clean(str(child)):
                out.append(text)
            continue
        if not isinstance(child, Tag) or child.name in _SKIP_TAGS:
            continue
        name = child.name
        if re.fullmatch(r"h[1-6]", name):
            if text := _clean(child.get_text(" ")):
                out.append("#" * int(name[1]) + " " + text)
        elif name in ("p", "blockquote", "pre", "dt", "dd", "figcaption", "caption"):
            if text := _clean(_inline(child)):
                out.append(("> " if name == "blockquote" else "") + text)
        elif name in ("ul", "ol"):
            items = [li for li in child.find_all("li", recursive=False)]
            lines = []
            for n, li in enumerate(items, 1):
                if text := _clean(li.get_text(" ")):
                    lines.append(f"{n}. {text}" if name == "ol" else f"- {text}")
            if lines:
                out.append("\n".join(lines))
        elif name == "table":
            rows = []
            for tr in child.find_all("tr"):
                cells = [_clean(c.get_text(" ")).replace("|", "/")
                         for c in tr.find_all(["th", "td"])]
                if any(cells):
                    rows.append("| " + " | ".join(cells) + " |")
            if rows:
                width = rows[0].count("|") - 1
                rows.insert(1, "|" + " --- |" * width)
                out.append("\n".join(rows))
        else:
            _blocks(child, out)


def page_to_markdown(html_text: str, url: str) -> tuple[str, str]:
    """
    (title, Markdown) for a web page: the main content only, without menus,
    headers and footers.  The first lines name the page and its address.
    """
    soup = BeautifulSoup(html_text, "lxml")
    title = _clean(soup.title.get_text()) if soup.title else ""
    body = (soup.find("main") or soup.find("article")
            or soup.find(attrs={"role": "main"}) or soup.body or soup)
    blocks: list[str] = []
    _blocks(body, blocks)
    first_h1 = next((i for i, b in enumerate(blocks) if b.startswith("# ")), None)
    if first_h1 is not None:
        heading = blocks.pop(first_h1)[2:]
    else:
        heading = re.split(r"\s[|–—]\s", title)[0].strip() or title or url
    text = "\n\n".join(blocks)
    return heading, f"# {heading}\n\nSource: <{url}>\n\n{text}\n"


def links_in(html_text: str, base_url: str) -> list[str]:
    soup = BeautifulSoup(html_text, "lxml")
    base = soup.find("base", href=True)
    base_url = urljoin(base_url, base["href"]) if base else base_url
    found = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href and not href.startswith(("mailto:", "tel:", "javascript:")):
            found.append(normalise_url(urljoin(base_url, href)))
    return list(dict.fromkeys(found))


# ── Manifest ──────────────────────────────────────────────────────────────────

def load_manifest(folder: Path) -> dict:
    try:
        return json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_manifest(folder: Path, manifest: dict) -> None:
    (folder / MANIFEST).write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def saved_sites(kb_folder: str | Path) -> list[dict]:
    """The websites saved in a knowledge base, from their manifests."""
    root = Path(kb_folder) / WEBSITES_DIR
    sites = []
    for manifest in sorted(root.glob(f"*/{MANIFEST}")) if root.is_dir() else []:
        data = load_manifest(manifest.parent)
        if data.get("start_url"):
            sites.append(data)
    return sites


_URL_CACHE: dict[Path, tuple[float, dict]] = {}


def page_url(kb_folder: str | Path, filename: str) -> str:
    """
    The web address a knowledge-base file was saved from, or "" for a file
    that did not come from a website.  *filename* is relative to the
    knowledge-base folder, as stored with each chunk.
    """
    parts = Path(filename).parts
    if len(parts) < 3 or parts[0] != WEBSITES_DIR:
        return ""
    manifest = Path(kb_folder) / parts[0] / parts[1] / MANIFEST
    try:
        mtime = manifest.stat().st_mtime
    except OSError:
        return ""
    cached = _URL_CACHE.get(manifest)
    if not cached or cached[0] != mtime:
        cached = (mtime, load_manifest(manifest.parent))
        _URL_CACHE[manifest] = cached
    page = cached[1].get("pages", {}).get("/".join(parts[2:]))
    return page.get("url", "") if page else ""


# ── Fetching ──────────────────────────────────────────────────────────────────

def _robots(client: httpx.Client, start_url: str) -> robotparser.RobotFileParser:
    p = urlparse(start_url)
    parser = robotparser.RobotFileParser()
    try:
        response = client.get(f"{p.scheme}://{p.netloc}/robots.txt")
        lines = response.text.splitlines() if response.status_code == 200 else []
    except httpx.HTTPError:
        lines = []
    parser.parse(lines)
    return parser


def fetch_site(
    start_url: str,
    kb_folder: str | Path,
    max_pages: int = 100,
    prefix: str | None = None,
    include_pdfs: bool = True,
    log: Callable[[str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    client: httpx.Client | None = None,
    delay: float = DELAY_SECONDS,
) -> dict:
    """
    Fetch a website into a knowledge-base folder.  Returns counts:
    {"saved", "changed", "unchanged", "skipped", "folder"}.
    """
    log = log or (lambda m: None)
    should_stop = should_stop or (lambda: False)
    start_url = normalise_url(start_url)
    p = urlparse(start_url)
    if p.scheme not in ("http", "https") or not p.netloc:
        raise ValueError(f"Not a web address: {start_url}")
    host = p.netloc
    prefix = prefix.strip() if prefix and prefix.strip() else default_prefix(start_url)
    if not prefix.startswith("/"):
        prefix = "/" + prefix
    folder = site_folder(kb_folder, start_url)
    folder.mkdir(parents=True, exist_ok=True)
    manifest = load_manifest(folder)
    pages: dict[str, dict] = manifest.get("pages", {})
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    own_client = client is None
    client = client or httpx.Client(
        headers={"User-Agent": USER_AGENT}, timeout=30, follow_redirects=True)
    counts = {"saved": 0, "changed": 0, "unchanged": 0, "skipped": 0}
    try:
        robots = _robots(client, start_url)
        queue, seen = [start_url], {start_url}
        log(f"Fetching {host}, pages under {prefix}, at most {max_pages}…")
        while queue and counts["saved"] + counts["changed"] + counts["unchanged"] < max_pages:
            if should_stop():
                log("Stopped.")
                break
            url = queue.pop(0)
            if not robots.can_fetch(USER_AGENT, url):
                log(f"  robots.txt asks us not to fetch {url}")
                counts["skipped"] += 1
                continue
            try:
                response = client.get(url)
                response.raise_for_status()
            except httpx.HTTPError as exc:
                log(f"  ✗ {url}: {exc}")
                counts["skipped"] += 1
                continue
            finally:
                time.sleep(delay)
            final = normalise_url(str(response.url))
            if final != url and not in_scope(final, host, prefix):
                counts["skipped"] += 1
                continue
            kind = response.headers.get("content-type", "").split(";")[0].lower()
            if len(response.content) > MAX_BYTES:
                log(f"  skipped {url}: larger than {MAX_BYTES // 1_000_000} MB")
                counts["skipped"] += 1
                continue
            if kind == "application/pdf" or final.lower().endswith(".pdf"):
                if not include_pdfs:
                    continue
                name, content = file_name_for(final, ".pdf"), response.content
                title = Path(urlparse(final).path).name
            elif kind in ("text/html", "application/xhtml+xml", ""):
                html_text = response.text
                for link in links_in(html_text, final):
                    if link not in seen and in_scope(link, host, prefix):
                        seen.add(link)
                        queue.append(link)
                title, markdown = page_to_markdown(html_text, final)
                if len(markdown) < 200:  # an empty shell, probably built by script
                    counts["skipped"] += 1
                    continue
                name, content = file_name_for(final, ".md"), markdown.encode("utf-8")
            else:
                continue
            path = folder / name
            digest = hashlib.sha256(content).hexdigest()
            if path.exists() and pages.get(name, {}).get("sha256") == digest:
                counts["unchanged"] += 1
            else:
                counts["changed" if path.exists() else "saved"] += 1
                path.write_bytes(content)
                log(f"  ✓ {title[:80]}")
            pages[name] = {"url": final, "title": title, "sha256": digest,
                           "fetched": now}
    finally:
        if own_client:
            client.close()
        manifest.update({
            "start_url": start_url, "prefix": prefix, "max_pages": max_pages,
            "include_pdfs": include_pdfs, "last_fetched": now, "pages": pages,
        })
        _save_manifest(folder, manifest)
    if queue and not should_stop():
        log(f"Reached the limit of {max_pages} pages; {len(queue)} more were found.")
    log(f"{host}: {counts['saved']} new, {counts['changed']} changed, "
        f"{counts['unchanged']} unchanged, {counts['skipped']} skipped.")
    return {**counts, "folder": str(folder)}


def refresh_sites(kb_folder: str | Path, log=None, should_stop=None) -> int:
    """Fetch every website saved in a knowledge base again.  Returns the count."""
    sites = saved_sites(kb_folder)
    for site in sites:
        fetch_site(site["start_url"], kb_folder, site.get("max_pages", 100),
                   site.get("prefix"), site.get("include_pdfs", True), log,
                   should_stop)
    return len(sites)
