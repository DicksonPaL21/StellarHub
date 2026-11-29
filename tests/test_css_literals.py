"""Light mode (3.0.0): no dark-only color is written by hand in the CSS. Shadows use var(--shade), dims var(--scrim), dark
surfaces the tokens (all through color-mix), so light mode can soften or swap them. The token blocks themselves, masks
(#000 there is a mask, not a color) and a short list of things that are the same in both modes are allowed."""
import glob
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSS = os.path.join(ROOT, "stellarhub", "ui", "css")
HTML = os.path.join(ROOT, "stellarhub", "ui")

# (file, a piece of the line): allowed, with the reason
ALLOW = [
    ("tester.css", ".sc-ov"),             # Device Tester's full-screen test overlays stay pure (black, white, colors)
    ("tester.css", ".cm-flash"),
    ("base.css", ".swatch.custom span"),  # a badge on the colored swatch, the same in both modes
    ("base.css", ".thsw[data-th="),       # Settings > Theme: a sample of each theme's own ground, a picture of it
    ("sheet.css", ".cs-scr .frame"),      # the monitors drawn in the component sheet are physical: a dark bezel and stand
    ("sheet.css", "inset 0 0 0 1px"),
    ("sheet.css", ".cs-scr .stand"),
    ("sheet.css", ".cs-scr .base"),
    ("autopilot.css", ".nt-toast"),       # the copy of Windows' dark notification and taskbar; light mode has its own rules
    ("autopilot.css", ".nt-tray"),
    ("benchmark.css", "80%,#000"),        # a deeper shade of the accent for a bar's foot, the same in both modes
]
COLOR = re.compile(r"#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)")


def lum(rgb):
    c = [x / 255 for x in rgb]
    c = [x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4 for x in c]
    return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]


def parse(lit):
    if lit.startswith("#"):
        h = lit[1:]
        if len(h) in (3, 4):
            h = "".join(c * 2 for c in h[:3])
        return [int(h[i:i + 2], 16) for i in (0, 2, 4)]
    p = [x.strip() for x in lit[lit.index("(") + 1:-1].split(",")]
    return [float(x) for x in p[:3]]


def _rel(path):
    # relpath raises across drives (CI checks out on D:, its temp folder is on C:): fall back to the full path
    try:
        return os.path.relpath(path, CSS)
    except ValueError:
        return path

def dark_literals(path):
    with open(path, encoding="utf-8") as fh:
        src = fh.read()
    src = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group(0)), src, flags=re.S)
    name = os.path.basename(path)
    out = []
    # rules, with the selector, so token blocks and light-mode-only rules are recognised
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", src):
        sel, body = m.group(1).strip(), m.group(2)
        if re.fullmatch(r"(:root|html\[data-(theme|mode)[^\]]*\](\[data-theme=\w+\])?)", sel):
            continue                                            # the token definitions
        if "data-mode=light" in sel:
            continue                                            # light-mode-only rules (they are light by design)
        for decl in body.split(";"):
            if "mask" in decl:
                continue
            for lit in COLOR.findall(decl):
                try:
                    rgb = parse(lit)
                except ValueError:
                    continue
                if lum(rgb) < .06:
                    line = src.count("\n", 0, m.start(2) + body.find(decl)) + 1
                    if any(f == name and k in (sel + decl) for f, k in ALLOW):
                        continue
                    out.append(f"{_rel(path)}:{line} {sel[:50]} {{ {decl.strip()[:90]} }}")
    return out


class Literals(unittest.TestCase):
    def test_no_dark_literals_in_the_css(self):
        bad = []
        for f in sorted(glob.glob(os.path.join(CSS, "**", "*.css"), recursive=True)):
            bad += dark_literals(f)
        self.assertEqual(bad, [], "use var(--shade) / var(--scrim) / the surface tokens through color-mix:\n" + "\n".join(bad))

    def test_the_inline_styles_of_the_windows(self):
        for name in ("tray.html", "widget.html"):
            with open(os.path.join(HTML, name), encoding="utf-8") as fh:
                css = "".join(re.findall(r"<style>(.*?)</style>", fh.read(), re.S))
            path = os.path.join(CSS, "_" + name + ".css")
            bad = []
            for lit in COLOR.findall(re.sub(r"[^\n]*mask[^\n]*", "", css)):
                if lum(parse(lit)) < .06:
                    bad.append(lit)
            self.assertEqual(bad, [], f"{name}: {bad} {path}")
        # the loading screen has its light variant
        with open(os.path.join(HTML, "index.html"), encoding="utf-8") as fh:
            self.assertIn("html[data-mode=light] #boot{", fh.read())

    def test_the_sweep_catches_a_new_black_shadow(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.css")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(".a{box-shadow:0 2px 4px rgba(0,0,0,.5)}\n.b{-webkit-mask:linear-gradient(#000,transparent)}\n"
                         ".c{background:rgba(3,5,11,.55)}\n.d{background:color-mix(in srgb,var(--shade) 50%,transparent)}\n"
                         "html[data-mode=light] .e{background:#F9FAFC}\n")
            found = dark_literals(p)
        self.assertEqual(len(found), 2, found)


if __name__ == "__main__":
    unittest.main()
