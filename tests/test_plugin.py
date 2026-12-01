"""The command, end to end: this part is installed with packaging/install-tree.sh, found by the core's plugin dispatcher, and driven as
`material-boot plymouth ...` against a staged root, with small fake dracut / lsinitrd / plymouth-set-default-theme programs run through the real subprocess
path. Needs material-boot-core (REQUIRE_CONTRACT=1 in CI) and its built data. usage: python3 tests/test_plugin.py"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes  # noqa: E402
import support  # noqa: E402
from fakes import snapshot  # noqa: E402
from support import FEDORA  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LIB = Path(os.environ["MATERIAL_LIB"])
THEME = "usr/share/plymouth/themes/material"

DRACUT = """#!/bin/sh
[ -n "$FAKE_DRACUT_FAIL" ] && { echo "dracut: boom" >&2; exit 1; }
for i in "$FAKE_ROOT"/boot/initramfs-*.img; do
  { echo usr/lib64/plymouth/script.so; echo usr/lib64/plymouth/label-freetype.so; [ -d "$FAKE_ROOT/%(theme)s" ] && for f in "$FAKE_ROOT/%(theme)s"/*; do echo "usr/share/plymouth/themes/material/$(basename "$f")"; done; head -c 2000 /dev/zero | tr '\\0' x; } > "$i"
done
"""
LISTER = '#!/bin/sh\ncat "$1"\n'
SETDEF = """#!/bin/sh
f="$FAKE_ROOT/etc/plymouth/default-theme"
mkdir -p "$(dirname "$f")"
if [ $# -eq 0 ]; then cat "$f" 2>/dev/null || echo bgrt; elif [ "$1" = "--reset" ]; then echo bgrt > "$f"; else echo "$1" > "$f"; fi
"""


class GrubRegen(unittest.TestCase):
    """After a change of the kernel command line grub.cfg is rebuilt with `material-boot grub apply`: the old `material-grub` command is gone."""

    def setUp(self):
        from material_plymouth import plugin

        self.plugin = plugin
        self.ran = []
        self.system = type("S", (), {"run": lambda s, cmd: (self.ran.append(cmd) or 0, "")})()

    def test_without_the_grub_part_there_is_nothing_to_rebuild(self):
        core = type("C", (), {"parts": ("plymouth",)})()
        self.assertIsNone(self.plugin._grub_regen(self.system, core))

    def test_with_the_grub_part_it_runs_material_boot_grub_apply(self):
        core = type("C", (), {"parts": ("grub", "plymouth")})()
        old = os.environ.get("MB_CLI_SELF")
        os.environ["MB_CLI_SELF"] = "/usr/bin/material-boot"
        try:
            regen = self.plugin._grub_regen(self.system, core)
        finally:
            os.environ.pop("MB_CLI_SELF") if old is None else os.environ.update(MB_CLI_SELF=old)
        self.assertEqual(regen(), (True, ""))
        self.assertEqual(self.ran, [["/usr/bin/material-boot", "grub", "apply"]])


class Command(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (LIB / "material_boot/plugins.py").is_file():
            msg = f"material-boot-core at {LIB} has no plugin API"
            if os.environ.get("REQUIRE_CONTRACT") == "1":
                raise AssertionError(msg)
            raise unittest.SkipTest(msg)
        support.core()
        cls.tmp = tempfile.TemporaryDirectory()
        t = Path(cls.tmp.name)
        prefix = (
            t / "installed/usr"
        )  # the manifest names the final place of the files: install with that as the prefix, no DESTDIR
        subprocess.run([str(ROOT / "packaging/install-tree.sh"), str(ROOT), "", str(prefix)], check=True)
        cls.plugins = prefix / "share/material-boot/plugins.d"
        cls.bin = t / "bin"
        cls.bin.mkdir()
        for name, body in (
            ("dracut", DRACUT % {"theme": THEME}),
            ("lsinitrd", LISTER),
            ("plymouth-set-default-theme", SETDEF),
        ):
            (cls.bin / name).write_text(body)
            (cls.bin / name).chmod(0o755)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(dir=self.tmp.name))
        fakes.base_root(self.root, ("6.1.0",))
        (self.root / "etc/os-release").write_text(FEDORA)
        (self.root / "etc/default/grub").write_text('GRUB_CMDLINE_LINUX_DEFAULT="quiet"\n')
        self.env = dict(
            os.environ,
            MATERIAL_PLUGIN_PATH=str(self.plugins),
            MATERIAL_LIB=str(LIB),
            PYTHONPATH=str(LIB),
            MATERIAL_OVERRIDES="/nonexistent/overrides.json",
            MG_BGRT_IMAGE="/nonexistent",
            PATH=f"{self.bin}:{os.environ['PATH']}",
            FAKE_ROOT=str(self.root),
        )
        self.env.pop("FAKE_DRACUT_FAIL", None)

    def mg(self, *args, **env):
        r = subprocess.run(
            [sys.executable, "-m", "material_boot", *args],
            capture_output=True,
            text=True,
            env={**self.env, **env},
            stdin=subprocess.DEVNULL,
            timeout=300,
        )
        return r.returncode, r.stdout + r.stderr

    def test_the_core_finds_the_part(self):
        rc, out = self.mg("help")
        self.assertIn("plymouth", out)
        rc, out = self.mg("version")
        self.assertRegex(out, r"plymouth \d+\.\d+\.\d+")

    def test_the_manifest_is_valid_for_the_installed_core(self):
        rc, out = self.mg("core", "parts")
        self.assertEqual(rc, 0, out)
        self.assertRegex(out, r"plymouth\s+\d+\.\d+\.\d+\s+ok")
        rc, out = self.mg("core", "doctor")
        self.assertEqual(rc, 0, out)
        self.assertRegex(out, r"ok\s+plymouth \d+\.\d+\.\d+")

    def test_preview_writes_a_still_of_each_screen(self):
        from PIL import Image

        for screen in ("boot", "password", "shutdown", "reboot"):
            out = self.root / f"{screen}.png"
            rc, text = self.mg("plymouth", "preview", screen, str(out), "--size", "640x360", "--root", str(self.root))
            self.assertEqual(rc, 0, text)
            self.assertEqual(Image.open(out).size, (640, 360), screen)

    def test_preview_without_the_indicator_and_its_numbers_for_a_viewer(self):
        from PIL import Image, ImageChops

        a, b, js = self.root / "a.png", self.root / "b.png", self.root / "g.json"
        base = ("--size", "640x360", "--root", str(self.root), "--indicator", "ring")
        self.assertEqual(self.mg("plymouth", "preview", "boot", str(a), *base)[0], 0)
        rc, text = self.mg("plymouth", "preview", "boot", str(b), "--no-indicator", "--geometry", str(js), *base)
        self.assertEqual(rc, 0, text)
        self.assertIsNotNone(
            ImageChops.difference(Image.open(a), Image.open(b)).getbbox(), "the indicator is left out of the still"
        )
        spec = json.loads(js.read_text())
        for k in (
            "L",
            "lam",
            "amp",
            "stroke",
            "gap",
            "step",
            "ring",
            "rx",
            "ry",
            "ra",
            "rb",
            "rc",
            "wave",
            "track",
            "mode",
            "period",
        ):
            self.assertIn(k, spec)
        self.assertEqual((spec["W"], spec["H"]), (640, 360))
        self.assertEqual(spec["ring"], 1)
        # the still without the indicator differs from the one with it only inside the ring's box
        x0, x1 = (
            spec["rx"] - spec["ra"] - spec["stroke"] - spec["amp"],
            spec["rx"] + spec["ra"] + spec["stroke"] + spec["amp"],
        )
        y0, y1 = (
            spec["ry"] - spec["rb"] - spec["stroke"] - spec["amp"],
            spec["ry"] + spec["rb"] + spec["stroke"] + spec["amp"],
        )
        box = ImageChops.difference(Image.open(a), Image.open(b)).getbbox()
        self.assertTrue(
            box[0] >= x0 - 2 and box[2] <= x1 + 2 and box[1] >= y0 - 2 and box[3] <= y1 + 2, (box, (x0, y0, x1, y1))
        )

    def test_a_logo_of_your_own_is_drawn_in_the_cookie(self):
        from PIL import Image

        (self.root / "var/lib/material-boot").mkdir(parents=True)
        logo = Image.new("RGBA", (200, 100), (0, 0, 0, 0))
        logo.paste((220, 30, 30, 255), (20, 10, 180, 90))
        logo.save(self.root / "var/lib/material-boot/logo.png")

        def reds(conf, **env):
            (self.root / "etc/material-grub.conf").write_text(conf)
            out = self.root / "own.png"
            rc, text = self.mg(
                "plymouth",
                "preview",
                "boot",
                str(out),
                "--size",
                "1280x720",
                "--root",
                str(self.root),
                "--no-indicator",
                **env,
            )
            self.assertEqual(rc, 0, text)
            im = Image.open(out).convert("RGB")
            return sum(1 for p in im.getdata() if p[0] > 190 and p[1] < 70 and p[2] < 70)

        own = "LOGO_FILE=/var/lib/material-boot/logo.png\n"
        self.assertGreater(reds(own + "LOGO_STYLE=colour\n"), 500, "the logo of your own, in colour, is in the cookie")
        self.assertEqual(reds(own), 0, "as a silhouette it is the dark ink, not red")
        self.assertEqual(reds("LOGO_STYLE=colour\n"), 0, "without LOGO_FILE the picture is not used")
        (self.root / "var/lib/material-boot/logo.png").write_bytes(b"junk")
        self.assertEqual(reds(own + "LOGO_STYLE=colour\n"), 0, "a broken file falls back to the firmware's logo")

    def test_status(self):
        rc, out = self.mg("plymouth", "status", "--json", "--root", str(self.root))
        self.assertEqual(rc, 0, out)
        st = json.loads(out)
        self.assertFalse(st["installed"])
        self.assertTrue(st["script_plugin"].endswith("script.so"))
        self.assertEqual(st["initramfs_tool"], "dracut")

    def test_build_only_writes_the_theme_to_a_directory(self):
        out_dir = self.root / "preview"
        rc, out = self.mg(
            "plymouth", "build", str(out_dir), "--style", "list", "--size", "1366x768", "--root", str(self.root)
        )
        self.assertEqual(rc, 0, out)
        self.assertTrue((out_dir / "material.script").is_file())
        self.assertIn("1366x768", out)
        self.assertFalse((self.root / THEME).exists(), "nothing was installed")

    def test_dry_run_changes_nothing(self):
        before = snapshot(self.root)
        rc, out = self.mg("plymouth", "apply", "--dry-run", "--root", str(self.root))
        self.assertEqual(rc, 0, out)
        self.assertIn("Would:", out)
        self.assertEqual(snapshot(self.root), before)

    def test_apply_then_remove(self):
        rc, out = self.mg("plymouth", "apply", "--yes", "--root", str(self.root))
        self.assertEqual(rc, 0, out)
        self.assertTrue((self.root / THEME / "material.script").is_file())
        self.assertEqual((self.root / "etc/plymouth/default-theme").read_text().strip(), "material")
        self.assertIn("themes/material", (self.root / "boot/initramfs-6.1.0.img").read_text())
        self.assertIn("quiet splash", (self.root / "etc/default/grub").read_text())
        rc, out = self.mg("plymouth", "status", "--json", "--root", str(self.root))
        self.assertTrue(json.loads(out)["installed"])
        rc, out = self.mg("plymouth", "apply", "--yes", "--if-changed", "--root", str(self.root))
        self.assertIn("nothing to do", out)
        rc, out = self.mg("plymouth", "remove", "--yes", "--root", str(self.root))
        self.assertEqual(rc, 0, out)
        self.assertFalse((self.root / THEME).exists())
        self.assertEqual((self.root / "etc/plymouth/default-theme").read_text().strip(), "bgrt")
        self.assertEqual((self.root / "etc/default/grub").read_text(), 'GRUB_CMDLINE_LINUX_DEFAULT="quiet"\n')

    def test_a_failing_rebuild_rolls_back_through_the_real_command(self):
        before = snapshot(self.root)
        rc, out = self.mg("plymouth", "apply", "--yes", "--root", str(self.root), FAKE_DRACUT_FAIL="1")
        self.assertEqual(rc, 1, out)
        self.assertIn("dracut failed", out)
        self.assertIn("put back", out)
        # the fake default-theme tool reports "bgrt" for a missing file and writes it on a reset: the same state, so it is compared by value
        after = snapshot(self.root)
        after.pop("etc/plymouth/default-theme", None)
        self.assertEqual(after, before)
        self.assertEqual((self.root / "etc/plymouth/default-theme").read_text().strip(), "bgrt")

    def test_declining_is_the_default_without_a_terminal(self):
        rc, out = self.mg("plymouth", "apply", "--root", str(self.root))
        self.assertEqual(rc, 0, out)
        self.assertNotIn(
            "splash",
            (self.root / "etc/default/grub").read_text(),
            "no --yes and no terminal: the command line is left alone",
        )
        self.assertTrue((self.root / THEME).is_dir())

    def bundle(self):
        """A bundle made of the core checkout and this part: `material-boot core install --bundle` takes the core from lib/ and the part from parts/plymouth."""
        core = LIB if (LIB / "material_boot").is_dir() else LIB.parent
        b = Path(tempfile.mkdtemp(dir=self.tmp.name)) / "bundle"
        (b / "lib").mkdir(parents=True)
        (b / "parts/plymouth").mkdir(parents=True)
        (b / "lib/material_boot").symlink_to(core / "material_boot")
        for d in ("scripts", "assets", "bin"):
            if not (core / d).exists():
                self.skipTest(f"the core at {core} has no {d}/ to make a bundle of")
            (b / d).symlink_to(core / d)
        (b / "parts/plymouth/manifest.json").write_text((self.plugins / "plymouth.json").read_text())
        return b

    def test_the_unified_installer_installs_and_removes_the_part(self):
        b = self.bundle()
        rc, out = self.mg(
            "core", "install", "--bundle", str(b), "--root", str(self.root), "--only", "plymouth", "--yes"
        )
        self.assertEqual(rc, 0, out)
        self.assertTrue((self.root / THEME / "material.script").is_file(), out)
        self.assertEqual((self.root / "etc/plymouth/default-theme").read_text().strip(), "material")
        state = json.loads((self.root / "var/lib/material-grub/state.json").read_text())
        self.assertIn("plymouth", state["parts"], state)
        rc, out = self.mg(
            "core",
            "install",
            "--bundle",
            str(b),
            "--root",
            str(self.root),
            "--uninstall",
            "--only",
            "plymouth",
            "--yes",
        )
        self.assertEqual(rc, 0, out)
        self.assertFalse((self.root / THEME).exists())
        self.assertEqual((self.root / "etc/plymouth/default-theme").read_text().strip(), "bgrt")
        self.assertNotIn("plymouth", json.loads((self.root / "var/lib/material-grub/state.json").read_text())["parts"])

    def test_an_install_chosen_from_a_package_changes_nothing_about_the_boot(self):
        b = self.bundle()
        rc, out = self.mg("core", "install", "--bundle", str(b), "--root", str(self.root), "--only", "core", "--yes")
        self.assertEqual(rc, 0, out)  # the core is there, as its own package would have put it
        rc, out = self.mg(
            "core", "install", "--bundle", str(b), "--root", str(self.root), "--only", "plymouth", "--from-package"
        )
        self.assertEqual(rc, 0, out)
        self.assertFalse((self.root / THEME).exists(), "the package did not turn the splash on")
        self.assertIn("plymouth", json.loads((self.root / "var/lib/material-grub/state.json").read_text())["parts"])
        self.assertNotIn("splash", (self.root / "etc/default/grub").read_text())

    def test_a_bad_option_is_a_usage_error_not_a_crash(self):
        rc, out = self.mg("plymouth", "apply", "--no-such-thing")
        self.assertNotEqual(rc, 0)
        self.assertNotIn("Traceback", out)


if __name__ == "__main__":
    unittest.main()
