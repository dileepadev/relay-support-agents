"""The web app's text colors meet WCAG 2.1 AA contrast (4.5:1) on their backgrounds (#30).

Reads the light theme's tokens from `web/src/app/globals.css` (the app never turns on the
`.dark` class) and checks each text/background pair the chat and console use. Translucent
backgrounds are blended over the page in sRGB, as browsers do.
"""

import math
import re
from pathlib import Path

import pytest

CSS = Path(__file__).parents[3] / "web" / "src" / "app" / "globals.css"
AA_NORMAL_TEXT = 4.5
EMERALD_900 = "oklch(37.8% 0.077 168.94)"  # Tailwind's, for the receipt line

RGB = tuple[float, float, float]

# (where it is used, text token, backgrounds from the bottom up as (token, opacity))
PAIRS: list[tuple[str, str, list[tuple[str, float]]]] = [
    ("body text", "foreground", [("background", 1)]),
    ("chat transcript text", "foreground", [("card", 1)]),
    ("assistant line", "foreground", [("card", 1), ("muted", 1)]),
    ("hints and notices", "muted-foreground", [("background", 1)]),
    ("notices in the transcript", "muted-foreground", [("card", 1)]),
    ("console table rows", "muted-foreground", [("background", 1), ("muted", 0.5)]),
    ("customer line, default button and badge", "primary-foreground", [("primary", 1)]),
    ("secondary button and badge", "secondary-foreground", [("secondary", 1)]),
    ("link text", "primary", [("background", 1)]),
    ("console error text", "destructive", [("background", 1)]),
    ("destructive alert", "destructive", [("card", 1)]),
    ("destructive badge and button", "destructive", [("background", 1), ("destructive", 0.1)]),
    ("destructive button, hover", "destructive", [("background", 1), ("destructive", 0.2)]),
    ("receipt line", "emerald-900", [("card", 1)]),
]


def light_tokens() -> dict[str, str]:
    css = CSS.read_text()
    body = css[css.index(":root {") :]
    tokens = dict(re.findall(r"--([a-z0-9-]+):\s*([^;]+);", body[: body.index("}")]))
    return tokens | {"emerald-900": EMERALD_900}


def srgb(value: str) -> tuple[RGB, float]:
    """An `oklch(L C H [/ A%])` color as gamma-encoded sRGB, and its opacity."""
    match = re.fullmatch(r"oklch\(([\d.]+)(%?) ([\d.]+) ([\d.]+)(?: / ([\d.]+)%)?\)", value.strip())
    assert match, value
    lightness = float(match[1]) / (100 if match[2] else 1)
    chroma, hue = float(match[3]), math.radians(float(match[4]))
    a, b = chroma * math.cos(hue), chroma * math.sin(hue)
    l_ = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m_ = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s_ = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3
    linear = (
        4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_,
        -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_,
        -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076147010 * s_,
    )
    r, g, b_ = (min(1.0, max(0.0, encode(x))) for x in linear)
    return (r, g, b_), float(match[5]) / 100 if match[5] else 1.0


def encode(x: float) -> float:
    return 12.92 * x if x <= 0.0031308 else 1.055 * x ** (1 / 2.4) - 0.055


def over(top: RGB, opacity: float, bottom: RGB) -> RGB:
    r, g, b = (opacity * t + (1 - opacity) * u for t, u in zip(top, bottom, strict=True))
    return r, g, b


def luminance(rgb: RGB) -> float:
    r, g, b = (x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(text: RGB, background: RGB) -> float:
    high, low = sorted((luminance(text), luminance(background)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize(("where", "text", "layers"), PAIRS, ids=[p[0] for p in PAIRS])
def test_text_meets_aa_contrast(where: str, text: str, layers: list[tuple[str, float]]) -> None:
    tokens = light_tokens()
    background, _ = srgb(tokens[layers[0][0]])
    for token, opacity in layers[1:]:
        color, own = srgb(tokens[token])
        background = over(color, opacity * own, background)
    color, own = srgb(tokens[text])
    ratio = contrast(over(color, own, background), background)
    assert ratio >= AA_NORMAL_TEXT, f"{where}: {ratio:.2f}:1"


def test_the_checker_matches_known_ratios() -> None:
    white, black = srgb("oklch(1 0 0)")[0], srgb("oklch(0 0 0)")[0]
    assert contrast(black, white) == pytest.approx(21, rel=1e-3)
    assert contrast(white, white) == pytest.approx(1)
