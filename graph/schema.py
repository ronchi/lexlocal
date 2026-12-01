"""
LadybugDB graph schema for the legal provision map.

LadybugDB is the maintained successor to Kuzu; import as `import ladybug as lb`.
The graph holds identifiers and relationships only, never statutory text.  Text
lives in LanceDB, in knowledge-base chunks tagged with provision ids.

LexGraph writes the graph and LexLocal only reads it.  There is no server between
them, so each operation opens the database, does its work and closes it, holding
a file lock so that one program never reads while the other is writing.
"""

import threading
from contextlib import contextmanager
from pathlib import Path

import ladybug as lb
from filelock import FileLock, Timeout

DB_FILE = "graph.lbug"
_LOCK_FILE = "graph.lock"
# The engine's default buffer pool is a large share of RAM, which would compete
# with the Ollama models running on the same machine.
_BUFFER_POOL_BYTES = 1024 ** 3
_LOCK_TIMEOUT_SECONDS = 60

# One Database per process at a time, whichever thread asks
_process_lock = threading.RLock()

REL_TABLES: dict[str, tuple[str, str]] = {
    "CITES":        ("Provision", "Provision"),
    "INCORPORATES": ("Provision", "Provision"),
    "AMENDS":       ("Provision", "Provision"),
    # A section to its subsections, and a subsection to those below it
    "CONTAINS":     ("Provision", "Provision"),
    "DEFINES":      ("Provision", "Definition"),
}

# Sections and subsections are both Provision nodes; a subsection's type ends in
# "-sub" ("usc-sub", "cfr-sub") and a CONTAINS link joins it to what it is part of.
# refs lists the provisions a section cites, including ones not loaded yet, so
# that links can be completed when their targets are loaded later.
_NODE_TABLES = (
    "CREATE NODE TABLE IF NOT EXISTS Provision("
    "id STRING, cite STRING, title STRING, source STRING, type STRING, "
    "title_num INT64, part_num INT64, section STRING, url STRING, "
    "refs STRING[], PRIMARY KEY(id))",
    "CREATE NODE TABLE IF NOT EXISTS Definition("
    "id STRING, term STRING, source STRING, PRIMARY KEY(id))",
)


class GraphBusy(RuntimeError):
    """The other program has been writing the graph for too long."""


def database_path(db_dir: str) -> Path:
    return Path(db_dir) / DB_FILE


def graph_exists(db_dir: str) -> bool:
    return database_path(db_dir).exists()


def open_graph(db_dir: str, read_only: bool = False) -> lb.Database:
    """
    Open the graph in directory *db_dir*.  A writable open creates the directory
    and any missing tables.  The caller must close the returned Database; use
    connect() unless there is a reason not to.
    """
    if not read_only:
        Path(db_dir).mkdir(parents=True, exist_ok=True)
    db = lb.Database(
        str(database_path(db_dir)), read_only=read_only,
        buffer_pool_size=_BUFFER_POOL_BYTES,
    )
    if not read_only:
        _ensure_schema(db)
    return db


def _ensure_schema(db: lb.Database) -> None:
    conn = lb.Connection(db)
    try:
        for statement in _NODE_TABLES:
            conn.execute(statement)
        for name, (src, dst) in REL_TABLES.items():
            conn.execute(f"CREATE REL TABLE IF NOT EXISTS {name}(FROM {src} TO {dst})")
    finally:
        conn.close()


@contextmanager
def connect(db_dir: str, read_only: bool = True):
    """
    Yield a Connection to the graph, closing the database afterwards.  Yields
    None for a read when no graph has been created yet.
    """
    if read_only and not graph_exists(db_dir):
        yield None
        return
    Path(db_dir).mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(Path(db_dir) / _LOCK_FILE), timeout=_LOCK_TIMEOUT_SECONDS)
    with _process_lock:
        try:
            lock.acquire()
        except Timeout as exc:
            raise GraphBusy(
                "The legal graph is being updated by another program. Try again shortly."
            ) from exc
        try:
            db = open_graph(db_dir, read_only=read_only)
            try:
                conn = lb.Connection(db)
                try:
                    yield conn
                finally:
                    conn.close()
            finally:
                db.close()
        finally:
            lock.release()


def rows(conn, query: str, params: dict | None = None) -> list[list]:
    """Execute *query* and return all result rows as lists."""
    result = conn.execute(query, params or {})
    out = []
    while result.has_next():
        out.append(result.get_next())
    result.close()
    return out
