"""Shared fixtures for the package, clipboard and installer scripts.

The scripts run in a copy, with stand-ins for the clipboard and the scheduled task, so nothing is
installed on this PC and its clipboard is never touched.
"""

import json
import os
import subprocess
from pathlib import Path

import pytest

from tests.agent.conftest import make_server  # noqa: F401 (fixture)

ROOT = Path(__file__).parents[2]
KEY = "DO-NOT-LEAK-new-key-0123456789_abcdefghijkl"
OLD_KEY = "DO-NOT-LEAK-old-key-0123456789_abcdefghijkl"
assert len(KEY) == len(OLD_KEY) == 43


def powershell(*arguments, timeout=60, **environ):
    clean = {name: value for name, value in os.environ.items() if not name.startswith("EAM_")}
    result = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", *map(str, arguments)],
        env={**clean, **environ}, capture_output=True, text=True, timeout=timeout,
    )
    printed = [key in result.stdout + result.stderr for key in (KEY, OLD_KEY)]
    assert not any(printed)  # no test may print a key
    return result


def squeeze(text):
    """PowerShell wraps long error lines, so compare without white space."""
    return "".join(text.split())


@pytest.fixture(scope="session")
def key_file(tmp_path_factory):
    path = tmp_path_factory.mktemp("key") / "agent.private.json"
    path.write_text(json.dumps({"dev": {"apiKey": KEY}}))
    return path
