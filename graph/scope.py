"""
The research-scope file exchanged between LexGraph and LexLocal.

    {"version": 1, "scope_ids": [...], "hops": 1,
     "exported_at": "2026-11-29T14:30:00", "note": "optional"}
"""

import json
from datetime import datetime
from pathlib import Path

SCOPE_VERSION = 1
MIN_HOPS, MAX_HOPS = 1, 3
_MAX_FILE_BYTES = 5_000_000


class ScopeError(ValueError):
    """The file is not a usable scope file."""


def validate_scope(data) -> dict:
    """Return a clean copy of *data*, or raise ScopeError saying what is wrong."""
    if not isinstance(data, dict):
        raise ScopeError("The file does not contain a scope object.")
    version = data.get("version")
    if type(version) is not int or version != SCOPE_VERSION:
        raise ScopeError(
            f"Unsupported scope version {version!r}; this program reads version "
            f"{SCOPE_VERSION}."
        )
    ids = data.get("scope_ids")
    if not isinstance(ids, list) or not ids \
            or not all(isinstance(i, str) and i.strip() for i in ids):
        raise ScopeError('"scope_ids" must be a non-empty list of provision ids.')
    hops = data.get("hops")
    if type(hops) is not int or not MIN_HOPS <= hops <= MAX_HOPS:
        raise ScopeError(f'"hops" must be a whole number from {MIN_HOPS} to {MAX_HOPS}.')
    exported = data.get("exported_at")
    if not isinstance(exported, str):
        raise ScopeError('"exported_at" must be a date and time.')
    try:
        datetime.fromisoformat(exported)
    except ValueError as exc:
        raise ScopeError('"exported_at" must be a date and time.') from exc
    note = data.get("note", "")
    if not isinstance(note, str):
        raise ScopeError('"note" must be text.')
    return {
        "version": SCOPE_VERSION,
        "scope_ids": list(dict.fromkeys(i.strip() for i in ids)),
        "hops": hops, "exported_at": exported, "note": note,
    }


def load_scope(path: str | Path) -> dict:
    path = Path(str(path).strip()).expanduser()
    if not path.is_file():
        raise ScopeError(f"File not found: {path}")
    if path.stat().st_size > _MAX_FILE_BYTES:
        raise ScopeError("The file is too large to be a scope file.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ScopeError(f"The file is not valid JSON: {exc}") from exc
    return validate_scope(data)


def save_scope(scope_ids: list[str], hops: int, folder: Path, note: str = "") -> Path:
    """Write a new scope_{timestamp}.json in *folder* and return its path."""
    scope = validate_scope({
        "version": SCOPE_VERSION, "scope_ids": list(scope_ids), "hops": int(hops),
        "exported_at": datetime.now().isoformat(timespec="seconds"), "note": note,
    })
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    path, n = folder / f"scope_{stamp}.json", 2
    while path.exists():
        path, n = folder / f"scope_{stamp}_{n}.json", n + 1
    path.write_text(json.dumps(scope, indent=2), encoding="utf-8")
    return path
