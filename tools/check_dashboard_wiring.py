"""Static checks for the two Dash applications.

The dashboards cannot be rendered on a machine without Dash, but most of the ways a
panel breaks are visible in the source: a callback that writes to an id the layout
does not define, a `dcc.Graph` nobody fills, or an import from `dashboard.utils` that
does not exist. This tool parses both apps with `ast` and checks exactly those, so a
panel edit can be verified without launching a browser.

It intentionally does not try to execute the apps, so it runs anywhere.

Usage:
    python tools/check_dashboard_wiring.py
    python tools/check_dashboard_wiring.py --verbose
"""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD = ROOT / "dashboard"
APPS = ("governance_app.py", "storytelling_app.py")
UTILS = "utils.py"

#: Component constructors that carry a control id in the layout.
ID_OWNERS = {
    "Graph", "DataTable", "Row", "Col", "Container", "Interval", "Div",
    "Dropdown", "Checklist", "RadioItems", "Input", "Button", "Card", "CardBody",
}


def _literal(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def module_tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def layout_ids(tree: ast.Module) -> set[str]:
    """Every string passed as the `id` keyword anywhere in the module."""
    ids: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for keyword in node.keywords:
                if keyword.arg == "id":
                    value = _literal(keyword.value)
                    if value:
                        ids.add(value)
    return ids


def graph_component_ids(tree: ast.Module) -> set[str]:
    """Ids of `dcc.Graph(...)`, i.e. the panels that must be filled by a callback."""
    ids: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = getattr(func, "attr", None) or getattr(func, "id", None)
            if name != "Graph":
                continue
            for keyword in node.keywords:
                if keyword.arg == "id":
                    value = _literal(keyword.value)
                    if value:
                        ids.add(value)
    return ids


def callback_bindings(tree: ast.Module) -> tuple[set[str], set[str], list[str]]:
    """Ids referenced by Output/Input/State, and every Output property pair."""
    outputs: set[str] = set()
    inputs: set[str] = set()
    pairs: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
        if name not in {"Output", "Input", "State"}:
            continue
        args = node.args
        if len(args) < 2:
            continue
        component = _literal(args[0])
        prop = _literal(args[1])
        if not component:
            continue
        pairs.append(f"{name}({component}.{prop})")
        if name == "Output":
            outputs.add(component)
        else:
            inputs.add(component)
    return outputs, inputs, pairs


def utils_exports() -> set[str]:
    """Names `dashboard.utils` defines at module level, plus imported ones it re-exports."""
    tree = module_tree(DASHBOARD / UTILS)
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                names.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
    return names


def generated_header_ids(tree: ast.Module) -> set[str]:
    """Ids that `build_header` creates from the `refresh_btn_id` argument.

    The header lives in `dashboard.utils`, so its button and its two labels never
    appear as `id=` literals in the app module. Without this the checker reports the
    refresh button as undefined.
    """
    ids: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for keyword in node.keywords:
            if keyword.arg == "refresh_btn_id":
                value = _literal(keyword.value)
                if value:
                    ids.update({value, f"{value}-timestamp", f"{value}-filename",
                                f"{value}-container"})
    return ids


def check_app(app_name: str, exported: set[str], verbose: bool) -> list[str]:
    path = DASHBOARD / app_name
    tree = module_tree(path)
    problems: list[str] = []

    # 1. imports from dashboard.utils must exist
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "dashboard.utils":
            for alias in node.names:
                if alias.name not in exported:
                    problems.append(f"{app_name}: imports `{alias.name}` from dashboard.utils, "
                                    f"which does not define it")

    ids = layout_ids(tree) | generated_header_ids(tree)
    graphs = graph_component_ids(tree)
    outputs, inputs, pairs = callback_bindings(tree)

    # 2. every callback target must exist in the layout
    for output_id in sorted(outputs):
        if output_id not in ids:
            problems.append(f"{app_name}: callback writes to id `{output_id}` "
                            f"that the layout never defines")
    for input_id in sorted(inputs):
        if input_id not in ids:
            problems.append(f"{app_name}: callback reads from id `{input_id}` "
                            f"that the layout never defines")

    # 3. every graph must be filled by some callback
    for graph_id in sorted(graphs):
        if graph_id not in outputs:
            problems.append(f"{app_name}: `dcc.Graph(id='{graph_id}')` is never filled by a callback")

    # 4. ids defined in the layout but unused are informational, not errors
    orphans = sorted(ids - outputs - inputs)
    if verbose:
        print(f"\n{app_name}")
        print(f"  layout ids      {len(ids)}")
        print(f"  graphs          {len(graphs)}  {sorted(graphs)}")
        print(f"  callback outs   {len(outputs)}")
        print(f"  callback ins    {len(inputs)}")
        if orphans:
            print(f"  static ids (no callback): {orphans}")
        for pair in pairs:
            print(f"    {pair}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Static wiring checks for the dashboards")
    parser.add_argument("--verbose", action="store_true", help="print the full id map")
    args = parser.parse_args(argv)

    if not DASHBOARD.exists():
        print(f"no dashboard package at {DASHBOARD}", file=sys.stderr)
        return 1

    exported = utils_exports()
    all_problems: list[str] = []
    for app_name in APPS:
        if not (DASHBOARD / app_name).exists():
            all_problems.append(f"{app_name}: missing")
            continue
        all_problems += check_app(app_name, exported, args.verbose)

    if all_problems:
        print(f"\n{len(all_problems)} problem(s):")
        for problem in all_problems:
            print(f"  - {problem}")
        return 1

    print(f"dashboard wiring OK: {len(APPS)} apps, "
          f"{len(exported)} names exported by dashboard.utils")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
