"""
ClauseBank — build a contract clause bank from SEC EDGAR filings.

    Run with:  uv run clausebank/app.py        then open http://localhost:7862

Companies are read through the SEC's data.sec.gov submissions API; a phrase can
instead be searched with EDGAR full-text search.  Each clause becomes one
Markdown file; add the bank's clauses folder to LexLocal as a knowledge base.

Copyright, 2026 by Ronald L. Chichester
This application is distributed under the MIT license.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import gradio as gr
import pandas as pd

from clausebank.bank import (Bank, CACHE_DIR, DEFAULT_FORMS, NOTICE, bank_dir, build_bank,
                             list_banks, load_user_agent, save_user_agent)
from clausebank.sec import DEFAULT_EXHIBIT_PREFIXES, SecClient, SecError, valid_user_agent
from clausebank.segment import TAXONOMY
from ui_common import header_html, stream_job

DEFAULT_PORT = 7862
_COLS = ["Type", "Heading", "Company", "Filed", "Governing law", "Exhibit"]
_CSS = "footer { display: none !important; }"


def _frame(records: list[dict]) -> pd.DataFrame:
    return pd.DataFrame([[r["clause_type"], r["heading"], r["company"], r["filed"],
                          r["governing_law"], r["exhibit"]] for r in records], columns=_COLS)


def _split(s: str) -> list[str]:
    return [x.strip() for x in (s or "").replace("\n", ",").split(",") if x.strip()]


def build_ui() -> gr.Blocks:
    state = {"rows": []}

    def save_ua(ua):
        if not valid_user_agent(ua):
            return '⚠ Enter your name (or firm) and an e-mail, e.g. "Jane Smith Law jane@example.com".'
        save_user_agent(ua)
        return "✅ Saved. It is sent to the SEC with every request."

    def run_build(bank_name, companies, phrase, forms, exhibits, since, until, max_ex, types):
        def job(log):
            if not (_split(companies) or phrase.strip()):
                raise ValueError("Enter at least one company or a search phrase.")
            client = SecClient(load_user_agent(), CACHE_DIR)
            build_bank(
                client, Bank(bank_dir(bank_name)), companies=_split(companies), phrase=phrase.strip(),
                forms=tuple(_split(forms)), prefixes=tuple(x.upper() for x in _split(exhibits)),
                since=since.strip(), until=until.strip(), max_exhibits=int(max_ex),
                clause_types=set(types) or None, log=log,
            )
            log(f"Clauses folder (add it to LexLocal as a knowledge base): {bank_dir(bank_name) / 'clauses'}")
        yield from stream_job(job)

    def browse(bank_name, ctype, law, company, text):
        if not bank_name:
            return pd.DataFrame(columns=_COLS), "", "Choose a bank."
        bank = Bank(bank_dir(bank_name))
        state["rows"] = bank.search(ctype or "", law or "", company or "", text or "")
        summary = f"{len(state['rows'])} of {len(bank.records)} clauses. " + \
            ", ".join(f"{t}: {n}" for t, n in list(bank.counts().items())[:8])
        return _frame(state["rows"]), "", summary

    def show(bank_name, evt: gr.SelectData):
        try:
            rec = state["rows"][evt.index[0]]
        except (IndexError, TypeError):
            return ""
        body = Bank(bank_dir(bank_name)).text(rec)
        return body.split("---\n", 2)[-1] if body else ""

    with gr.Blocks(title="ClauseBank") as demo:
        gr.HTML(header_html("ClauseBank", "A contract clause bank from SEC EDGAR filings — for LexLocal"))
        with gr.Tabs():
            with gr.Tab("Build"):
                ua = gr.Textbox(label="Your name and e-mail (the SEC requires this on every request)",
                                value=load_user_agent(), placeholder="Jane Smith Law jane@example.com")
                ua_msg = gr.Markdown()
                bank_name = gr.Textbox(label="Bank name", value="SEC Clause Bank")
                with gr.Row():
                    companies = gr.Textbox(label="Companies (tickers, CIKs or names, comma-separated)",
                                           placeholder="TSLA, 0000320193, Westlake")
                    phrase = gr.Textbox(label="…or EDGAR full-text phrase",
                                        placeholder='"governed by the laws of the State of Texas" indemnification')
                with gr.Row():
                    forms = gr.Textbox(label="Filing forms", value=", ".join(DEFAULT_FORMS))
                    exhibits = gr.Textbox(label="Exhibit types (prefixes)", value=", ".join(DEFAULT_EXHIBIT_PREFIXES))
                with gr.Row():
                    since = gr.Textbox(label="Filed on/after (YYYY-MM-DD)")
                    until = gr.Textbox(label="Filed on/before (YYYY-MM-DD)")
                    max_ex = gr.Number(label="Max exhibits to read", value=25, precision=0, minimum=1, maximum=500)
                types = gr.Dropdown(list(TAXONOMY), multiselect=True, label="Clause types (empty = all)")
                go = gr.Button("Build / extend bank", variant="primary")
                log = gr.Textbox(label="Progress", lines=14, interactive=False)
                gr.Markdown(NOTICE)
            with gr.Tab("Browse"):
                with gr.Row():
                    bank_pick = gr.Dropdown(list_banks(), label="Bank", value=(list_banks() or [None])[0])
                    refresh = gr.Button("↻ Refresh banks")
                with gr.Row():
                    ctype = gr.Dropdown([""] + list(TAXONOMY), label="Clause type", value="")
                    law = gr.Textbox(label="Governing law (e.g. Texas)")
                    company = gr.Textbox(label="Company contains")
                    text = gr.Textbox(label="Text contains")
                find = gr.Button("Search")
                summary = gr.Markdown()
                table = gr.Dataframe(headers=_COLS, interactive=False)
                clause_view = gr.Textbox(label="Selected clause (click a row)", lines=14, interactive=False)

        gr.on(triggers=[ua.blur, ua.submit], fn=save_ua, inputs=ua, outputs=ua_msg)
        go.click(run_build, [bank_name, companies, phrase, forms, exhibits, since, until, max_ex, types], log)
        refresh.click(lambda: gr.update(choices=list_banks()), None, bank_pick)
        find.click(browse, [bank_pick, ctype, law, company, text], [table, clause_view, summary])
        table.select(show, bank_pick, clause_view)
    return demo


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--lan", action="store_true")
    a = ap.parse_args()
    build_ui().queue().launch(server_name="0.0.0.0" if a.lan else "127.0.0.1", server_port=a.port,
                              css=_CSS, theme=gr.themes.Soft())


if __name__ == "__main__":
    main()
