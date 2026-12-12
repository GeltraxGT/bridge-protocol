import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
FILES = [ROOT / "index.html", WEB / "index.html", WEB / "style.css", WEB / "app.js"]


def read(path):
    return path.read_text(encoding="utf-8")


class DemoTest(unittest.TestCase):
    def test_files_exist(self):
        for path in FILES:
            self.assertTrue(path.exists(), f"missing {path}")
            self.assertGreater(path.stat().st_size, 200, f"suspiciously small {path}")

    def test_root_redirects_to_web(self):
        root = read(ROOT / "index.html")
        self.assertIn("web/", root)

    def test_no_external_resources(self):
        for path in FILES:
            text = read(path)
            self.assertNotRegex(text, r"https?://", f"external URL in {path}")
            self.assertNotRegex(text, r"""(?:src|href)\s*=\s*["']//""",
                                f"protocol-relative URL in {path}")
            self.assertNotIn("@import", text, f"CSS import in {path}")
            self.assertNotRegex(text, r"url\(\s*['\"]?https?:",
                                f"external CSS url in {path}")

    def test_local_assets_referenced(self):
        html = read(WEB / "index.html")
        self.assertIn('href="style.css"', html)
        self.assertIn('src="app.js"', html)

    def test_honest_labelling(self):
        html = read(WEB / "index.html").lower()
        self.assertIn("in-browser simulation", html)
        self.assertIn("mirroring", html)
        self.assertIn("not a measurement", html)

    def test_policies_and_scenarios(self):
        html = read(WEB / "index.html")
        for policy in ("unlimited", "fixed", "dynamic", "managed"):
            self.assertIn(f'data-policy="{policy}"', html)
        for scenario in ("steady", "surge", "synchronised",
                         "inspection", "drawbridge"):
            self.assertIn(f'data-scenario="{scenario}"', html)

    def test_counters_and_meters_in_words(self):
        html = read(WEB / "index.html")
        for label in ("Completed crossings", "Mean delay", "Overload ticks",
                      "Resonance danger ticks", "Deck load vs safe limit",
                      "Resonance amplitude", "Current toll price",
                      "never by colour alone"):
            self.assertIn(label, html)

    def test_loading_keyboard_reduced_motion(self):
        html = read(WEB / "index.html")
        js = read(WEB / "app.js")
        css = read(WEB / "style.css")
        self.assertIn("Loading simulation", html)
        self.assertIn('id="loading"', html)
        self.assertIn("prefers-reduced-motion", js)
        self.assertIn("prefers-reduced-motion", css)
        self.assertIn("Reduce motion", html)
        self.assertIn("Step one tick", html)
        # Native buttons are keyboard-operable; focus must be visible.
        self.assertIn(":focus-visible", css)
        self.assertIn('role="status"', html)
        self.assertIn('aria-live="polite"', html)

    def test_sim_rules_present_in_js(self):
        js = read(WEB / "app.js")
        for token in ("LIMIT", "overloadTicks", "dangerTicks", "amplitude",
                      "inspection", "drawbridge", "abandoned",
                      "generateDemand", "closureState"):
            self.assertIn(token, js)
        # Identical seeded demand: fixed seed, regenerated per scenario.
        self.assertRegex(js, r"mulberry32\(42\)")
        # Canvas bridge scene.
        self.assertIn('getContext("2d")', js)
        self.assertIn("<canvas", read(WEB / "index.html"))


if __name__ == "__main__":
    unittest.main()
