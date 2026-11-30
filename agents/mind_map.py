"""
Research planning: turn a question into an editable mind map of sub-tasks.

A mind map is {"root": str, "branches": [{id, label, depth, sub_branches}]}.
Saved plans live in data/plans/ as JSON files named by timestamp.
"""

import json
import re
import sys
from collections import deque
from datetime import datetime
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_ollama import ChatOllama

sys.path.insert(0, str(Path(__file__).parent.parent))
from config import DEFAULT_OLLAMA_BASE, PLANS_DIR

MIN_DEPTH, MAX_DEPTH = 1, 4

_SYSTEM_PROMPT = """\
You are a legal research planner. Break the attorney's request into distinct \
research sub-tasks. Do not answer the question.

Return ONLY a JSON object in exactly this form:
{
  "root": "Research objective (1 sentence)",
  "branches": [
    {"id": "b1", "label": "Branch topic", "depth": 2,
     "sub_branches": [{"id": "b1a", "label": "Sub-topic", "depth": 1}]}
  ]
}

Rules:
- 2 to 6 branches, each with 0 to 3 sub_branches.
- Each label is a specific, self-contained research task.
- "depth" is how widely to follow cross-references: 1 = narrow, 3 = broad. \
Use __DEPTH__ unless a task clearly needs more or less.
"""


class PlanError(RuntimeError):
    """The model could not be reached."""


def clamp_depth(value, default: int = 2) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError, OverflowError):
        number = default
    return min(max(number, MIN_DEPTH), MAX_DEPTH)


def fallback_mind_map(user_prompt: str, depth: int = 2) -> dict:
    return {
        "root": user_prompt.strip() or "Research request",
        "branches": [{
            "id": "b1", "label": "General Research",
            "depth": clamp_depth(depth), "sub_branches": [],
        }],
        "fallback": True,
    }


def _clean_branches(raw, parent_id: str, default_depth: int, seen: set[str]) -> list[dict]:
    """Validate model output: drop empty branches and make every id unique."""
    cleaned: list[dict] = []
    for index, item in enumerate(raw if isinstance(raw, list) else []):
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        if not label:
            continue
        suffix = chr(ord("a") + index % 26) if parent_id else str(index + 1)
        branch_id = str(item.get("id") or "").strip() or f"{parent_id or 'b'}{suffix}"
        base, n = branch_id, 2
        while branch_id in seen:
            branch_id, n = f"{base}-{n}", n + 1
        seen.add(branch_id)
        branch = {
            "id": branch_id, "label": label,
            "depth": clamp_depth(item.get("depth"), default_depth),
        }
        children = _clean_branches(
            item.get("sub_branches"), branch_id, default_depth, seen,
        )
        if children or not parent_id:
            branch["sub_branches"] = children
        cleaned.append(branch)
    return cleaned


def parse_mind_map(text: str, user_prompt: str, default_depth: int = 2) -> dict:
    """Parse model output, returning a one-branch fallback if it is unusable."""
    # Reasoning models may precede the JSON with a <think> block
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL)
    start, end = text.find("{"), text.rfind("}")
    try:
        data = json.loads(text[start:end + 1]) if 0 <= start < end else None
    except json.JSONDecodeError:
        data = None
    if not isinstance(data, dict):
        return fallback_mind_map(user_prompt, default_depth)
    branches = _clean_branches(data.get("branches"), "", default_depth, set())
    if not branches:
        return fallback_mind_map(user_prompt, default_depth)
    return {
        "root": str(data.get("root") or user_prompt).strip(),
        "branches": branches,
    }


def generate_mind_map(
    user_prompt: str,
    model: str,
    ollama_base: str = DEFAULT_OLLAMA_BASE,
    default_depth: int = 2,
) -> dict:
    """
    Ask the local model for a research plan.  Unparseable output yields a
    one-branch "General Research" map; a connection or model failure raises
    PlanError so the attorney sees what went wrong.
    """
    llm = ChatOllama(model=model, base_url=ollama_base, temperature=0, format="json")
    try:
        response = llm.invoke([
            SystemMessage(content=_SYSTEM_PROMPT.replace(
                "__DEPTH__", str(clamp_depth(default_depth)))),
            HumanMessage(content=user_prompt),
        ])
    except Exception as exc:
        raise PlanError(f"Could not run '{model}' at {ollama_base}: {exc}") from exc
    content = response.content if isinstance(response.content, str) else ""
    return parse_mind_map(content, user_prompt, default_depth)


def mind_map_to_task_list(mind_map: dict) -> list[dict]:
    """Flatten the tree breadth-first into {id, label, depth, parent_id} dicts."""
    tasks: list[dict] = []
    queue = deque((b, None) for b in mind_map.get("branches", []))
    while queue:
        branch, parent_id = queue.popleft()
        tasks.append({
            "id": branch["id"], "label": branch["label"],
            "depth": branch.get("depth", 2), "parent_id": parent_id,
        })
        queue.extend((c, branch["id"]) for c in branch.get("sub_branches", []))
    return tasks


# ── Persistence ───────────────────────────────────────────────────────────────

def save_plan(plan: dict, plans_dir: Path = PLANS_DIR) -> str:
    """
    Write a plan {"prompt", "root", "tasks": [... with "include"]} to a new
    timestamped file and return the file name.
    """
    plans_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    path, n = plans_dir / f"{stamp}.json", 2
    while path.exists():
        path, n = plans_dir / f"{stamp}_{n}.json", n + 1
    path.write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding="utf-8")
    return path.name


def load_plan(name: str, plans_dir: Path = PLANS_DIR) -> dict:
    return json.loads((plans_dir / Path(name).name).read_text(encoding="utf-8"))


def list_plans(plans_dir: Path = PLANS_DIR) -> list[tuple[str, str]]:
    """(label, file name) pairs, most recent first."""
    entries = []
    for path in sorted(plans_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            plan = load_plan(path.name, plans_dir)
            if "tasks" not in plan:  # a research-scope file
                continue
            root = str(plan.get("root", ""))
        except (OSError, TypeError, json.JSONDecodeError, AttributeError):
            continue
        entries.append((f"{path.stem} — {root[:60]}", path.name))
    return entries
