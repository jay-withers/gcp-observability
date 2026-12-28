"""Text is readable against what it sits on."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

CSS = (Path(__file__).resolve().parents[1] / "src/observability/static/app.css").read_text()
LIGHT = CSS.split("@media (prefers-color-scheme: dark)")[0]
DARK = CSS.split("@media (prefers-color-scheme: dark)")[1].split("* { box-sizing")[0]


def luminance(colour: str) -> float:
    channels = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


@pytest.mark.parametrize("theme", [LIGHT, DARK], ids=["light", "dark"])
@pytest.mark.parametrize(
    ("text", "ground"),
    # The last two are the sign-in page's buttons.
    [("muted", "page"), ("muted", "surface"), ("page", "ink"), ("ink", "surface")],
)
def test_text_meets_the_contrast_minimum(theme: str, text: str, ground: str) -> None:
    token = dict(re.findall(r"--([\w-]+): (#[0-9a-f]{6});", theme))
    dim, bright = sorted((luminance(token[text]), luminance(token[ground])))
    assert (bright + 0.05) / (dim + 0.05) >= 4.5
