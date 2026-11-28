"""The packages the part needs: Plymouth itself, its script plugin and its text-label plugin. On a real system, for a source or bundle install, a missing one is
installed with the package manager (like the old Material GRUB installer did for its own); a package install declares them as requirements, and a staged root
or a dry run never touches anything. stdlib only."""

import os
import shutil
import subprocess

# by package manager: what provides Plymouth, the script plugin and a label plugin (some distributions split them, some do not)
PACKAGES = {
    "dnf": ["plymouth", "plymouth-plugin-script", "plymouth-plugin-label", "plymouth-scripts"],
    "zypper": ["plymouth", "plymouth-plugin-script", "plymouth-plugin-label", "plymouth-scripts"],
    "apt-get": ["plymouth", "plymouth-label"],
    "pacman": ["plymouth"],
}
COMMANDS = {
    "dnf": [["dnf", "install", "-y"]],
    "zypper": [["zypper", "--non-interactive", "install", "--no-recommends"]],
    "apt-get": [["apt-get", "update"], ["apt-get", "install", "-y", "--no-install-recommends"]],
    "pacman": [["pacman", "-S", "--needed", "--noconfirm"]],
}


def wanted(ctx):
    """Only a source or bundle install on the real system, not a dry run."""
    return not ctx.root and ctx.how != "package" and not ctx.dry_run


def missing(system):
    """What the system lacks of what apply needs from packages (the initramfs tool is the system's own, not ours to install)."""
    out = []
    if not system.script_plugin():
        out.append("Plymouth's script plugin")
    if not system.label_plugin():
        out.append("Plymouth's text-label plugin")
    return out


def install(system, runner=None, which=None):
    """Install the packages, then look again. -> (True, a sentence) when nothing is missing afterwards, else (False, why)."""
    runner, which = runner or subprocess.run, which or shutil.which
    pm = next((m for m in PACKAGES if which(m)), None)
    if pm is None:
        return False, "no supported package manager was found (dnf, zypper, apt-get, pacman)"
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
    names = PACKAGES[pm]
    for i, cmd in enumerate(COMMANDS[pm]):
        full = cmd + names if i == len(COMMANDS[pm]) - 1 else cmd
        if runner(full, env=env).returncode != 0:
            return False, f"`{' '.join(full)}` failed"
    left = missing(system)
    if left:
        return False, f"{pm} installed {' '.join(names)}, but this is still missing: {', '.join(left)}"
    return True, f"installed Plymouth's packages with {pm}: {' '.join(names)}"
