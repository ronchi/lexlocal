"""Build and read a clause bank: one Markdown file per clause plus a JSONL index.

The bank's `clauses/` folder can be added to LexLocal as an ordinary knowledge
base (Markdown files), so the assistant can retrieve and compare clauses.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import date
from pathlib import Path
from typing import Callable

from .sec import DEFAULT_EXHIBIT_PREFIXES, Exhibit, SecClient, SecError
from .segment import (agreement_title, governing_law, html_to_paragraphs, split_clauses)

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "clausebank"
SETTINGS_FILE = DATA_DIR / "settings.json"
CACHE_DIR = DATA_DIR / "cache"
DEFAULT_FORMS = ("8-K", "10-K", "10-Q")
NOTICE = ("Source: public SEC filing. Clauses are drawn from agreements that other parties "
          "negotiated and many are redacted; a clause's presence here is not evidence that it "
          "is market, enforceable, or suitable for your matter.")


# ---------------------------------------------------------------- settings
def load_user_agent() -> str:
    if os.environ.get("CLAUSEBANK_USER_AGENT"):
        return os.environ["CLAUSEBANK_USER_AGENT"]
    try:
        return json.loads(SETTINGS_FILE.read_text()).get("user_agent", "")
    except (OSError, ValueError):
        return ""


def save_user_agent(ua: str) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps({"user_agent": ua.strip()}, indent=2))


def bank_dir(name: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._ -]", "_", name).strip() or "SEC Clause Bank"
    return DATA_DIR / "banks" / safe


def list_banks() -> list[str]:
    root = DATA_DIR / "banks"
    return sorted(p.name for p in root.iterdir() if p.is_dir()) if root.exists() else []


# ------------------------------------------------------------------- bank
class Bank:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.clauses_dir = self.path / "clauses"
        self.index_file = self.path / "clauses.jsonl"
        self.clauses_dir.mkdir(parents=True, exist_ok=True)
        self.records = self._load()
        self._seen = {r["id"] for r in self.records}
        self._done = {r["source"] for r in self.records} | self._load_done()

    def _load(self) -> list[dict]:
        if not self.index_file.exists():
            return []
        return [json.loads(l) for l in self.index_file.read_text(encoding="utf-8").splitlines() if l.strip()]

    @property
    def _done_file(self) -> Path:
        return self.path / "processed.txt"

    def _load_done(self) -> set[str]:
        return set(self._done_file.read_text().split()) if self._done_file.exists() else set()

    def mark_done(self, url: str) -> None:
        self._done.add(url)
        with self._done_file.open("a") as f:
            f.write(url + "\n")

    def is_done(self, url: str) -> bool:
        return url in self._done

    def add(self, ex: Exhibit, clause, gov_law: str, title: str) -> bool:
        """Write one clause.  Returns False if an identical clause is already banked."""
        norm = re.sub(r"\W+", " ", clause.text.lower()).strip()
        cid = hashlib.sha1(norm.encode()).hexdigest()[:12]
        if cid in self._seen:
            return False
        self._seen.add(cid)
        slug = re.sub(r"[^a-z0-9]+", "-", f"{clause.clause_type}-{ex.company}".lower()).strip("-")[:70]
        fname = f"{slug}-{ex.accession.replace('-', '')[-10:]}-{clause.number}-{cid[:6]}.md"
        rec = {
            "id": cid, "file": fname, "clause_type": clause.clause_type, "heading": clause.heading,
            "section": clause.number, "company": ex.company, "cik": ex.cik, "form": ex.form,
            "exhibit": ex.ex_type, "filed": ex.filed, "accession": ex.accession,
            "agreement": title or ex.description, "governing_law": gov_law,
            "source": ex.url, "chars": len(clause.text), "truncated": clause.truncated,
        }
        md = (
            "---\n" + "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in rec.items()
                                if k not in ("id", "file", "chars")) + f"\nretrieved: {date.today()}\n---\n\n"
            f"# {clause.clause_type} — {ex.company}\n\n"
            f"*{title or ex.description or ex.ex_type}; Section {clause.number}, “{clause.heading}”; "
            f"{ex.ex_type} to Form {ex.form} filed {ex.filed}"
            + (f"; governing law: {gov_law}" if gov_law else "") + f".*\n\n{clause.text}\n\n"
            f"---\n{NOTICE}\nSource: {ex.url}\n"
        )
        (self.clauses_dir / fname).write_text(md, encoding="utf-8")
        with self.index_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.records.append(rec)
        return True

    def text(self, rec: dict) -> str:
        p = self.clauses_dir / rec["file"]
        return p.read_text(encoding="utf-8") if p.exists() else ""

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for r in self.records:
            out[r["clause_type"]] = out.get(r["clause_type"], 0) + 1
        return dict(sorted(out.items(), key=lambda kv: -kv[1]))

    def search(self, clause_type: str = "", gov_law: str = "", company: str = "", text: str = "") -> list[dict]:
        out = []
        for r in self.records:
            if clause_type and r["clause_type"] != clause_type:
                continue
            if gov_law and r["governing_law"] != gov_law:
                continue
            if company and company.lower() not in r["company"].lower():
                continue
            if text and text.lower() not in self.text(r).lower():
                continue
            out.append(r)
        return out


# ------------------------------------------------------------------ build
def build_bank(
    client: SecClient, bank: Bank, *, companies: list[str] | None = None, phrase: str = "",
    forms: tuple[str, ...] = DEFAULT_FORMS, prefixes: tuple[str, ...] = DEFAULT_EXHIBIT_PREFIXES,
    since: str = "", until: str = "", max_exhibits: int = 50,
    clause_types: set[str] | None = None, log: Callable[[str], None] = print,
) -> dict:
    """Fetch exhibits (by company via data.sec.gov, or by full-text phrase) and bank their clauses."""
    stats = {"exhibits": 0, "clauses": 0, "duplicates": 0, "skipped": 0}
    exhibits: list[Exhibit] = []

    for q in companies or []:
        found = client.resolve_company(q)
        if not found:
            log(f"✗ No company matches “{q}”.")
            continue
        co = found[0]
        if len(found) > 1:
            log(f"“{q}” matches {len(found)} companies; using {co['title']} (CIK {co['cik']}).")
        name, filings = client.filings(co["cik"], forms, since, until)
        name = name or co["title"]
        log(f"{name}: {len(filings)} filing(s) of type {', '.join(forms)}")
        for f in filings:
            if len(exhibits) >= max_exhibits:
                break
            try:
                exhibits += client.exhibits(co["cik"], name, f, prefixes)
            except SecError as exc:
                log(f"  ⚠ {f['accession']}: {exc}")
    if phrase:
        log(f"Full-text search: {phrase!r}")
        exhibits += client.fulltext(phrase, forms, since, until, limit=max_exhibits)

    seen_urls, unique = set(), []
    for ex in exhibits:
        if ex.url not in seen_urls:
            seen_urls.add(ex.url)
            unique.append(ex)
    unique = unique[:max_exhibits]
    log(f"{len(unique)} exhibit(s) to read.")

    for i, ex in enumerate(unique, 1):
        if bank.is_done(ex.url):
            stats["skipped"] += 1
            continue
        try:
            paras = html_to_paragraphs(client.get(ex.url))
        except SecError as exc:
            log(f"  ⚠ {ex.url}: {exc}")
            continue
        clauses = split_clauses(paras, clause_types)
        gov, title = governing_law(paras), agreement_title(paras)
        added = sum(bank.add(ex, c, gov, title) for c in clauses)
        bank.mark_done(ex.url)
        stats["exhibits"] += 1
        stats["clauses"] += added
        stats["duplicates"] += len(clauses) - added
        log(f"[{i}/{len(unique)}] {ex.company} {ex.ex_type} ({ex.filed}): "
            f"{added} new clause(s)" + (f", {len(clauses) - added} duplicate(s)" if len(clauses) > added else ""))
    log(f"Done: {stats['clauses']} new clause(s) from {stats['exhibits']} exhibit(s); "
        f"{stats['duplicates']} duplicate(s), {stats['skipped']} already read.")
    return stats
