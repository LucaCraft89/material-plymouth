"""The packages the part installs for itself (material_plymouth/deps.py): a missing script or label plugin is installed with the package manager on a real
system for a source or bundle install, and never for a package, a dry run or a staged root."""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fakes  # noqa: E402
import support  # noqa: E402
from test_hooks import FEDORA  # noqa: E402

from material_plymouth import deps, hooks  # noqa: E402


class FakeSystem:
    def __init__(self, script=False, label=False):
        self.script, self.label = script, label

    def script_plugin(self):
        return "/usr/lib64/plymouth/script.so" if self.script else None

    def label_plugin(self):
        return "/usr/lib64/plymouth/label.so" if self.label else None


def ctx(**kw):
    kw.setdefault("root", "")
    kw.setdefault("how", "source")
    kw.setdefault("dry_run", False)
    return SimpleNamespace(**kw)


class Wanted(unittest.TestCase):
    def test_only_a_source_or_bundle_install_on_the_real_system(self):
        self.assertTrue(deps.wanted(ctx()))
        self.assertFalse(deps.wanted(ctx(root="/staged")))
        self.assertFalse(deps.wanted(ctx(how="package")))
        self.assertFalse(deps.wanted(ctx(dry_run=True)))


class Missing(unittest.TestCase):
    def test_what_is_missing_is_named(self):
        self.assertEqual(deps.missing(FakeSystem()), ["Plymouth's script plugin", "Plymouth's text-label plugin"])
        self.assertEqual(deps.missing(FakeSystem(script=True)), ["Plymouth's text-label plugin"])
        self.assertEqual(deps.missing(FakeSystem(script=True, label=True)), [])


class Install(unittest.TestCase):
    def run_install(self, pm, system, rc=0):
        calls = []

        def runner(cmd, env=None):
            calls.append(cmd)
            if rc == 0:
                system.script = system.label = True  # the packages arrived
            return mock.Mock(returncode=rc)

        ok, what = deps.install(system, runner=runner, which=lambda m: "/usr/bin/" + m if m == pm else None)
        return ok, what, calls

    def test_dnf_installs_the_plugins(self):
        ok, what, calls = self.run_install("dnf", FakeSystem())
        self.assertTrue(ok, what)
        self.assertEqual(
            calls,
            [
                [
                    "dnf",
                    "install",
                    "-y",
                    "plymouth",
                    "plymouth-plugin-script",
                    "plymouth-plugin-label",
                    "plymouth-scripts",
                ]
            ],
        )

    def test_apt_updates_first_then_installs(self):
        ok, what, calls = self.run_install("apt-get", FakeSystem())
        self.assertTrue(ok, what)
        self.assertEqual(calls[0], ["apt-get", "update"])
        self.assertEqual(calls[1][:5], ["apt-get", "install", "-y", "--no-install-recommends", "plymouth"])

    def test_pacman_and_zypper_have_their_commands(self):
        self.assertEqual(
            self.run_install("pacman", FakeSystem())[2], [["pacman", "-S", "--needed", "--noconfirm", "plymouth"]]
        )
        self.assertEqual(
            self.run_install("zypper", FakeSystem())[2][0][:5],
            ["zypper", "--non-interactive", "install", "--no-recommends", "plymouth"],
        )

    def test_a_failing_package_manager_is_reported(self):
        ok, what, _ = self.run_install("dnf", FakeSystem(), rc=1)
        self.assertFalse(ok)
        self.assertIn("failed", what)

    def test_packages_that_arrive_but_leave_something_missing_say_what(self):
        system = FakeSystem()
        ok, what = deps.install(
            system,
            runner=lambda cmd, env=None: mock.Mock(returncode=0),
            which=lambda m: "/usr/bin/dnf" if m == "dnf" else None,
        )
        self.assertFalse(ok)
        self.assertIn("still missing", what)

    def test_no_package_manager_is_said(self):
        ok, what = deps.install(FakeSystem(), runner=lambda *a, **k: None, which=lambda m: None)
        self.assertFalse(ok)
        self.assertIn("no supported package manager", what)


class InTheHook(unittest.TestCase):
    """hook_install on a machine without the plugins: it installs them first (a fake package manager puts the files in the scratch root), or says why not."""

    @classmethod
    def setUpClass(cls):
        cls.c = support.core()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.fs = fakes.fedora(self.root)
        (self.root / "etc").mkdir(exist_ok=True)
        (self.root / "etc/os-release").write_text(FEDORA)
        for f in ("script.so", "label-freetype.so"):
            (self.root / "usr/lib64/plymouth" / f).unlink()  # the packages are not there
        for p in (
            mock.patch.object(hooks, "make_system", lambda root: self.fs),
            mock.patch.object(hooks.deps, "wanted", lambda c: True),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def ctx(self):
        from material_boot import plugins

        return plugins.make_ctx(root=str(self.root), yes=True)

    def test_a_missing_plugin_is_installed_then_the_theme_is_applied(self):
        def fake_install(system, runner=None, which=None):
            for f in ("script.so", "label-freetype.so"):
                (self.root / "usr/lib64/plymouth" / f).write_bytes(b"\x7fELF")
            return True, "installed Plymouth's packages with dnf: plymouth"

        with mock.patch.object(hooks.deps, "install", fake_install):
            r = hooks.hook_install(self.ctx())
        self.assertIn("installed Plymouth's packages with dnf", " ".join(r["notes"]))
        self.assertTrue((self.root / "usr/share/plymouth/themes/material").exists())

    def test_when_installing_fails_the_refusal_says_both(self):
        with mock.patch.object(
            hooks.deps, "install", lambda system, runner=None, which=None: (False, "`dnf install -y x` failed")
        ):
            with self.assertRaises(RuntimeError) as e:
                hooks.hook_install(self.ctx())
        self.assertIn("`dnf install -y x` failed", str(e.exception))
        self.assertIn("script plugin is not installed", str(e.exception))

    def test_nothing_is_tried_when_everything_is_there(self):
        for f in ("script.so", "label-freetype.so"):
            (self.root / "usr/lib64/plymouth" / f).write_bytes(b"\x7fELF")
        with mock.patch.object(hooks.deps, "install", side_effect=AssertionError("must not install")):
            hooks.hook_install(self.ctx())


if __name__ == "__main__":
    unittest.main()
