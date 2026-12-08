"""Run from the repository root: python3 -m unittest discover -s tests"""

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import build  # noqa: E402
import palette as pal  # noqa: E402


def edited(change) -> pal.Palette:
    """The repository palette with one edit applied to its JSON."""
    raw = json.loads((ROOT / "palette.json").read_text())
    change(raw)
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "palette.json"
        path.write_text(json.dumps(raw))
        return pal.load(path)


class Contrast(unittest.TestCase):
    def test_matches_wcag_reference_values(self):
        # WCAG's own examples: black on white is 21:1, and #777 on white
        # (4.48) misses AA where #767676 (4.54) meets it.
        self.assertAlmostEqual(pal.contrast("#000000", "#ffffff"), 21.0, places=2)
        self.assertAlmostEqual(pal.contrast("#777777", "#ffffff"), 4.48, places=2)
        self.assertAlmostEqual(pal.contrast("#767676", "#ffffff"), 4.54, places=2)
        self.assertEqual(pal.contrast("#2c6e64", "#f3f3ee"), pal.contrast("#f3f3ee", "#2c6e64"))

    def test_repository_palette_passes(self):
        self.assertEqual(pal.contrast_failures(pal.load()), [])

    def test_a_hue_made_too_light_fails(self):
        def lighten(raw):
            raw["flavours"]["limestone"]["colors"]["patina"] = "#4f9a8d"

        failures = pal.contrast_failures(edited(lighten))
        self.assertTrue(any("limestone" in f and "syntax keyword on bg" in f for f in failures), failures)

    def test_a_comment_made_too_faint_fails(self):
        def fade(raw):
            raw["flavours"]["slate"]["colors"]["fg_subtle"] = "#4a5552"

        failures = pal.contrast_failures(edited(fade))
        self.assertTrue(any("slate" in f and "syntax comment" in f for f in failures), failures)


class Palette(unittest.TestCase):
    def test_role_pointing_at_a_missing_colour_is_rejected(self):
        def break_role(raw):
            raw["roles"]["syntax"]["keyword"]["color"] = "teal"

        with self.assertRaisesRegex(pal.PaletteError, r"roles\.syntax\.keyword.*'teal'"):
            edited(break_role)

    def test_colour_that_is_not_hex_is_rejected(self):
        def break_hex(raw):
            raw["flavours"]["slate"]["colors"]["bg"] = "#15A19"

        with self.assertRaisesRegex(pal.PaletteError, r"flavours\.slate\.colors\.bg"):
            edited(break_hex)

    def test_flavours_must_define_the_same_colours(self):
        def drop(raw):
            del raw["flavours"]["slate"]["colors"]["brass"]

        with self.assertRaisesRegex(pal.PaletteError, "brass"):
            edited(drop)


class Ports(unittest.TestCase):
    def test_committed_files_match_the_palette(self):
        result = subprocess.run(
            [sys.executable, "build.py", "--check"], cwd=ROOT, capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_every_port_follows_a_palette_change(self):
        def recolour(raw):
            for flavour in raw["flavours"].values():
                flavour["colors"]["patina"] = "#123456" if flavour["appearance"] == "light" else "#abcdef"

        changed = edited(recolour)
        for name in build.port_names():
            rendered = "".join(build.render_port(name, changed).values())
            with self.subTest(port=name):
                # Some formats, such as fish themes, write hex without the "#".
                self.assertIn("123456", rendered)
                self.assertIn("abcdef", rendered)

    def test_t3_theme_stays_within_t3_limits(self):
        theme = json.loads((ROOT / "ports" / "t3code" / "verdigris.json").read_text())
        self.assertEqual(len(theme["colors"]), 61)
        self.assertEqual(set(theme["colors"]), set(theme["variants"]["dark"]))
        self.assertLessEqual(len(theme["css"]), 20_000)
        self.assertLessEqual((ROOT / "ports" / "t3code" / "verdigris.json").stat().st_size, 32 * 1024)


class T3Code(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.theme = json.loads((ROOT / "ports" / "t3code" / "verdigris.json").read_text())
        cls.modes = {"light": cls.theme["colors"], "dark": cls.theme["variants"]["dark"]}

    def test_semantic_foregrounds_are_readable_where_t3_renders_them(self):
        for mode, colors in self.modes.items():
            for kind in ("error", "warning", "update"):
                foreground = kind + "Foreground"
                for background in ("canvas", "sidebar", "sidebarRowSelected", kind + "Surface"):
                    with self.subTest(mode=mode, foreground=foreground, background=background):
                        self.assertGreaterEqual(pal.contrast(colors[foreground], colors[background]), 4.5)

    def test_primary_action_and_its_label_are_readable(self):
        for mode, colors in self.modes.items():
            for foreground, background in (
                ("messageAction", "canvas"),
                ("messageActionForeground", "messageAction"),
                ("messageActionForeground", "messageActionHover"),
            ):
                with self.subTest(mode=mode, foreground=foreground, background=background):
                    self.assertGreaterEqual(pal.contrast(colors[foreground], colors[background]), 4.5)

    def test_sidebar_text_is_readable_on_open_and_selected_rows(self):
        for mode, colors in self.modes.items():
            for foreground in ("sidebarForeground", "sidebarMutedForeground"):
                for background in ("sidebarRowActive", "sidebarRowSelected"):
                    with self.subTest(mode=mode, foreground=foreground, background=background):
                        self.assertGreaterEqual(pal.contrast(colors[foreground], colors[background]), 4.5)

    def test_sidebar_row_states_are_distinct(self):
        for mode, colors in self.modes.items():
            with self.subTest(mode=mode):
                self.assertGreater(pal.contrast(colors["sidebarRowActive"], colors["sidebar"]), 1.1)
                self.assertNotEqual(colors["sidebarRowActive"], colors["sidebarRowHover"])
                self.assertNotEqual(colors["sidebarRowSelected"], colors["sidebarRowActive"])

    def test_sidebar_status_highlights_preserve_row_fills_and_focus_rings(self):
        rules = re.findall(r"([^{}]+)\{([^{}]+)\}", self.theme["css"])
        status_rules = [
            (selector, body) for selector, body in rules
            if "[data-thread-item] [data-sidebar-row]" in selector
        ]
        self.assertTrue(status_rules)
        for selector, body in status_rules:
            self.assertNotIn("background-color", body, f"status rule overrides T3 fill: {selector}")
            self.assertNotIn("box-shadow", body, f"status rule overrides T3 focus ring: {selector}")
        for statuses, color in (
            (("Input", "Request"), "bornite"),
            (("Approval", "Woke", "Limited"), "copper"),
            (("Working", "Goal", "Setting up"), "azurite"),
            (("Failed",), "cuprite"),
            (("Done",), "malachite"),
        ):
            for status in statuses:
                for attribute in (f'[aria-label*=", {status}, "]', f'[aria-label$=", {status}"]'):
                    with self.subTest(status=status, attribute=attribute):
                        matching = [body for selector, body in status_rules if attribute in selector]
                        self.assertTrue(matching, f"no sidebar status selector for {attribute}")
                        self.assertTrue(
                            any(f"--vg-status: var(--vg-{color})" in body for body in matching),
                            f"missing --vg-status for {status}",
                        )
                        self.assertTrue(
                            any(
                                "background-image:" in body and "var(--vg-status-wash)" in body
                                for body in matching
                            ),
                            f"missing layered background-image wash and rail for {status}",
                        )

    def test_status_washes_meet_contrast_over_sidebar_surfaces(self):
        from ports.t3code import build as t3build

        palette = pal.load()
        self.assertEqual(t3build.contrast_failures(self.modes["light"], self.modes["dark"], palette), [])

    def test_status_colors_follow_both_palette_flavours(self):
        css = self.theme["css"]
        palette = pal.load()
        for selector, flavour in ((":root:not(.dark)", palette.light), (".dark", palette.dark)):
            body = re.search(re.escape(selector) + r"\s*\{([^{}]+)\}", css).group(1)
            self.assertIn("--vg-status-wash:", body)
            for color in ("cuprite", "azurite", "malachite", "bornite"):
                with self.subTest(selector=selector, color=color):
                    self.assertIn(f"--vg-{color}: {flavour[color]}", body)

    def test_css_preserves_button_shapes(self):
        css = self.theme["css"]
        button = re.search(r'\[data-slot="button"\]\s*\{([^{}]+)\}', css).group(1)
        self.assertNotIn("border-radius", button)
        self.assertIn("transition:", button)


if __name__ == "__main__":
    unittest.main()
