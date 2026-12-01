"""
Lightweight check for the legal graph that LexGraph writes.  LexLocal calls this
before showing anything that depends on the graph.  Never raises.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from graph.schema import graph_exists


def graph_available(ladybug_dir: str) -> bool:
    """
    True if the graph database file is in *ladybug_dir*, meaning LexGraph has
    loaded at least one source.  The directory alone does not count: LexLocal
    creates it at start-up.
    """
    try:
        return graph_exists(ladybug_dir)
    except Exception:
        return False
