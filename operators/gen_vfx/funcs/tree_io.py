"""Load an effect tree from a task and check it before it reaches an engine."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

SCHEMA_PATH = (
    Path(__file__).resolve().parents[3]
    / "agent_skills" / "asset_qa" / "vfx" / "schemas" / "effect_tree_schema_4_3.json"
)

#: The executors use the id as a file and asset name.
_EFFECT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


def load_tree(tree: Any = None, tree_path: Any = None, resolve=None) -> dict:
    """Return the tree given inline (``tree``) or as a JSON file (``tree_path``)."""
    if tree is not None and tree_path is not None:
        raise ValueError("provide only one of 'tree' and 'tree_path'")
    if tree is not None:
        if isinstance(tree, str):
            tree = json.loads(tree)
        if not isinstance(tree, dict):
            raise TypeError(f"tree must be a dict or a JSON string, not {type(tree).__name__}")
        return json.loads(json.dumps(tree))          # detached copy, and proof that it is plain JSON
    if tree_path is None:
        raise ValueError("a VFX task needs 'tree' (the effect tree) or 'tree_path' (a .json file)")
    path = resolve(tree_path) if resolve else Path(tree_path)
    if not Path(path).is_file():
        raise FileNotFoundError(f"tree_path does not exist: {path}")
    with open(path, encoding="utf-8") as fh:
        loaded = json.load(fh)
    if not isinstance(loaded, dict):
        raise TypeError(f"{path}: the tree must be a JSON object")
    return loaded


def check_structure(tree: dict) -> None:
    """Raise on a tree that no executor can take. Field-level problems are left to the report."""
    version = str(tree.get("schema_version", ""))
    if not version.startswith("4.3"):
        raise ValueError(f"schema_version must be 4.3.x, got {version!r}")
    effect_id = tree.get("effect_id")
    if not isinstance(effect_id, str) or not _EFFECT_ID.fullmatch(effect_id):
        raise ValueError(
            f"effect_id must be letters, digits, '_', '.' or '-' (it names files), got {effect_id!r}"
        )
    elements = tree.get("elements")
    if not isinstance(elements, list) or not elements:
        raise ValueError("the tree has no elements")
    seen = set()
    for index, element in enumerate(elements):
        if not isinstance(element, dict):
            raise TypeError(f"elements[{index}] must be an object")
        for key in ("id", "kind"):
            if not isinstance(element.get(key), str) or not element[key]:
                raise ValueError(f"elements[{index}] needs a string {key!r}")
        if element["id"] in seen:
            raise ValueError(f"duplicate element id {element['id']!r}")
        seen.add(element["id"])


def schema_errors(tree: dict, limit: int = 20) -> list[str] | None:
    """Validate against schema 4.3 and return readable errors, or None without ``jsonschema``.

    Trees written for the extended UE executor use fields outside the schema, so these
    errors are information for the author, not a reason to stop.
    """
    try:
        import jsonschema
    except ImportError:
        return None
    with open(SCHEMA_PATH, encoding="utf-8") as fh:
        schema = json.load(fh)
    validator = jsonschema.Draft7Validator(schema)
    errors = sorted(validator.iter_errors(tree), key=lambda e: list(e.absolute_path))
    out = []
    for error in errors[:limit]:
        where = "/".join(str(p) for p in error.absolute_path) or "(root)"
        out.append(f"{where}: {error.message[:200]}")
    if len(errors) > limit:
        out.append(f"... and {len(errors) - limit} more")
    return out
