"""Pieces of the user interface shared by LexLocal and LexGraph."""

import base64
import html
import queue
import threading

from config import LOGO_FILE

_MAX_LOGO_BYTES = 5_000_000


def header_html(title: str, subtitle: str) -> str:
    """
    The page header with the logo from assets/Logo.png in the upper-left corner.
    The file is read each time, so a replacement shows when the page is reloaded.
    """
    logo = ""
    try:
        if LOGO_FILE.is_file() and LOGO_FILE.stat().st_size <= _MAX_LOGO_BYTES:
            data = base64.b64encode(LOGO_FILE.read_bytes()).decode("ascii")
            logo = (
                f'<img src="data:image/png;base64,{data}" alt="Logo" '
                'style="max-height:72px;max-width:260px;width:auto;height:auto;'
                'flex:0 0 auto">'
            )
    except OSError:
        pass
    return (
        '<div style="display:flex;align-items:center;gap:18px;flex-wrap:wrap">'
        f"{logo}<div>"
        f'<h1 style="margin:0">{html.escape(title)}</h1>'
        f'<p style="margin:4px 0 0">{html.escape(subtitle)}</p></div></div>'
    )


def parse_numbers(text: str) -> list[int]:
    """Parse "26, 49" into [26, 49].  Raises ValueError on anything else."""
    items = [t for t in (text or "").replace(";", ",").replace(" ", ",").split(",") if t]
    if not all(t.isdigit() and int(t) > 0 for t in items):
        raise ValueError("Enter positive whole numbers separated by commas.")
    return list(dict.fromkeys(int(t) for t in items))


def stream_job(job):
    """
    Run job(log) in a background thread and yield the growing log text, the
    same way ingestion is streamed.
    """
    log_q: queue.Queue[str | None] = queue.Queue()

    def worker():
        try:
            job(log_q.put)
        except Exception as exc:
            log_q.put(f"✗ Failed: {exc}")
        finally:
            log_q.put(None)

    threading.Thread(target=worker, daemon=True).start()
    lines: list[str] = []
    while True:
        try:
            msg = log_q.get(timeout=2)
        except queue.Empty:
            yield "\n".join(lines) + "\n⏳ working…"
            continue
        if msg is None:
            break
        lines.append(msg)
        yield "\n".join(lines)
    yield "\n".join(lines) + "\n\n✅ Finished."


# Gradio's virtual table keeps the old number of visible rows after an update
# until it is scrolled.  Run this after changing a table's contents.
REDRAW_TABLES_JS = """
() => { for (const ms of [100, 600]) setTimeout(() => document
    .querySelectorAll('.virtual-table-viewport')
    .forEach(v => v.dispatchEvent(new Event('scroll'))), ms); }
"""
