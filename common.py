"""Shared Camoufox launcher: real screen size on macOS, persistent profile, hidden (headless) unless asked to show."""
import re
import subprocess
import sys

from camoufox.fingerprints import Screen
from camoufox.sync_api import Camoufox

from runtime_paths import ROOT

PROFILE = ROOT / "profile"
PROFILE.mkdir(parents=True, exist_ok=True)


def screen_size() -> tuple[int, int]:
    """Logical desktop size (same numbers a browser reports as screen.width/height).

    macOS asks Finder; Linux and Windows have no osascript and use the default below.
    """
    if sys.platform == "darwin":
        try:
            out = subprocess.run(
                ["osascript", "-e", 'tell application "Finder" to get bounds of window of desktop'],
                capture_output=True, text=True, timeout=10,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            out = ""
        nums = [int(n) for n in re.findall(r"-?\d+", out)]
        if len(nums) == 4:
            return nums[2] - nums[0], nums[3] - nums[1]
    return 1728, 1117


def launch(headless: bool = False) -> Camoufox:
    """headless=True runs the same browser with no window: the worker's default. Sign-in needs a window."""
    w, h = screen_size()
    return Camoufox(
        headless=headless,
        os="macos",
        humanize=True,
        persistent_context=True,
        user_data_dir=str(PROFILE),
        screen=Screen(min_width=w, max_width=w, min_height=h, max_height=h),
        window=(w, h),
    )
