"""theme: the files and the script a look turns into, checked without Plymouth: every picture the script names exists, only known script API is used, the
cadence follows PLYMOUTH_MOTION and the screen size, the options decide what is in the theme, the size budget. Needs material-grub and a built package
(see tests/support.py). usage: python3 tests/test_theme.py"""

import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402
from PIL import Image  # noqa: E402
from support import ARCH, FEDORA  # noqa: E402

from material_plymouth import adapter, theme  # noqa: E402

KNOWN_API = {
    "Plymouth": {
        "GetMode",
        "SetRefreshFunction",
        "SetBootProgressFunction",
        "SetDisplayPasswordFunction",
        "SetDisplayQuestionFunction",
        "SetDisplayNormalFunction",
    },
    "Window": {"GetWidth", "GetHeight", "SetBackgroundTopColor", "SetBackgroundBottomColor"},
    "Math": {"Int", "Sin", "Cos", "Max", "Min", "Pi"},
}
BUDGET = (
    1_500_000  # bytes of assets at 1080p, the whole theme (the plan's target is under 2 MB: it sits in every initramfs)
)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = support.core()
        cls.conf = dict(cls.c.mgrub.CONF_DEFAULTS)
        cls.ov = dict(cls.c.mgoverrides.DEFAULTS)
        cls.tmp = tempfile.TemporaryDirectory()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def build(
        self,
        style="rail",
        motion="full",
        bar="indeterminate",
        osrel=FEDORA,
        conf=None,
        ov=None,
        W=1920,
        H=1080,
        indicator="ring",
    ):
        conf = dict(conf or self.conf, STYLE=style)
        look = adapter.look(conf, ov or self.ov, adapter.parse_os_release(osrel), height=H, c=self.c)
        out = Path(self.tmp.name) / f"{style}-{motion}-{bar}-{indicator}-{W}x{H}-{abs(hash(str(ov)))}"
        r = theme.build(look, W, H, out, motion=motion, bar=bar, indicator=indicator)
        r["dir"], r["look"] = out, look
        r["script"] = (out / "material.script").read_text()
        return r


class Files(Base):
    def test_every_picture_the_script_names_exists(self):
        for style in ("rail", "clean", "list", "split"):
            for motion in ("full", "calm", "off"):
                with self.subTest(style=style, motion=motion):
                    r = self.build(style, motion)
                    named = set(re.findall(r'"([^"]+\.png)"', r["script"]))
                    self.assertTrue(named)
                    self.assertEqual(sorted(n for n in named if not (r["dir"] / n).is_file()), [])

    def test_only_known_script_api_is_used(self):
        for style in ("rail", "list", "split"):
            r = self.build(style)
            for obj, meth in re.findall(r"\b(Plymouth|Window|Math)\.(\w+)", r["script"]):
                self.assertIn(meth, KNOWN_API[obj], f"{obj}.{meth} in the {style} script")

    def test_the_plymouth_file(self):
        r = self.build()
        text = (r["dir"] / "material.plymouth").read_text()
        self.assertIn("ModuleName=script", text)
        self.assertIn(f"ImageDir={r['dir']}", text)
        self.assertIn(f"ScriptFile={r['dir']}/material.script", text)
        install = theme.build(
            r["look"], 1920, 1080, Path(self.tmp.name) / "x", install_dir="/usr/share/plymouth/themes/material"
        )
        self.assertIn(
            "ImageDir=/usr/share/plymouth/themes/material\n", (Path(self.tmp.name) / "x/material.plymouth").read_text()
        )
        self.assertTrue(install["files"])

    def test_size_budget(self):
        for style in ("rail", "list", "split"):
            self.assertLess(self.build(style)["size"], BUDGET, style)

    def test_clean_is_the_rail_scene_because_the_peek_panels_are_navigation(self):
        self.assertEqual(self.build("clean")["style"], "rail")


class Cadence(Base):
    def test_values(self):
        self.assertEqual(
            theme.cadence("off", 1080), {"rate": 0, "small": 0, "large": 0, "bar": 0, "pulse": 0, "morph": 0, "per": 0}
        )
        full, calm = theme.cadence("full", 1080), theme.cadence("calm", 1080)
        self.assertGreater(calm["rate"], full["rate"])
        self.assertGreater(calm["bar"], full["bar"])
        self.assertEqual((calm["pulse"], calm["morph"]), (0, 0), "calm: no pulse, no morph")
        self.assertTrue(full["pulse"] and full["morph"])
        self.assertLess(
            full["small"],
            full["large"],
            "the small shapes the eye follows are updated more often than the big faint ones",
        )

    def test_a_bigger_screen_updates_less_often(self):
        a, b = theme.cadence("full", 1080), theme.cadence("full", 2160)
        self.assertEqual((b["rate"], b["bar"]), (a["rate"] * 2, a["bar"] * 2))

    def test_the_script_follows(self):
        full, calm, off = (
            self.build(motion="full")["script"],
            self.build(motion="calm")["script"],
            self.build(motion="off")["script"],
        )
        self.assertIn("Plymouth.SetRefreshFunction", full)
        self.assertIn("Plymouth.SetRefreshFunction", calm)
        # off: nothing moves. The refresh function only repaints the background colour (once a second for twenty seconds: a display attached late would
        # otherwise show the scene on black, seen on Ubuntu under UEFI), it moves and animates nothing
        body = off[off.index("fun refresh() {") : off.index("Plymouth.SetRefreshFunction")]
        for moving in ("place_rot(", "bar(", "SetImage", "SetPosition", "SetOpacity"):
            self.assertNotIn(moving, body, f"off: the per-frame function must not call {moving}")
        self.assertIn("SetBackgroundTopColor", body)
        self.assertIn("PULSE = 8", full)
        self.assertIn("PULSE = 0", calm)

    def test_off_with_a_progress_bar_still_follows_the_boot(self):
        s = self.build(motion="off", bar="progress")["script"]
        self.assertIn("Plymouth.SetRefreshFunction", s)
        self.assertNotIn("place_rot(k", s, "but nothing else moves")

    def test_small_shapes_turn_often_and_big_faint_ones_seldom(self):
        s = self.build(motion="full")["script"]
        names = re.findall(r'rot_img\[\d+\] = load\("(\w+)\.png"\)', s)
        ev = [int(v) for v in re.findall(r"rot_ev\[\d+\] = (\d+)", s)]
        self.assertEqual(len(names), len(ev))
        by = dict(zip(names, ev))
        self.assertLessEqual(
            by["cookie"] if "cookie" in by else min(ev),
            2,
            "the cookie the eye follows is updated every other frame at most",
        )
        self.assertTrue(
            all(by[n] > by.get("cookie", 2) for n in names if n.startswith("bg_")),
            "the big faint shapes behind are updated less often",
        )
        self.assertIn("(frame + ri) % rot_ev[ri] == 0", s, "staggered, so the frames cost about the same")

    def test_a_morph_only_in_the_list_styles_and_only_at_full(self):
        self.assertNotIn("_m0.png", self.build("rail", "full", indicator="bar")["script"])
        self.assertIn("row_cookie_m0.png", self.build("list", "full", indicator="bar")["script"])
        self.assertIn("side_cookie_m0.png", self.build("split", "full", indicator="bar")["script"])
        self.assertNotIn("_m0.png", self.build("list", "calm", indicator="bar")["script"])

    def test_the_cookie_with_the_ring_is_a_still_disc_and_the_others_keep_their_shape(self):
        """The ring is the outline of the cookie it goes round: that one is a plain disc (nothing to turn or morph). A cookie with no ring keeps its shape."""

        def fill(r, name):
            """The share of the square the picture covers: a disc covers pi/4 (0.785), a scalloped cookie less."""
            a = Image.open(r["dir"] / f"{name}.png").convert("RGBA").getchannel("A")
            return sum(1 for v in a.getdata() if v > 128) / (a.width * a.height)

        r = self.build("split", "full", indicator="ring")
        self.assertIn("side_cookie.png", r["script"])
        self.assertGreater(fill(r, "side_cookie"), 0.78)
        self.assertLess(fill(r, "row_cookie"), 0.78)  # not ringed: still a cookie
        self.assertLess(fill(self.build("split", "full", indicator="bar"), "side_cookie"), 0.78)
        self.assertNotIn("side_cookie_m0.png", r["script"], "the disc does not morph")
        self.assertIn("row_cookie_m0.png", r["script"], "the row's cookie has no ring: it still morphs")
        self.assertTrue(r["plan"]["ring"][4] == r["plan"]["ring"][2], "the ring goes round a circle")
        lst = self.build("list", "full", indicator="ring")
        self.assertNotIn("row_cookie_m0.png", lst["script"])
        rail = self.build("rail", "full", indicator="ring")
        self.assertLess(fill(rail, "cookie"), 0.78)  # the corner cookie has no ring: still a cookie


class Options(Base):
    def test_cookie_and_logo(self):
        full = self.build()
        self.assertTrue((full["dir"] / "cookie.png").is_file() and (full["dir"] / "logo.png").is_file())
        nocookie = self.build(conf=dict(self.conf, COOKIE="off"))
        self.assertFalse((nocookie["dir"] / "cookie.png").is_file() or (nocookie["dir"] / "logo.png").is_file())
        self.assertNotIn('"cookie.png"', nocookie["script"])  # the quoted name: bg_cookie.png is a different file
        nologo = self.build(conf=dict(self.conf, LOGO="off"))
        self.assertTrue((nologo["dir"] / "cookie.png").is_file())
        self.assertFalse((nologo["dir"] / "logo.png").is_file())

    def test_colours_and_names_reach_the_files_and_the_script(self):
        a = self.build()
        b = self.build(ov=dict(self.ov, entries=[{"match": {"key": "fedora"}, "color": "#2E7D32", "name": "Work"}]))
        self.assertNotEqual(
            a["script"].split("\n")[1], b["script"].split("\n")[1], "the background colour follows the palette"
        )
        self.assertNotEqual((a["dir"] / "title.png").read_bytes(), (b["dir"] / "title.png").read_bytes())

    def test_the_bar_mode_is_in_the_script(self):
        self.assertIn("PROGRESS = 1", self.build(bar="progress")["script"])
        self.assertIn("PROGRESS = 0", self.build(bar="indeterminate")["script"])

    def test_the_pills_come_from_os_release_and_there_is_no_kernel_pill(self):
        for osrel, pills in ((FEDORA, ["Fedora Linux 44", "Workstation Edition"]), (ARCH, ["Arch Linux"])):
            L = self.build(osrel=osrel)["look"]
            self.assertEqual([p[0] for p in L.R.info_pills(L.entry)], pills)

    def test_the_prompt_and_the_messages_are_always_there(self):
        for style in ("rail", "list", "split"):
            r = self.build(style)
            for n in (
                "pw_field",
                "pw_dot",
                "pw_label",
                "msg_shutdown",
                "msg_reboot",
                "msg_updates",
                "dot",
                "tdot",
                "stop",
            ):
                self.assertTrue((r["dir"] / f"{n}.png").is_file(), f"{style}: {n}")
            for fn in ("SetDisplayPasswordFunction", "SetDisplayNormalFunction", "SetBootProgressFunction", "GetMode"):
                self.assertIn(fn, r["script"])


class Sizes(Base):
    def test_the_layout_scales_and_stays_centred(self):
        a = self.build(W=1920, H=1080)
        b = self.build(W=3840, H=2160)
        self.assertIn("W = 3840; H = 2160;", b["script"])
        self.assertGreater(b["size"], a["size"])
        ba = tuple(int(x) for x in re.search(r"BX = (\d+); BY = (\d+)", a["script"]).groups())
        bb = tuple(int(x) for x in re.search(r"BX = (\d+); BY = (\d+)", b["script"]).groups())
        self.assertEqual(bb, (ba[0] * 2, ba[1] * 2))
        wide = self.build(W=2560, H=1080)
        bx = int(re.search(r"BX = (\d+)", wide["script"]).group(1))
        self.assertEqual(bx, (2560 - 560) // 2, "the bar stays centred on a wide screen")


if __name__ == "__main__":
    unittest.main()


class Preview(unittest.TestCase):
    """The stills the GUI shows: the real layers at the real positions, one per screen."""

    @classmethod
    def setUpClass(cls):
        cls.c = support.core()

    def look(self, **conf):
        from material_plymouth import adapter

        c = dict(self.c.mgrub.CONF_DEFAULTS, **conf)
        return adapter.look(c, dict(self.c.mgoverrides.DEFAULTS), adapter.parse_os_release(support.FEDORA), height=720)

    def test_each_screen_has_the_size_and_is_not_flat(self):
        from PIL import ImageStat

        shots = {s: theme.preview(self.look(), 1280, 720, s) for s in ("boot", "password", "shutdown", "reboot")}
        for s, im in shots.items():
            self.assertEqual(im.size, (1280, 720), s)
            self.assertGreater(max(ImageStat.Stat(im).stddev), 5, f"{s} is drawn")
        a, b, c = shots["boot"], shots["password"], shots["shutdown"]
        self.assertNotEqual(a.tobytes(), b.tobytes())
        self.assertNotEqual(a.tobytes(), c.tobytes())
        self.assertNotEqual(b.tobytes(), c.tobytes())
        self.assertNotEqual(c.tobytes(), shots["reboot"].tobytes(), "a restart says Restarting, not Shutting down")

    def test_the_password_screen_shows_the_field_and_no_bar(self):
        im = theme.preview(self.look(), 1280, 720, "password")
        field = self.c.mgscenes.hexc(self.look().palette["surfaceContainerHigh"])
        self.assertIn(tuple(field), set(im.getdata()), "the field's colour is on screen")

    def test_the_style_and_the_bar_change_the_picture(self):
        a = theme.preview(self.look(STYLE="rail"), 1280, 720, "boot")
        b = theme.preview(self.look(STYLE="list"), 1280, 720, "boot")
        self.assertNotEqual(a.tobytes(), b.tobytes())
        p = theme.preview(self.look(), 1280, 720, "boot", bar="progress")
        i = theme.preview(self.look(), 1280, 720, "boot", bar="indeterminate")
        self.assertNotEqual(p.tobytes(), i.tobytes(), "the progress bar is drawn longer")

    def test_an_unknown_screen_is_an_error(self):
        with self.assertRaises(ValueError):
            theme.preview(self.look(), 1280, 720, "nope")


class Indicator(unittest.TestCase):
    """The wavy indicator's shape (M3 Expressive): the track is only the rest of the line, with a gap either side of the wave, a bar ends with a stop dot, the wave is
    flat at 0 and at 100 %, a ring closes on itself; and the choice between the ring and the bar."""

    @classmethod
    def setUpClass(cls):
        cls.c = support.core()

    def look(self, **conf):
        from material_plymouth import adapter

        c = dict(self.c.mgrub.CONF_DEFAULTS, **conf)
        return adapter.look(c, dict(self.c.mgoverrides.DEFAULTS), adapter.parse_os_release(support.FEDORA), height=1080)

    def geo(self, style="split", indicator="ring", **conf):
        look = self.look(STYLE=style, **conf)
        pl = theme.plan(look, 1920, 1080, "full", "progress", indicator)
        return pl, theme.geometry(look, pl)

    def test_nothing_is_under_the_wave(self):
        for style, ind in (("split", "ring"), ("rail", "ring"), ("split", "bar")):
            _pl, g = self.geo(style, ind)
            for frac in (0.2, 0.5, 0.9):
                wave, track, _stop = theme.indicator_dots(g, 0, frac * g["L"], 1.0, 0.3)
                for t in track:
                    for w in wave:
                        d = ((t[0] - w[0]) ** 2 + (t[1] - w[1]) ** 2) ** 0.5
                        self.assertGreater(d, g["stroke"] * 1.2, f"{style} {ind} {frac}: a track dot touches the wave")

    def test_a_bar_has_a_stop_dot_until_the_wave_reaches_it_and_a_ring_has_none(self):
        _pl, g = self.geo("split", "bar")
        self.assertIsNotNone(theme.indicator_dots(g, 0, 0.3 * g["L"])[2])
        self.assertIsNone(theme.indicator_dots(g, 0, g["L"])[2])
        _pl, r = self.geo("split", "ring")
        self.assertIsNone(theme.indicator_dots(r, 0, 0.3 * r["L"])[2])

    def test_the_wave_is_flat_at_both_ends(self):
        self.assertEqual(theme.ramp(0), 0)
        self.assertEqual(theme.ramp(1), 0)
        self.assertEqual(theme.ramp(0.5), 1)
        self.assertLess(theme.ramp(0.02), 0.5)

    def test_a_full_ring_has_no_track_and_the_wave_closes(self):
        for style in ("split", "rail"):
            _pl, g = self.geo(style, "ring")
            wave, track, _ = theme.indicator_dots(g, 0, g["L"], 0.0, 0.0)  # flat, as at 100 %
            self.assertEqual(track, [])
            flat = theme.indicator_dots(g, 0, g["L"], 1.0, 0.0)[0]
            self.assertAlmostEqual(g["L"] / g["lam"], round(g["L"] / g["lam"]), places=6)  # a whole number of waves
            # the line is closed and continuous: no jump between neighbouring dots, and the last comes back to the first
            pts = wave + wave[:1]
            for a, b in zip(pts, pts[1:]):
                self.assertLess(
                    ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5, g["stroke"], f"{style}: a gap in the line"
                )
            self.assertEqual(len(flat), len(wave))

    def test_the_ring_is_a_rounded_rectangle_round_the_big_logo(self):
        _pl, g = self.geo("split", "ring")  # a cookie: a circle
        self.assertAlmostEqual(g["ra"], g["rc"])
        wave = theme.indicator_dots(g, 0, g["L"], 0.0, 0.0)[0]
        for x, y in wave:
            self.assertAlmostEqual(((x - g["rx"]) ** 2 + (y - g["ry"]) ** 2) ** 0.5, g["rc"], delta=0.01)
        _pl, g = self.geo("rail", "ring")  # the card: wider than tall, the ends round
        self.assertGreater(g["ra"], g["rb"])
        top = theme.point(g, 0.0)
        self.assertAlmostEqual(top[0], g["rx"])
        self.assertAlmostEqual(top[1], g["ry"] - g["rb"])  # it starts at the top centre
        right = theme.point(g, (g["ra"] - g["rc"]) + g["rc"] * 3.14159265 / 2 + (g["rb"] - g["rc"]))
        self.assertAlmostEqual(right[0], g["rx"] + g["ra"], delta=0.01)  # the middle of the right side

    def test_the_wave_follows_the_size_of_the_logo_and_never_touches_it(self):
        _pl, big = self.geo("split", "ring")
        _pl, small = self.geo("list", "ring")
        self.assertGreater(big["amp"], small["amp"])
        self.assertGreater(big["lam"], small["lam"])
        self.assertGreater(big["stroke"], small["stroke"])
        for g, name in ((big, "split"), (small, "list")):
            self.assertGreaterEqual(
                g["pad"], g["amp"] + g["stroke"] / 2 + 4, f"{name}: the lowest point of the wave is clear of the logo"
            )
            dots = theme.indicator_dots(g, 0, g["L"], 1.0, 1.7)[0]
            nearest = min(((x - g["rx"]) ** 2 + (y - g["ry"]) ** 2) ** 0.5 for x, y in dots)
            self.assertGreater(
                nearest - g["stroke"] / 2, g["rc"] - g["pad"], f"{name}: the wave stays outside the logo"
            )

    def test_the_dots_stay_in_budget(self):
        for style in ("split", "rail", "list"):
            _pl, g = self.geo(style, "ring")
            self.assertLessEqual(
                g["L"] / g["step"], 520, style
            )  # the script moves all the wave's dots every frame (a few multiplications each)
            self.assertLessEqual(
                g["step"], g["stroke"] / 2.5, f"{style}: dots must overlap into a solid line, not show as beads"
            )
            self.assertLessEqual(g["tstep"], g["stroke"] / 2.5, f"{style}: the track too")

    def test_where_the_ring_goes(self):
        pl, g = self.geo("split", "ring")
        self.assertTrue(g["ring"])
        im, x, y = pl["pics"]["side_cookie"]
        self.assertAlmostEqual(g["rx"], x + im.width / 2)  # round the big hero cookie, not the row's
        self.assertGreater(g["rc"], 150)
        pl, g = self.geo("rail", "ring")
        im, x, y = pl["pics"]["card"]
        self.assertAlmostEqual(g["ry"], y + im.height / 2)  # round the hero card
        pl, g = self.geo("list", "ring")
        im, x, y = pl["pics"]["row_cookie"]
        self.assertAlmostEqual(g["rx"], x + im.width / 2)  # list has only the row's cookie
        pl, g = self.geo("split", "bar")
        self.assertFalse(g["ring"])

    def test_the_choice_reaches_the_script(self):
        look = self.look(STYLE="split")
        for ind, want in (("ring", "RING = 1"), ("bar", "RING = 0")):
            self.assertIn(want, theme.script(look, theme.plan(look, 1920, 1080, "full", "progress", ind)))

    def test_the_list_row_makes_room_for_the_ring(self):
        look = self.look(STYLE="list")
        ring = theme.plan(look, 1920, 1080, "full", "progress", "ring")["pics"]["row_pill"][1]
        bar = theme.plan(look, 1920, 1080, "full", "progress", "bar")["pics"]["row_pill"][1]
        self.assertGreater(ring, bar)
