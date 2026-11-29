"""
Graph schema and database access for the legal knowledge graph.

The graph is stored with LadybugDB, the maintained successor to Kuzu (the Kuzu
project is archived and publishes no packages for current Python versions).
LadybugDB is embedded and file-based, and keeps Kuzu's API and Cypher dialect.

Only one read-write Database may be open per file, so a single handle is cached
per process and every operation opens its own lightweight Connection.
"""

import threading
from contextlib import contextmanager
from pathlib import Path

import ladybug

_DB_FILE = "graph.lbug"
# The engine's default buffer pool is a large share of RAM, which would compete
# with the Ollama models running on the same machine.
_BUFFER_POOL_BYTES = 1024 ** 3

_databases: dict[str, "ladybug.Database"] = {}
_open_lock = threading.Lock()
# The engine allows one write transaction at a time
write_lock = threading.RLock()

REL_TABLES: dict[str, tuple[str, str]] = {
    "CITES":          ("Provision", "Provision"),
    "AMENDS":         ("Provision", "Provision"),
    "DEFINES":        ("Provision", "Definition"),
    "INCORPORATES":   ("Provision", "Provision"),
    "DOCUMENT_CITES": ("Document",  "Provision"),
}

_NODE_TABLES = (
    "CREATE NODE TABLE IF NOT EXISTS Provision("
    "id STRING, title STRING, body STRING, source STRING, url STRING, "
    "type STRING, PRIMARY KEY(id))",
    "CREATE NODE TABLE IF NOT EXISTS Definition("
    "id STRING, term STRING, definition STRING, source STRING, PRIMARY KEY(id))",
    "CREATE NODE TABLE IF NOT EXISTS Document("
    "id STRING, title STRING, path STRING, source STRING, PRIMARY KEY(id))",
)


def initialize_graph(db_path: str) -> "ladybug.Database":
    """
    Open (or create) the graph database in directory *db_path* and create any
    missing tables.  Returns the process-wide Database handle.
    """
    directory = Path(db_path).resolve()
    key = str(directory)
    with _open_lock:
        if key not in _databases:
            directory.mkdir(parents=True, exist_ok=True)
            db = ladybug.Database(
                str(directory / _DB_FILE), buffer_pool_size=_BUFFER_POOL_BYTES,
            )
            conn = ladybug.Connection(db)
            try:
                for statement in _NODE_TABLES:
                    conn.execute(statement)
                for name, (src, dst) in REL_TABLES.items():
                    conn.execute(
                        f"CREATE REL TABLE IF NOT EXISTS {name}(FROM {src} TO {dst})"
                    )
            finally:
                conn.close()
            _databases[key] = db
        return _databases[key]


@contextmanager
def connect(db_path: str):
    """Yield a Connection to the graph at *db_path*, closing it afterwards."""
    conn = ladybug.Connection(initialize_graph(db_path))
    try:
        yield conn
    finally:
        conn.close()


def rows(conn, query: str, params: dict | None = None) -> list[list]:
    """Execute *query* and return all result rows as lists."""
    result = conn.execute(query, params or {})
    out = []
    while result.has_next():
        out.append(result.get_next())
    result.close()
    return out
