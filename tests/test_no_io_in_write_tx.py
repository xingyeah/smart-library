"""No network, subprocess, sleep or file move while a write_tx() block holds SQLite's only write lock.

One slow DNS lookup inside the block stalls every other writer until it ends in "database is locked". The check follows
calls between backend modules by name, so a slow call hidden behind a helper counts too. It does not see methods,
callbacks or plain get_conn() connections.
"""

import ast
import unittest
from pathlib import Path
from typing import Dict, Iterator, Set, Tuple

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
BLOCKING_CALLS = ("httpx.", "imaplib.", "shutil.copy", "shutil.move", "socket.create_connection", "socket.getaddrinfo",
                  "subprocess.", "time.sleep", "urllib.request.urlopen")
# Known offender ratchet: this set may only shrink. Adding one feed resolves its host inside the transaction.
KNOWN_BLOCKING_BLOCKS = {"http_api.handlers.briefing_feeds._feed_action_add calls briefing.feeds.add_feed"}

FunctionNode = Tuple[str, ast.AST]


def module_name(path: Path, root: Path) -> str:
    parts = path.relative_to(root).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def imported_names(tree: ast.AST) -> Dict[str, str]:
    """Local name -> dotted name it stands for, for every import in the module."""
    names = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names[alias.asname or alias.name.split(".")[0]] = alias.name if alias.asname else alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                names[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return names


def dotted_callee(func: ast.AST) -> str:
    attributes = []
    while isinstance(func, ast.Attribute):
        attributes.append(func.attr)
        func = func.value
    return ".".join([func.id, *reversed(attributes)]) if isinstance(func, ast.Name) else ""


class CallGraph:
    """Which backend functions reach a blocking call, directly or through other backend functions."""

    def __init__(self, root: Path) -> None:
        self.functions: Dict[str, FunctionNode] = {}
        self.imports: Dict[str, Dict[str, str]] = {}
        for path in sorted(root.rglob("*.py")):
            module, tree = module_name(path, root), ast.parse(path.read_text(encoding="utf-8"))
            self.imports[module] = imported_names(tree)
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self.functions[f"{module}.{node.name}"] = (module, node)
        self.blocking = self._reach_blocking_calls()

    def callees(self, module: str, node: ast.AST) -> Iterator[str]:
        for call in ast.walk(node):
            name = dotted_callee(call.func) if isinstance(call, ast.Call) else ""
            if not name:
                continue
            head, _, rest = name.partition(".")
            target = self.imports[module].get(head, f"{module}.{head}")
            yield f"{target}.{rest}" if rest else target

    def is_blocking(self, callee: str) -> bool:
        return callee in self.blocking or callee.startswith(BLOCKING_CALLS)

    def _reach_blocking_calls(self) -> Set[str]:
        self.blocking = set()
        calls = {name: set(self.callees(module, node)) for name, (module, node) in self.functions.items()}
        while True:
            found = {name for name, called in calls.items() if any(self.is_blocking(callee) for callee in called)}
            if found == self.blocking:
                return found
            self.blocking = found


def blocking_write_blocks(root: Path) -> Set[str]:
    graph = CallGraph(root)
    offenders = set()
    for name, (module, function) in graph.functions.items():
        for block in ast.walk(function):
            if not isinstance(block, ast.With):
                continue
            opened = [dotted_callee(item.context_expr.func) for item in block.items if isinstance(item.context_expr, ast.Call)]
            if not any(callee.split(".")[-1] == "write_tx" for callee in opened):
                continue
            slow = {callee for statement in block.body for callee in graph.callees(module, statement) if graph.is_blocking(callee)}
            offenders |= {f"{name} calls {callee}" for callee in slow}
    return offenders


class NoIoInWriteTxTest(unittest.TestCase):
    def test_write_transactions_do_not_wait_on_io(self) -> None:
        found = blocking_write_blocks(BACKEND_DIR)
        self.assertEqual(sorted(found - KNOWN_BLOCKING_BLOCKS), [], "Do the slow work first, then open write_tx()")
        self.assertEqual(sorted(KNOWN_BLOCKING_BLOCKS - found), [], "Fixed: delete it from KNOWN_BLOCKING_BLOCKS")


if __name__ == "__main__":
    unittest.main()
