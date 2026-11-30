"""
Render a node/edge dict as a Pyvis network for gr.HTML().

Everything the drawing needs is written into the page, so nothing is loaded from
the internet.  gr.HTML does not run scripts, so the page is put in an iframe.
"""

import html
import re

from pyvis.network import Network

SOURCE_COLORS = {
    "USC": "#4A90D9",
    "CFR": "#E67E22",
    "DOC": "#27AE60",
}
OTHER_COLOR = "#95A5A6"
HIGHLIGHT_COLOR = "#E74C3C"   # traversed or selected provisions

_OPTIONS = """
{
  "physics": {"enabled": true, "stabilization": {"iterations": 100}},
  "edges": {"arrows": {"to": {"enabled": true, "scaleFactor": 0.5}},
            "font": {"size": 10, "align": "middle"}},
  "nodes": {"font": {"size": 11}},
  "interaction": {"hover": true, "tooltipDelay": 200}
}
"""

# External stylesheets and scripts that Pyvis adds even in "in_line" mode
_EXTERNAL_RE = re.compile(
    r'<link\b[^>]*?href="(?!data:)[^"]*"[^>]*?/?>'
    r'|<script\b[^>]*?\bsrc="[^"]*"[^>]*>\s*</script>',
    re.IGNORECASE | re.DOTALL,
)

# The drawing stops moving once settled; clicking a node shows and copies its id
_CLICK_SCRIPT = """
<div id="lx-id" style="position:fixed;left:8px;bottom:8px;z-index:10;display:none;
 background:#111827;color:#fff;padding:6px 10px;border-radius:6px;
 font:12px monospace;user-select:all"></div>
<script>
// Hold the drawing still once it has settled, so provisions can be clicked
function lxSettle() { network.setOptions({ physics: false }); network.fit(); }
network.once("stabilizationIterationsDone", function () { setTimeout(lxSettle, 500); });
setTimeout(lxSettle, 4000);
// A drawing made inside a closed panel has no size until the panel opens
window.addEventListener("resize", function () {
  network.redraw(); network.fit();
});
network.on("click", function (event) {
  if (!event.nodes.length) return;
  var id = String(event.nodes[0]), box = document.getElementById("lx-id");
  var area = document.createElement("textarea");
  area.value = id; document.body.appendChild(area); area.select();
  var copied = false;
  try { copied = document.execCommand("copy"); } catch (e) {}
  area.remove();
  box.textContent = id; box.style.display = "block";
  box.title = copied ? "Copied" : "Select and copy this ID";
});
</script>
"""


def _plain(text: str) -> str:
    return str(text or "").replace("<", "‹").replace(">", "›")


def build_page(graph: dict, highlight_ids: set[str], height: str, title: str = "") -> str:
    """The self-contained Pyvis page for a graph."""
    net = Network(
        height=height, width="100%", directed=True, notebook=False,
        cdn_resources="in_line",
    )
    net.set_options(_OPTIONS)

    for node in graph["nodes"]:
        highlighted = node["id"] in highlight_ids
        net.add_node(
            node["id"],
            label=_plain(node.get("cite") or node["id"]),
            title=_plain(
                f"{node.get('cite', '')}\n{node.get('title', '')}\n"
                f"{node.get('url', '')}\nID: {node['id']}"
            ),
            color=HIGHLIGHT_COLOR if highlighted
            else SOURCE_COLORS.get(node.get("source"), OTHER_COLOR),
            shape="dot",
            size=16 if highlighted else 10,
        )

    shown = {n["id"] for n in graph["nodes"]}
    seen: set[tuple[str, str, str]] = set()
    for edge in graph["edges"]:
        key = (edge["from"], edge["to"], edge.get("label", ""))
        if key in seen or edge["from"] not in shown or edge["to"] not in shown:
            continue
        seen.add(key)
        net.add_edge(edge["from"], edge["to"], label=edge.get("label", ""), arrows="to")

    page = _EXTERNAL_RE.sub("", net.generate_html(notebook=False))
    if title:
        page = page.replace(
            "<body>",
            f"<body><h3 style='font-family:sans-serif;margin:8px'>{html.escape(title)}</h3>",
        )
    return page.replace("</body>", _CLICK_SCRIPT + "</body>")


def render_graph_html(
    graph: dict,                      # {"nodes": [...], "edges": [...]}
    highlight_ids: set[str] | None = None,
    height: str = "520px",
    title: str = "",
) -> str:
    """Return an HTML string for gr.HTML(). An empty graph gives a placeholder."""
    if not graph["nodes"]:
        return ("<p style='color:#888;padding:1em'>No provisions to display. "
                "Run a search to populate the graph.</p>")
    page = build_page(graph, highlight_ids or set(), height, title)
    frame_height = int(re.sub(r"\D", "", height) or 520) + (80 if title else 40)
    return (
        f'<iframe title="Legal provision graph" sandbox="allow-scripts" '
        f'allow="clipboard-write" style="width:100%;height:{frame_height}px;'
        f'border:1px solid #d1d5db;border-radius:8px;background:#fff" '
        f'srcdoc="{html.escape(page, quote=True)}"></iframe>'
    )
