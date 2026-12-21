"""requirements.in (the direct dependencies) and requirements.txt (the full pinned set) say the same about the pins."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
THIRD_PARTY_IMPORTED_BY_BACKEND = {"anthropic", "httpx", "numpy", "onnxruntime", "tokenizers"}


def pins(path: Path) -> dict:
    found = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^([A-Za-z0-9_.\-]+)==(\S+)", line.strip())
        if match:
            found[match.group(1).lower().replace("_", "-")] = match.group(2)
    return found


class RequirementsTest(unittest.TestCase):
    def test_every_direct_pin_is_in_the_full_set_unchanged(self):
        direct, full = pins(ROOT / "requirements.in"), pins(ROOT / "requirements.txt")
        self.assertEqual({name: full.get(name) for name in direct}, direct)

    def test_the_packages_the_backend_imports_are_direct_dependencies(self):
        direct = set(pins(ROOT / "requirements.in"))
        sources = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "backend").rglob("*.py"))
        for name in sorted(THIRD_PARTY_IMPORTED_BY_BACKEND):
            self.assertRegex(sources, rf"(?m)^\s*(?:import|from)\s+{name}\b", f"{name} is no longer imported: drop it here")
            self.assertIn(name, direct)


if __name__ == "__main__":
    unittest.main()
