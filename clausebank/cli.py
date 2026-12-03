"""Command line:  uv run python -m clausebank.cli build --bank "SEC Clauses" --company AAPL ..."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from clausebank.bank import (Bank, DEFAULT_FORMS, CACHE_DIR, bank_dir, build_bank, load_user_agent,
                             save_user_agent)
from clausebank.sec import DEFAULT_EXHIBIT_PREFIXES, SecClient, SecError
from clausebank.segment import TAXONOMY


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Build a contract clause bank from SEC EDGAR filings.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--bank", default="SEC Clause Bank")
    b.add_argument("--company", action="append", default=[], help="ticker, CIK or name (repeatable)")
    b.add_argument("--phrase", default="", help="EDGAR full-text search phrase")
    b.add_argument("--forms", default=",".join(DEFAULT_FORMS))
    b.add_argument("--exhibits", default=",".join(DEFAULT_EXHIBIT_PREFIXES), help="exhibit type prefixes")
    b.add_argument("--since", default="")
    b.add_argument("--until", default="")
    b.add_argument("--max-exhibits", type=int, default=25)
    b.add_argument("--types", default="", help="comma list of clause types (default: all)")
    b.add_argument("--user-agent", default="", help='"Name email@example.com"; saved for next time')
    sub.add_parser("types")
    s = sub.add_parser("stats")
    s.add_argument("--bank", default="SEC Clause Bank")
    a = ap.parse_args(argv)

    if a.cmd == "types":
        print("\n".join(TAXONOMY))
        return 0
    if a.cmd == "stats":
        bank = Bank(bank_dir(a.bank))
        print(f"{len(bank.records)} clauses in {bank.clauses_dir}")
        for t, n in bank.counts().items():
            print(f"  {n:5d}  {t}")
        return 0
    if a.user_agent:
        save_user_agent(a.user_agent)
    try:
        client = SecClient(a.user_agent or load_user_agent(), CACHE_DIR)
        bank = Bank(bank_dir(a.bank))
        build_bank(
            client, bank, companies=a.company, phrase=a.phrase,
            forms=tuple(x for x in a.forms.split(",") if x),
            prefixes=tuple(x.strip().upper() for x in a.exhibits.split(",") if x),
            since=a.since, until=a.until, max_exhibits=a.max_exhibits,
            clause_types={t.strip() for t in a.types.split(",") if t.strip()} or None,
        )
    except SecError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1
    print(f"\nAdd this folder to LexLocal as a knowledge base: {bank.clauses_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
