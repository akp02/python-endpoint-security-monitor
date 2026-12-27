"""Runs the PowerShell scripts in a copy of the project layout, with stand-ins for the programs."""

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.collector.conftest import KEY_A, KEY_A_HASH, KEY_B

ROOT = Path(__file__).parents[2]
STAND_IN = """
import json, os, sys
values = {name: value for name, value in os.environ.items() if name.startswith("EAM_")}
json.dump({"arguments": sys.argv[1:], "environ": values}, open("started.json", "w"))
sys.exit(7)
"""


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    shutil.copytree(ROOT / "scripts", root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    (root / ".venv" / "Scripts").mkdir(parents=True)
    shutil.copy(ROOT / ".venv" / "Scripts" / "python.exe", root / ".venv" / "Scripts")
    shutil.copy(ROOT / ".venv" / "pyvenv.cfg", root / ".venv")
    for name in ("agent", "collector"):
        (root / name).mkdir()
        (root / name / "__main__.py").write_text(STAND_IN)
    (root / "java.json").write_text(json.dumps({"dev": {"apiKey": KEY_B}}))
    return root


def run(project, script, *arguments, **environ):
    clean = {name: value for name, value in os.environ.items() if not name.startswith("EAM_")}
    result = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
         str(project / "scripts" / script), *map(str, arguments)],
        env={**clean, **environ}, capture_output=True, text=True, timeout=60,
    )
    started = project / "started.json"
    return result, json.loads(started.read_text()) if started.exists() else None


def assert_not_printed(result, *keys):
    printed = [key in result.stdout + result.stderr for key in keys]
    assert not any(printed)


def test_collector_script_creates_key_a_once(project):
    key_file = project / "collector-agent-key.private.json"
    result, started = run(project, "run-collector-dev.ps1", "-KeyFile", project / "java.json",
                          EAM_COLLECTOR_PORT="5999")
    assert result.returncode == 7
    content = key_file.read_bytes()
    key_a = json.loads(content)["dev"]["apiKey"]
    assert len(key_a) == 43
    digest = hashlib.sha256(key_a.encode()).hexdigest()
    environ = started["environ"]
    correct = (environ["EAM_COLLECTOR_AGENT_KEY_SHA256"].lower() == digest,
               environ["EAM_COLLECTOR_JAVA_API_KEY"] == KEY_B,
               key_a not in environ.values())  # the collector never gets the raw key
    assert correct == (True, True, True)
    assert environ["EAM_COLLECTOR_PORT"] == "5999"
    assert_not_printed(result, key_a, digest, digest.upper(), KEY_B)
    access = subprocess.run(["icacls", str(key_file)], capture_output=True, text=True).stdout
    assert access.count(":(") == 1  # one entry: the current user

    run(project, "run-collector-dev.ps1", "-KeyFile", project / "java.json")
    unchanged = key_file.read_bytes() == content
    assert unchanged


@pytest.mark.parametrize("content, message", [
    (None, "not found"), ("{ " + KEY_B, "not valid JSON"), ("{}", "no dev.apiKey"),
])
def test_collector_script_with_a_bad_java_key_file(project, content, message):
    (project / "java.json").unlink()
    if content is not None:
        (project / "java.json").write_text(content)
    result, started = run(project, "run-collector-dev.ps1", "-KeyFile", project / "java.json")
    assert result.returncode != 0 and started is None
    assert message.replace(" ", "") in "".join(result.stderr.split())
    assert_not_printed(result, KEY_B)
    assert not (project / "collector-agent-key.private.json").exists()


def test_agent_script_with_the_collector_switch(project):
    (project / "collector-agent-key.private.json").write_text(json.dumps({"dev": {"apiKey": KEY_A}}))
    result, started = run(project, "run-agent-dev.ps1", "-Collector", "-Once",
                          EAM_AGENT_SERVER_URL="http://127.0.0.1:1", EAM_AGENT_INTERVAL_SECONDS="30")
    assert result.returncode == 7
    assert started["arguments"] == ["--once"]
    uses_key_a = started["environ"].pop("EAM_AGENT_API_KEY") == KEY_A
    assert uses_key_a
    assert started["environ"] == {
        "EAM_AGENT_SERVER_URL": "https://192.168.56.1:5001",
        "EAM_AGENT_CA_FILE": str(project / "certs" / "ca.pem"),
        "EAM_AGENT_INTERVAL_SECONDS": "30",
    }
    assert_not_printed(result, KEY_A, KEY_A_HASH)


def test_agent_script_without_the_switch_is_unchanged(project):
    result, started = run(project, "run-agent-dev.ps1", "-KeyFile", project / "java.json")
    assert started["arguments"] == []
    assert list(started["environ"]) == ["EAM_AGENT_API_KEY"]
    uses_key_b = started["environ"]["EAM_AGENT_API_KEY"] == KEY_B
    assert uses_key_b


def test_agent_script_before_the_collector_has_run(project):
    result, started = run(project, "run-agent-dev.ps1", "-Collector")
    assert result.returncode != 0 and started is None
    assert "Keyfilenotfound" in "".join(result.stderr.split())
