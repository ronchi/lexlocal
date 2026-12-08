"""
A small, polite client for SEC EDGAR: data.sec.gov submissions, filing indexes,
the company-ticker list and EDGAR full-text search.

The SEC asks every automated client to identify itself with a User-Agent that
names the operator and a contact address, and to stay under 10 requests per
second.  This client refuses to run without a User-Agent, spaces requests out,
retries 429/5xx responses with back-off, and caches every download on disk.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import requests
from bs4 import BeautifulSoup

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
ARCHIVES_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{name}"
FULLTEXT_URL = "https://efts.sec.gov/LATEST/search-index"

# Exhibit types that normally hold agreements: plans of merger and purchase
# agreements (2), underwriting agreements (1), instruments (4), material
# contracts (10).
DEFAULT_EXHIBIT_PREFIXES = ("EX-10", "EX-2", "EX-1.", "EX-4")
_DOC_SUFFIXES = (".htm", ".html", ".txt")


class SecError(RuntimeError):
    pass


@dataclass(frozen=True)
class Exhibit:
    cik: int
    company: str
    accession: str          # with dashes: 0000320193-24-000123
    form: str
    filed: str              # YYYY-MM-DD
    ex_type: str            # EX-10.1
    filename: str
    description: str = ""

    @property
    def url(self) -> str:
        return ARCHIVES_URL.format(
            cik=self.cik, acc=self.accession.replace("-", ""), name=self.filename
        )


def valid_user_agent(ua: str) -> bool:
    """A usable User-Agent names the operator and gives an e-mail address."""
    return bool(ua and re.search(r"[^\s@]+@[^\s@]+\.[^\s@]+", ua) and len(ua.split()) >= 2)


class SecClient:
    def __init__(self, user_agent: str, cache_dir: Path, min_interval: float = 0.15,
                 session: requests.Session | None = None):
        if not valid_user_agent(user_agent):
            raise SecError(
                "The SEC requires a User-Agent that names you and gives a contact "
                'e-mail, for example "Jane Smith Law jane@example.com".'
            )
        self.user_agent = user_agent
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.min_interval = min_interval
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"})
        self._last = 0.0
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ http
    def _throttle(self) -> None:
        with self._lock:
            wait = self._last + self.min_interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()

    def get(self, url: str, params: dict | None = None, use_cache: bool = True) -> bytes:
        key = hashlib.sha256((url + json.dumps(params or {}, sort_keys=True)).encode()).hexdigest()
        path = self.cache_dir / key
        if use_cache and path.exists():
            return path.read_bytes()
        delay = 1.0
        for attempt in range(5):
            self._throttle()
            try:
                r = self.session.get(url, params=params, timeout=45)
            except requests.RequestException as exc:
                if attempt == 4:
                    raise SecError(f"Could not reach {url}: {exc}") from exc
            else:
                if r.status_code == 200:
                    if use_cache:
                        path.write_bytes(r.content)
                    return r.content
                if r.status_code == 404:
                    raise SecError(f"Not found: {url}")
                if r.status_code == 403:
                    raise SecError(
                        "The SEC refused the request (403). Check that your User-Agent "
                        "names you and gives a working e-mail, then wait a few minutes."
                    )
                if r.status_code not in (429, 500, 502, 503, 504) or attempt == 4:
                    raise SecError(f"SEC returned {r.status_code} for {url}")
            time.sleep(delay)
            delay *= 2
        raise SecError(f"Gave up on {url}")

    def get_json(self, url: str, params: dict | None = None, use_cache: bool = True):
        return json.loads(self.get(url, params, use_cache))

    # ------------------------------------------------------------- companies
    def resolve_company(self, query: str) -> list[dict]:
        """Find companies by ticker, CIK or name fragment."""
        q = query.strip()
        if q.isdigit():
            return [{"cik": int(q), "ticker": "", "title": ""}]
        data = self.get_json(TICKERS_URL)
        rows = [{"cik": int(v["cik_str"]), "ticker": v["ticker"], "title": v["title"]}
                for v in data.values()]
        exact = [r for r in rows if r["ticker"].lower() == q.lower()]
        if exact:
            return exact
        return [r for r in rows if q.lower() in r["title"].lower()][:25]

    def filings(self, cik: int, forms: tuple[str, ...] = ("8-K", "10-K", "10-Q"),
                since: str = "", until: str = "", include_older: bool = False) -> tuple[str, list[dict]]:
        """Return (company name, filings) from the data.sec.gov submissions API, newest first."""
        data = self.get_json(SUBMISSIONS_URL.format(cik=cik), use_cache=False)
        blocks = [data.get("filings", {}).get("recent", {})]
        if include_older:
            for f in data.get("filings", {}).get("files", []):
                blocks.append(self.get_json("https://data.sec.gov/submissions/" + f["name"]))
        out = []
        for b in blocks:
            for i, acc in enumerate(b.get("accessionNumber", [])):
                form, filed = b["form"][i], b["filingDate"][i]
                if forms and form not in forms:
                    continue
                if since and filed < since or until and filed > until:
                    continue
                out.append({"accession": acc, "form": form, "filed": filed})
        out.sort(key=lambda f: f["filed"], reverse=True)
        return data.get("name", ""), out

    def exhibits(self, cik: int, company: str, filing: dict,
                 prefixes: tuple[str, ...] = DEFAULT_EXHIBIT_PREFIXES) -> list[Exhibit]:
        """List a filing's agreement-type exhibits by reading its -index.htm page."""
        acc = filing["accession"]
        url = ARCHIVES_URL.format(cik=cik, acc=acc.replace("-", ""), name=f"{acc}-index.htm")
        return parse_filing_index(self.get(url), cik, company, filing, prefixes)

    # ------------------------------------------------------------- full text
    def fulltext(self, query: str, forms: tuple[str, ...] = (), since: str = "",
                 until: str = "", limit: int = 100) -> list[Exhibit]:
        """EDGAR full-text search (2001 onward); each hit is one document."""
        out: list[Exhibit] = []
        start = 0
        while len(out) < limit:
            params = {"q": query, "from": start}
            if forms:
                params["forms"] = ",".join(forms)
            if since or until:
                params.update(dateRange="custom", startdt=since or "2001-01-01",
                              enddt=until or time.strftime("%Y-%m-%d"))
            hits = self.get_json(FULLTEXT_URL, params).get("hits", {}).get("hits", [])
            if not hits:
                break
            for h in hits:
                ex = exhibit_from_hit(h)
                if ex:
                    out.append(ex)
            start += len(hits)
        return out[:limit]


def parse_filing_index(html: bytes | str, cik: int, company: str, filing: dict,
                       prefixes: tuple[str, ...]) -> list[Exhibit]:
    soup = BeautifulSoup(html, "lxml")
    out = []
    for row in soup.select("table.tableFile tr"):
        cells = row.find_all("td")
        if len(cells) < 4:
            continue
        link = cells[2].find("a")
        ex_type = cells[3].get_text(strip=True)
        if not link or not ex_type.upper().startswith(prefixes):
            continue
        name = link["href"].split("/")[-1]
        if not name.lower().endswith(_DOC_SUFFIXES):
            continue
        out.append(Exhibit(cik, company, filing["accession"], filing["form"], filing["filed"],
                           ex_type.upper(), name, cells[1].get_text(" ", strip=True)))
    return out


def exhibit_from_hit(hit: dict) -> Exhibit | None:
    src = hit.get("_source", {})
    adsh, _, name = hit.get("_id", "").partition(":")
    ex_type = (src.get("file_type") or "").upper()
    if not (adsh and name and src.get("ciks")) or not name.lower().endswith(_DOC_SUFFIXES):
        return None
    if not ex_type.startswith(DEFAULT_EXHIBIT_PREFIXES):
        return None
    company = re.sub(r"\s*\(CIK.*", "", (src.get("display_names") or [""])[0]).strip()
    company = re.sub(r"\s*\([A-Z0-9, .\-]+\)\s*$", "", company).strip()   # trailing "(TICKER)"
    return Exhibit(int(src["ciks"][0]), company, adsh, src.get("form", ""),
                   src.get("file_date", ""), ex_type, name, "")
