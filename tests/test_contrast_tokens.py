"""WCAG AA over the color tokens (light mode, 3.0.0): base.css is parsed for the 6 sets (3 themes x 2 modes). Text tiers
on the window, the glass and a raised row; the states on the glass; the focus ring (the toned --accent2) on the glass; white
text on the toned accents; the dims and shadows of light mode really are lighter than dark mode's. The three light themes
(Star chart, Dawn, Zenith): text and toned accents also read on Dawn's sky from top to horizon, every light ground stays
lighter than the ground SH.tone() reads on, and the three are clearly different from each other."""
import os
import re
import shutil
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSS = os.path.join(ROOT, "stellarhub", "ui", "css", "base.css")


def blocks():
    with open(CSS, encoding="utf-8") as fh:
        src = re.sub(r"/\*.*?\*/", "", fh.read(), flags=re.S)
    out = {}
    for sel, body in re.findall(r"(:root|html\[data-[^{]+)\{([^}]*)\}", src):
        d = dict((k.strip(), v.strip()) for k, v in re.findall(r"(--[\w-]+)\s*:\s*([^;]+)", body))
        out.setdefault(sel.strip(), {}).update(d)
    return out


def tokens(theme, mode):
    b = blocks()
    t = dict(b[":root"])
    if theme != "deep":
        t.update(b.get(f"html[data-theme={theme}]", {}))
    if mode == "light":
        t.update(b["html[data-mode=light]"])
        if theme != "deep":
            t.update(b.get(f"html[data-mode=light][data-theme={theme}]", {}))
    return t


def rgba(v):
    v = v.strip()
    m = re.fullmatch(r"#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})", v)
    if m:
        h = m.group(1)
        h = "".join(c * 2 for c in h) if len(h) == 3 else h
        return [int(h[i:i + 2], 16) for i in (0, 2, 4)] + [1.0]
    m = re.fullmatch(r"rgba?\(([^)]*)\)", v)
    if m:
        p = [float(x) for x in m.group(1).split(",")]
        return p[:3] + [p[3] if len(p) > 3 else 1.0]
    raise ValueError(v)


def over(top, bottom):
    a = top[3]
    return [top[i] * a + bottom[i] * (1 - a) for i in range(3)] + [1.0]


def lum(c):
    c = [x / 255 for x in c[:3]]
    c = [x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4 for x in c]
    return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]


def ratio(a, b):
    x, y = sorted((lum(a), lum(b)), reverse=True)
    return (x + .05) / (y + .05)


SETS = [(t, m) for m in ("dark", "light") for t in ("deep", "dusk", "eclipse")]
SKY = ("--sky-a", "--sky-b", "--sky-c", "--sky-sun")      # Dawn's sky, top to horizon, and the sun under it


def light_grounds(theme):
    """Every ground text can sit on directly in a light theme: the window and, for Dawn, each stop of its sky."""
    t = tokens(theme, "light")
    return {"void": rgba(t["--void"]), **{k: rgba(t[k]) for k in SKY if k in t}}


def tone_ground():
    """The ground SH.tone() makes every accent read on (core.js LIGHT_GROUND)."""
    with open(os.path.join(ROOT, "stellarhub", "ui", "js", "core.js"), encoding="utf-8") as fh:
        return rgba(re.search(r"const LIGHT_GROUND = lumOf\(hexRgb\('(#[0-9A-Fa-f]{6})'\)\)", fh.read()).group(1))


class Tokens(unittest.TestCase):
    def test_text_tiers(self):
        for theme, mode in SETS:
            t = tokens(theme, mode)
            void, deep = rgba(t["--void"]), rgba(t["--deep"])
            grounds = {"void": void, "deep": deep, "raise on deep": over(rgba(t["--raise"]), deep),
                       "raise on void": over(rgba(t["--raise"]), void)}
            if mode == "light":                 # light mode keeps faint readable on a hovered row too, and on Dawn's sky
                grounds["raise2 on deep"] = over(rgba(t["--raise2"]), deep)
                grounds.update(light_grounds(theme))
            for tier in ("--ink", "--mute", "--faint"):
                for g, c in grounds.items():
                    self.assertGreaterEqual(ratio(rgba(t[tier]), c), 4.5, f"{theme}/{mode}: {tier} on {g}")
            self.assertGreaterEqual(ratio(rgba(t["--mute"]), deep), 6.5, f"{theme}/{mode}: mute ~7:1")

    def test_states_on_the_glass(self):
        for theme, mode in SETS:
            t = tokens(theme, mode)
            for s in ("--ok", "--warn", "--bad"):
                self.assertGreaterEqual(ratio(rgba(t[s]), rgba(t["--deep"])), 4.5, f"{theme}/{mode}: {s}")
                if mode == "light":
                    for g, c in light_grounds(theme).items():
                        self.assertGreaterEqual(ratio(rgba(t[s]), c), 4.5, f"{theme}/{mode}: {s} on {g}")

    @unittest.skipUnless(shutil.which("node"), "needs Node.js")
    def test_focus_ring_and_accents(self):
        from tests.test_color_mode import PRESETS, run
        colors = sorted({c for p in PRESETS for c in p})
        toned = dict(zip(colors, run(f"out({colors!r}.map(c => SH.tone(c, 'light')));".replace("'", "'"))))
        for theme, mode in SETS:
            t = tokens(theme, mode)
            deep, on = rgba(t["--deep"]), rgba(t["--on-accent"])
            for c in colors:
                col = rgba(toned[c] if mode == "light" else c)
                self.assertGreaterEqual(ratio(col, deep), 3, f"{theme}/{mode}: focus ring {c}")
                self.assertGreaterEqual(ratio(col, deep), 4.5, f"{theme}/{mode}: accent text {c}")
                if mode == "light":
                    self.assertGreaterEqual(ratio(on, col), 4.5, f"{theme}/{mode}: --on-accent on {c}")
                    for g, gc in light_grounds(theme).items():
                        self.assertGreaterEqual(ratio(col, gc), 4.5, f"{theme}/{mode}: accent text {c} on {g}")
        self.assertEqual(rgba(tokens("deep", "dark")["--on-accent"])[:3], [0x1C, 0x0A, 0x06])

    def test_light_dims_and_shadows_are_softer(self):
        dark, light = tokens("deep", "dark"), tokens("deep", "light")
        self.assertLess(rgba(light["--shade"])[3], .5)
        self.assertLess(rgba(light["--scrim"])[3], .6)
        self.assertNotIn("0,0,0", light["--lift"].replace(" ", ""))
        self.assertNotIn("0,0,0", light["--lift-hi"].replace(" ", ""))
        self.assertIn("--brand", dark)          # the raw pair has a default before applyMode sets it
        self.assertIn("--brand2", dark)

    def test_every_light_ground_is_lighter_than_the_tone_ground(self):
        floor = lum(tone_ground())
        for theme in ("deep", "dusk", "eclipse"):
            for g, c in light_grounds(theme).items():
                self.assertGreater(lum(c), floor, f"{theme}: {g} is darker than SH.tone()'s ground")

    def test_the_three_light_themes_are_clearly_different(self):
        chart, dawn, zen = (tokens(x, "light") for x in ("deep", "dusk", "eclipse"))
        paper, porcelain = rgba(chart["--void"]), rgba(zen["--void"])
        self.assertGreater(paper[0], paper[2] + 6)                    # Star chart: warm paper
        self.assertGreater(porcelain[2], porcelain[0] + 4)            # Zenith: cool porcelain
        top, horizon = rgba(dawn["--sky-a"]), rgba(dawn["--sky-c"])
        self.assertGreater(top[2], top[0])                            # Dawn: a cool sky overhead...
        self.assertGreater(horizon[0], horizon[2] + 20)               # ...warm at the horizon
        self.assertGreater(ratio(rgba(zen["--ink"]), rgba(zen["--deep"])), 19)   # Zenith: the most contrast
        for a, b in ((chart, dawn), (chart, zen), (dawn, zen)):     # each its own ground, glass, ink and sky drawing
            for k in ("--void", "--ink", "--sky-ink", "--shade"):
                self.assertNotEqual(a[k], b[k], k)
            for k in ("--lift", "--line"):
                self.assertNotEqual(a[k], b[k], k)
        for t in (chart, zen):
            self.assertIn("--sky-grid", t)                           # the chart grid, the dome rings


if __name__ == "__main__":
    unittest.main()
