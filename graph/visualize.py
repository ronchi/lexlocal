"""
Render a node/edge dict as a Pyvis network for gr.HTML().

Everything the drawing needs is written into the page, so nothing is loaded from
the internet.  gr.HTML does not run scripts, so the page is put in an iframe.
"""

import html
import json
import math
import re

from pyvis.network import Network

from graph import caselaw
from graph.citations import case_link, current_url

# The most provisions any one drawing shows
MAX_VIEW_NODES = 200

SOURCE_COLORS = {
    "USC": "#4A90D9",
    "CFR": "#E67E22",
    "TX": "#8E44AD",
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
// window.lxFocus, when set, lists the nodes the first view should show
function lxFit() { network.fit(window.lxFocus ? { nodes: window.lxFocus } : {}); }
function lxSettle() { network.setOptions({ physics: false }); lxFit(); }
network.once("stabilizationIterationsDone", function () { setTimeout(lxSettle, 500); });
setTimeout(lxSettle, 4000);
// A drawing made inside a closed panel has no size until the panel opens
window.addEventListener("resize", function () {
  network.redraw(); lxFit();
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


# Double-clicking a node opens the official page for it in a new browser tab
_OPEN_SCRIPT = """
<script>
network.on("doubleClick", function (event) {
  if (!event.nodes.length) return;
  var url = window.lxUrls[String(event.nodes[0])];
  if (url) { window.open(url, "_blank", "noopener,noreferrer"); return; }
  var box = document.getElementById("lx-id");
  box.textContent = String(event.nodes[0]) + " (no link for this provision)";
  box.style.display = "block";
});
</script>
"""


# Right-clicking a node offers a CourtListener search for the provision (newest
# first) in a new tab, and asks the page below the drawing to list the cases.
_CONTEXT_SCRIPT = """
<script>
(function () {
  var menu = document.createElement("div");
  menu.style.cssText = "position:fixed;display:none;z-index:99;background:#fff;color:#111;" +
    "border:1px solid #9ca3af;border-radius:6px;box-shadow:0 4px 12px rgba(0,0,0,.25);" +
    "font:13px sans-serif;min-width:260px;padding:4px 0";
  document.body.appendChild(menu);
  function hide() { menu.style.display = "none"; }
  function item(label, href, onclick) {
    var a = document.createElement(href ? "a" : "div");
    a.textContent = label;
    a.style.cssText = "display:block;padding:6px 14px;cursor:pointer;color:#111;text-decoration:none";
    a.onmouseover = function () { a.style.background = "#e5e7eb"; };
    a.onmouseout = function () { a.style.background = ""; };
    if (href) { a.href = href; a.target = "_blank"; a.rel = "noopener noreferrer"; }
    a.addEventListener("click", function () { if (onclick) onclick(); hide(); });
    menu.appendChild(a);
  }
  network.on("oncontext", function (params) {
    params.event.preventDefault();
    var id = network.getNodeAt(params.pointer.DOM);
    var info = id === undefined ? null : window.lxCase[String(id)];
    hide();
    if (!info) return;
    network.selectNodes([id]);
    menu.innerHTML = "";
    var head = document.createElement("div");
    head.textContent = info.cite;
    head.style.cssText = "padding:4px 14px 6px;font-weight:600;border-bottom:1px solid #e5e7eb";
    menu.appendChild(head);
    item("Search CourtListener, newest first (new tab)", info.url);
    if (info.texasUrl) item("…Texas state courts only (new tab)", info.texasUrl);
    item("List cases in the table below", null, function () {
      window.parent.postMessage({lexgraph: "cases", id: String(id)}, "*");
    });
    var e = params.event.srcEvent || params.event;
    menu.style.display = "block";
    menu.style.left = Math.min(e.clientX, window.innerWidth - 280) + "px";
    menu.style.top = Math.min(e.clientY, window.innerHeight - 140) + "px";
  });
  document.addEventListener("click", function (ev) { if (!menu.contains(ev.target)) hide(); });
  document.addEventListener("keydown", function (ev) { if (ev.key === "Escape") hide(); });
})();
</script>
"""


def _case_links(graph: dict) -> dict:
    """Per provision: its citation and the CourtListener searches for it."""
    out = {}
    for n in graph["nodes"]:
        cite = n.get("cite") or ""
        url = caselaw.web_url(cite)
        if url:
            out[n["id"]] = {
                "cite": cite, "url": url,
                "texasUrl": caselaw.web_url(cite, texas_state_only=True) if caselaw.is_texas(cite) else "",
            }
    return out


def _script_json(value) -> str:
    """A value that can be written inside a <script> element."""
    return json.dumps(value).replace("<", "\\u003c")


def _plain(text: str) -> str:
    return str(text or "").replace("<", "‹").replace(">", "›")


def build_page(graph: dict, highlight_ids: set[str], height: str, title: str = "") -> str:
    """The self-contained Pyvis page for a graph."""
    net = Network(
        height=height, width="100%", directed=True, notebook=False,
        cdn_resources="in_line",
    )
    net.set_options(_OPTIONS)

    links = {n["id"]: current_url(n.get("url")) for n in graph["nodes"]}
    for node in graph["nodes"]:
        highlighted = node["id"] in highlight_ids
        net.add_node(
            node["id"],
            label=_plain(node.get("cite") or node["id"]),
            title=_plain(
                f"{node.get('cite', '')}\n{node.get('title', '')}\n"
                f"{links[node['id']]}\nID: {node['id']}"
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
        if edge.get("label") == "CONTAINS":  # a subsection, not a citation
            net.add_edge(
                edge["from"], edge["to"], title="contains", dashes=True,
                color="#bbbbbb", arrows="",
            )
        else:
            net.add_edge(
                edge["from"], edge["to"], label=edge.get("label", ""), arrows="to")

    # Only web addresses may be opened
    urls = {i: url for i, url in links.items() if url.startswith("https://")}
    page = _finish_page(net).replace(
        "</body>",
        f"<script>window.lxUrls = {_script_json(urls)};</script>"
        f"<script>window.lxCase = {_script_json(_case_links(graph))};</script>"
        f"{_OPEN_SCRIPT}{_CONTEXT_SCRIPT}</body>",
    )
    if title:
        page = page.replace(
            "<body>",
            f"<body><h3 style='font-family:sans-serif;margin:8px'>{html.escape(title)}</h3>",
        )
    return page


def _finish_page(net: Network) -> str:
    """The network's page with nothing external and with click-to-copy ids."""
    page = _EXTERNAL_RE.sub("", net.generate_html(notebook=False))
    return page.replace("</body>", _CLICK_SCRIPT + "</body>")


def _iframe(page: str, frame_height: int, label: str, links: bool = False) -> str:
    """*links* lets the drawing open web pages in new tabs."""
    sandbox = "allow-scripts"
    if links:
        sandbox += " allow-popups allow-popups-to-escape-sandbox"
    return (
        f'<iframe title="{html.escape(label)}" sandbox="{sandbox}" '
        f'allow="clipboard-write" style="width:100%;height:{frame_height}px;'
        f'border:1px solid #d1d5db;border-radius:8px;background:#fff" '
        f'srcdoc="{html.escape(page, quote=True)}"></iframe>'
    )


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
    return _iframe(page, frame_height, "Legal provision graph", links=True)


# ── Knowledge-base citation maps and response provenance ──────────────────────

# One palette across the three drawings
COLORS = {
    "kb_found":    "#2E86C1",  # blue: knowledge-base provision (found in the graph)
    "neighbor_in": "#E67E22",  # orange: in the graph but not in the KB (a gap)
    "traversed":   "#E74C3C",  # red: consulted for the response
    "context":     "#555555",  # grey: graph neighbour shown for context
}
# Citation map colours, by kind of authority
KIND_COLORS = {"USC": "#4A90D9", "CFR": "#E67E22", "TX": "#8E44AD", "CASE": "#27AE60"}
SOURCE_SHAPE = {"USC": "diamond", "CFR": "square", "TX": "triangle", "CASE": "dot"}
_SHAPE_NAMES = "◆ U.S.C.   ■ C.F.R.   ▲ Texas   ● case or other"

_DARK = "#1a1a2e"
_GRID_STEP = (270, 80)
_GRID_FONT = {"size": 22, "color": "#ffffff"}


def _kind(node_id: str) -> str:
    return node_id.split("-")[0] if "-" in node_id else "UNK"


def _dark_network(height: str, physics: dict) -> Network:
    net = Network(
        height=height, width="100%", bgcolor=_DARK, font_color="white",
        notebook=False, cdn_resources="in_line",
    )
    net.set_options(json.dumps({
        "physics": physics,
        "nodes": {"font": {"size": 11, "color": "#ffffff"}},
        "edges": {
            "arrows": {"to": {"enabled": True, "scaleFactor": 0.4}},
            "font": {"size": 9, "color": "#aaaaaa", "strokeWidth": 0},
        },
        "interaction": {"hover": True, "tooltipDelay": 200},
    }))
    return net


def _grid(position: int, total: int) -> dict:
    """A fixed place for a node drawn without physics, filling rows left to right."""
    columns = max(1, math.ceil(math.sqrt(total * 0.5)))
    return {
        "x": (position % columns) * _GRID_STEP[0],
        "y": (position // columns) * _GRID_STEP[1],
    }


def _edge_style(rel: str) -> dict:
    """Dashed and unpointed where a section contains a subsection."""
    if rel == "CONTAINS":
        return {"title": rel, "color": "#555555", "dashes": True, "arrows": ""}
    return {"title": rel, "color": "#777777"}


def _message(text: str) -> str:
    return f"<p style='color:#888;padding:1em'>{html.escape(text)}</p>"


def _wrap_html(
    net: Network, title: str, legend: str = "", focus: list[str] | None = None,
    urls: dict[str, str] | None = None,
) -> str:
    """A title bar above the drawing, which is put in an iframe for gr.HTML()."""
    header = (
        '<div style="background:#0d0d1a;color:#ccc;font-size:11px;'
        'padding:4px 8px;font-family:monospace;white-space:pre-wrap">'
        f"{html.escape(title)}"
        + (f"<br>{html.escape(legend)}" if legend else "")
        + "</div>"
    )
    frame_height = int(re.sub(r"\D", "", str(net.height)) or 420) + 40
    page = _finish_page(net)
    if focus:
        ids = _script_json(focus)
        page = page.replace(
            "</body>", f"<script>window.lxFocus = {ids};</script></body>")
    if urls:
        page = page.replace(
            "</body>",
            f"<script>window.lxUrls = {_script_json(urls)};</script>"
            f"{_OPEN_SCRIPT}</body>")
    return header + _iframe(page, frame_height, title, links=bool(urls))


def render_kb_citation_map(
    provision_ids: list[str], kb_names: list[str], height: str = "420px",
) -> str:
    """
    Every provision cited in the selected knowledge bases, coloured by kind.
    Needs no legal graph, so it draws no links.  A double-click on a case opens
    it on CourtListener.  *provision_ids* should be in
    order of importance: the first 200 are drawn.
    """
    if not provision_ids:
        return _message(
            "No citations found in the selected knowledge base(s). Try "
            "Re-index Citations."
        )
    shown = list(dict.fromkeys(provision_ids))
    total, shown = len(shown), shown[:MAX_VIEW_NODES]
    # Group by kind so that the drawing reads as three blocks
    order = {kind: i for i, kind in enumerate(KIND_COLORS)}
    shown.sort(key=lambda pid: order.get(_kind(pid), len(order)))

    net = _dark_network(height, {"enabled": False})
    urls: dict[str, str] = {}
    for position, pid in enumerate(shown):
        kind = _kind(pid)
        link = case_link(pid) if kind == "CASE" else ""
        if link:
            urls[pid] = link
        net.add_node(
            pid, label=pid, color=KIND_COLORS.get(kind, "#888888"),
            shape=SOURCE_SHAPE.get(kind, "dot"), size=16, font=_GRID_FONT,
            title=_plain(
                f"{pid}\nSource: {kind}"
                + ("\nDouble-click to open on CourtListener" if link else "")),
            **_grid(position, len(shown)),
        )

    title = f"KB Citation Map — {', '.join(kb_names)}"
    if total > len(shown):
        title += f" (showing the {len(shown)} most cited of {total:,})"
    return _wrap_html(
        net, title,
        "Blue ◆ U.S.C.   Orange ■ C.F.R.   Purple ▲ Texas   Green ● case   (scroll to zoom"
        + ("; double-click a case to open it on CourtListener)" if urls else ")"),
        urls=urls,
    )


def render_superposition(
    seed_nodes: list[dict],
    neighbor_nodes: list[dict],
    edges: list[dict],
    kb_names: list[str],
    hops: int,
    truncated: bool,
    height: str = "520px",
) -> str:
    """
    The knowledge base laid over the legal graph.  Blue provisions are in the
    knowledge base; orange ones are linked to them but are not (possible gaps).
    """
    if not seed_nodes and not neighbor_nodes:
        return _message(
            "No matching provisions found in LexGraph for the selected knowledge "
            "base citations."
        )
    net = _dark_network(height, {
        "barnesHut": {"gravitationalConstant": -3000},
        "stabilization": {"iterations": 150},
    })
    drawn: set[str] = set()
    for nodes, colour, size, note in (
        (seed_nodes, COLORS["kb_found"], 16, "✓ In your KB"),
        (neighbor_nodes, COLORS["neighbor_in"], 12, "⚠ Not in your KB"),
    ):
        for n in nodes:
            if n["id"] in drawn or len(drawn) >= MAX_VIEW_NODES:
                continue
            label = n.get("cite") or n["id"]
            net.add_node(
                n["id"], label=_plain(label), color=colour, size=size,
                shape=SOURCE_SHAPE.get(n.get("source"), "dot"),
                title=_plain(f"{label}\n{n.get('title', '')}\n{note}\nID: {n['id']}"),
            )
            drawn.add(n["id"])
    for e in edges:
        if e["src"] in drawn and e["dst"] in drawn:
            net.add_edge(e["src"], e["dst"], **_edge_style(e.get("rel", "")))

    title = f"KB ↔ LexGraph ({hops}-hop) — {', '.join(kb_names)}"
    if truncated:
        title += " — node cap reached: reduce hops or narrow the KB selection"
    return _wrap_html(
        net, title,
        "Blue = in your KB and in LexGraph   Orange = in LexGraph, not in your KB   "
        + _SHAPE_NAMES,
    )


def render_provenance_map(
    traversed_ids: list[str],
    all_seed_ids: list[str],
    neighbor_nodes: list[dict],
    edges: list[dict],
    height: str = "420px",
) -> str:
    """
    The provisions consulted for a response (red), against the rest of the
    knowledge base (blue) and nearby graph provisions (grey).
    """
    if not traversed_ids:
        return _message("No provenance data — run a prompt first.")

    traversed = list(dict.fromkeys(traversed_ids))
    used = set(traversed)
    # (id, label, colour, size, note), most important first
    wanted = [
        (pid, pid, COLORS["traversed"], 18, "Consulted for this response")
        for pid in traversed
    ]
    wanted += [
        (pid, pid, COLORS["kb_found"], 10, "In KB, not used")
        for pid in all_seed_ids if pid not in used
    ]
    in_kb = set(all_seed_ids)
    wanted += [
        (n["id"], n.get("cite") or n["id"], COLORS["context"], 8, "LexGraph context")
        for n in neighbor_nodes if n["id"] not in used and n["id"] not in in_kb
    ]
    shown = wanted[:MAX_VIEW_NODES]

    # The consulted provisions form a block of their own above the rest, so
    # that the first view can be close enough to read them
    consulted = min(len(traversed), len(shown))
    places = [_grid(i, consulted) for i in range(consulted)]
    below = max(p["y"] for p in places) + 3 * _GRID_STEP[1]
    for i in range(len(shown) - consulted):
        place = _grid(i, len(shown) - consulted)
        places.append({"x": place["x"], "y": place["y"] + below})

    net = _dark_network(height, {"enabled": False})
    drawn: set[str] = set()
    for (pid, label, colour, size, note), place in zip(shown, places):
        net.add_node(
            pid, label=_plain(label), color=colour, size=size, font=_GRID_FONT,
            shape=SOURCE_SHAPE.get(_kind(pid), "dot"),
            title=_plain(f"{pid}\n{note}"), **place,
        )
        drawn.add(pid)
    seen: set[tuple[str, str]] = set()
    for e in edges:
        src, dst = e["src"], e["dst"]
        if src in drawn and dst in drawn and (src, dst) not in seen:
            seen.add((src, dst))
            style = _edge_style(e.get("rel", ""))
            style["color"] = "#E74C3C" if src in used and dst in used else "#444444"
            net.add_edge(src, dst, **style)

    title = "Response Provenance — provisions consulted for this answer"
    if len(traversed) > MAX_VIEW_NODES:
        title += f" (showing {MAX_VIEW_NODES} of {len(traversed):,})"
    return _wrap_html(
        net, title,
        "Red = consulted   Blue = in KB, not used   Grey = LexGraph context   "
        + _SHAPE_NAMES + "   (scroll to zoom out)",
        focus=traversed[:consulted],
    )
