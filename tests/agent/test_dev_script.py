import json
import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "scripts" / "run-agent-dev.ps1"


def run_script(server, key_file):
    environ = {name: value for name, value in os.environ.items() if not name.startswith("EAM_AGENT_")}
    return subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT),
         "-Once", "-KeyFile", str(key_file)],
        env={**environ, "EAM_AGENT_SERVER_URL": server.url}, capture_output=True, text=True, timeout=60,
    )


def test_passes_the_key_and_the_exit_code(server, api_key, tmp_path):
    key_file = tmp_path / "keys.json"
    key_file.write_text(json.dumps({"dev": {"apiKey": api_key}}))
    server.problem(401, "UNAUTHORIZED")  # stops at once, so the real agent process never waits
    result = run_script(server, key_file)
    assert result.returncode == 1
    assert "Check EAM_AGENT_API_KEY" in result.stderr
    assert server.requests[0].headers["X-API-Key"] == api_key
    assert api_key not in result.stdout + result.stderr


@pytest.mark.parametrize("content, message", [
    (None, "not found"), ("{ API_KEY", "not valid JSON"), ("{}", "no dev.apiKey"),
])
def test_bad_key_file(server, api_key, tmp_path, content, message):
    key_file = tmp_path / "keys.json"
    if content is not None:
        key_file.write_text(content.replace("API_KEY", api_key))
    result = run_script(server, key_file)
    assert result.returncode != 0
    # PowerShell wraps long error lines, so compare without line breaks.
    assert message.replace(" ", "") in "".join(result.stderr.split())
    assert api_key not in result.stdout + result.stderr
    assert server.requests == []
