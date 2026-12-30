"""The checkable half of the design system, as counts per file that may only go down.

A new violation fails. So does a count that is now too high, so that the list shrinks with the code.
"""

import re
import unittest
from pathlib import Path
from typing import Dict

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
MIN_FONT_PX = 12
ALLOWED_RADII_PX = {0, 4, 8, 10}

FORBIDDEN = {
    # The oldest supported e-reader has a WebView from before Chrome 84 and cannot be upgraded
    "inset shorthand; write top/right/bottom/left": r"\binset\s*:",
    "logical assignment; old WebViews drop the whole module": r"\?\?=|\|\|=|&&=",
    "transition: all; name the properties": r"transition:\s*all\b",
    "ease-in; use ease-out or a curve": r"\bease-in\b(?!-out)",
    "scale(0); start from a visible size": r"\bscale\(0\)",
    "glow, a box-shadow without offset": r"box-shadow:\s*0 0 [1-9]",
    "old indigo accent": r"(?i)#818cf8|#4f46e5",
    "Newsreader font": r"(?i)newsreader",
    "non-unit step on number input blocks valid integers": r'<input[^>]*type=["\']number["\'][^>]*step=["\'](?!1["\']|any["\'])',
}
SMALL_FONT = f"font below {MIN_FONT_PX}px"
OFF_SCALE_RADIUS = "border-radius other than 4, 8 or 10px"
UNGATED_HOVER = ":hover outside @media (hover: hover)"
MOBILE_BACKDROP_BLUR = "backdrop-filter: blur(...) in mobile stylesheet"
WIDE_BOX_SHADOW = "diffuse box-shadow with blur >= 28px"
MISSING_FOCUS_VISIBLE = "CSS module missing :focus-visible rule"
MOBILE_CSS_FILES = {"main.css", "main_refinements.css", "tonight.css", "reader_mobile.css"}

KNOWN_VIOLATIONS: Dict[str, Dict[str, int]] = {
    "transition: all; name the properties": {"main.css": 2, "main_grid.css": 3},
    "ease-in; use ease-out or a curve": {"reader.css": 1},
    "scale(0); start from a visible size": {"reader_mobile.css": 1},
    "glow, a box-shadow without offset": {"home.css": 1},
    "old indigo accent": {"reader.css": 2},
    MOBILE_BACKDROP_BLUR: {"main.css": 1, "main_refinements.css": 2},
    MISSING_FOCUS_VISIBLE: {
        "main_grid.css": 1, "reader.css": 1, "reader_bilingual.css": 1, "reader_mobile.css": 1, "tonight.css": 1,
    },
    SMALL_FONT: {
        "briefing.css": 9, "briefing_panel.js": 5, "home.css": 16, "index.html": 6, "reader.css": 1, "reader.js": 1,
        "reader_bilingual.js": 1, "reader_mobile.css": 2, "reader_pdf.js": 1, "reader_toc.js": 1,
        "reader_translate.js": 1, "tonight.css": 1,
    },
    OFF_SCALE_RADIUS: {
        "briefing.css": 1, "briefing_panel.js": 7, "home.css": 5, "index.html": 2, "main.css": 6, "main_grid.css": 8,
        "main_refinements.css": 5, "organize.js": 1, "reader.css": 4, "reader.js": 1, "reader_bilingual.css": 3,
        "reader_mobile.css": 8, "reader_translate.js": 1, "shelf_render.js": 1, "tonight.css": 6,
    },
    UNGATED_HOVER: {
        "home.css": 9, "main.css": 2, "main_grid.css": 5, "main_refinements.css": 8, "reader.css": 4,
        "reader_bilingual.css": 3, "reader_mobile.css": 1,
    },
}

FONT_SIZE = re.compile(r"font-size:\s*([\d.]+)px")
RADIUS = re.compile(r"border-radius:\s*([^;\"}]+)")
HOVER_MEDIA = re.compile(r"@media[^{]*\(hover:\s*hover\)[^{]*\{")
COLOUR = re.compile(r"#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)")
BACKDROP_BLUR = re.compile(r"backdrop-filter\s*:\s*blur\(", re.IGNORECASE)
BOX_SHADOW = re.compile(r"box-shadow\s*:([^;]+);", re.IGNORECASE)


def count_wide_shadows(css: str) -> int:
    total = 0
    for match in BOX_SHADOW.finditer(css):
        for part in match.group(1).split(","):
            nums = [float(x) for x in re.findall(r"(-?\d+(?:\.\d+)?)px", part)]
            if len(nums) >= 3 and nums[2] >= 28:
                total += 1
    return total


def without_hover_media(css: str) -> str:
    """The stylesheet minus its @media (hover: hover) blocks."""
    match = HOVER_MEDIA.search(css)
    while match:
        depth, end = 1, match.end()
        while depth and end < len(css):
            depth += {"{": 1, "}": -1}.get(css[end], 0)
            end += 1
        css = css[:match.start()] + css[end:]
        match = HOVER_MEDIA.search(css)
    return css


def is_off_scale(radius: str) -> bool:
    return any(float(px) not in ALLOWED_RADII_PX for px in re.findall(r"([\d.]+)px", radius))


def violations_in(path: Path) -> Dict[str, int]:
    source = path.read_text(encoding="utf-8")
    counts = {rule: len(re.findall(pattern, source)) for rule, pattern in FORBIDDEN.items()}
    counts[SMALL_FONT] = sum(float(size) < MIN_FONT_PX for size in FONT_SIZE.findall(source))
    counts[OFF_SCALE_RADIUS] = sum(is_off_scale(radius) for radius in RADIUS.findall(source))
    counts[UNGATED_HOVER] = without_hover_media(source).count(":hover") if path.suffix == ".css" else 0
    counts[MOBILE_BACKDROP_BLUR] = len(BACKDROP_BLUR.findall(source)) if path.name in MOBILE_CSS_FILES else 0
    counts[WIDE_BOX_SHADOW] = count_wide_shadows(source) if path.suffix == ".css" else 0
    counts[MISSING_FOCUS_VISIBLE] = 1 if (path.suffix == ".css" and ":focus-visible" not in source) else 0
    return counts


def frontend_violations() -> Dict[str, Dict[str, int]]:
    """Rule -> file name -> how often the file breaks it, without the zeros."""
    assets = FRONTEND / "assets"
    found: Dict[str, Dict[str, int]] = {}
    for path in [FRONTEND / "index.html", *assets.glob("css/*.css"), *assets.glob("js/*.js")]:
        for rule, count in violations_in(path).items():
            if count:
                found.setdefault(rule, {})[path.name] = count
    return found


class DesignRulesGateTest(unittest.TestCase):
    maxDiff = None

    def test_violations_only_go_down(self):
        self.assertEqual(frontend_violations(), KNOWN_VIOLATIONS,
                         "A higher count: follow the rule. A lower one: lower the number in KNOWN_VIOLATIONS")

    def test_eink_styles_are_pure_black_and_white(self):
        css = (FRONTEND / "assets" / "css" / "eink.css").read_text(encoding="utf-8")
        self.assertLessEqual({colour.lower() for colour in COLOUR.findall(css)}, {"#fff", "#000"})


if __name__ == "__main__":
    unittest.main()
