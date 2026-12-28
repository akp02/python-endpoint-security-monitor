"""Builds the package with scripts/build-agent.ps1 and runs the real exe against the HTTPS stub server."""

import json
import os
import shutil
import ssl
import subprocess

import pytest
import trustme

from scripts.check_package import find_problems
from tests.deploy.conftest import KEY, ROOT, powershell, squeeze
from tests.deploy.test_install_agent import pc, user_sid  # noqa: F401 (fixtures)

ID = "5d3508b7-335c-4bcb-b533-b7aed8ddba85"
PRIVATE_KEY = "-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----\n"


@pytest.fixture(scope="module")
def ca():
    return trustme.CA()


def build(folder, ca_file, key_file, **environ):
    result = powershell("-File", ROOT / "scripts" / "build-agent.ps1", "-DeployFolder", folder,
                        "-CaFile", ca_file, "-AgentKeyFile", key_file, timeout=300, **environ)
    return result, folder / "EndpointAgent"


@pytest.fixture(scope="module")
def package(tmp_path_factory, ca, key_file):
    root = tmp_path_factory.mktemp("build")
    ca.cert_pem.write_to_path(root / "ca.pem")
    result, package = build(root / "deploy", root / "ca.pem", key_file)
    assert result.returncode == 0, result.stderr
    assert list((root / "deploy").iterdir()) == [package]  # no work folder left
    return package


@pytest.fixture
def tls_server(make_server, ca):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ca.issue_cert("127.0.0.1").configure_cert(context)
    return make_server(context)


def expect_check_in(server):
    server.enrolled(ID)
    server.answer(204)


# --- contents ---

def test_contents(package):
    assert sorted(path.name for path in package.iterdir()) == ["app", "ca.pem", "install-agent.ps1"]
    assert sorted(path.name for path in (package / "app").iterdir()) == ["EndpointAgent.exe", "_internal"]
    assert (package / "install-agent.ps1").read_bytes() == (ROOT / "scripts" / "install-agent.ps1").read_bytes()
    folders = {path.name for path in (package / "app" / "_internal").iterdir() if path.is_dir()}
    assert folders == {"certifi", "charset_normalizer", "psutil"}  # nothing from the development tools
    assert find_problems(package, KEY) == []


def test_the_check_looks_inside_the_archives(package):
    # Text that is only in a compressed module takes the place of the key.
    [problem] = find_problems(package / "app", "is not valid UTF-8 JSON")
    assert problem == "EndpointAgent.exe (agent.config) contains the agent key"
    assert any("base_library.zip (" in line for line in find_problems(package / "app", "Codec Registry, API and helpers"))


@pytest.mark.parametrize("name, content, problem", [
    ("server.key", "", "is a key file"),
    ("collector-agent-key.private.json", "", "is a key file"),
    ("http-client.private.env.json", "", "is a key file"),
    ("renamed.txt", PRIVATE_KEY, "contains a private key"),
    ("renamed.txt", PRIVATE_KEY.replace("PRIVATE", "EC PRIVATE"), "contains a private key"),
    ("config.json", json.dumps({"apiKey": KEY}), "contains the agent key"),
])
def test_forbidden_files(tmp_path, name, content, problem):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / name).write_text(content)
    assert find_problems(tmp_path, KEY) == [f"app\\{name} {problem}"]


STAND_IN_PYINSTALLER = """
import os, pathlib, sys
app = pathlib.Path(sys.argv[sys.argv.index("--distpath") + 1], "EndpointAgent")
app.mkdir(parents=True)
(app / "EndpointAgent.exe").write_text(os.environ["STAND_IN_CONTENT"])
sys.exit(int(os.environ["STAND_IN_EXIT_CODE"]))
"""


@pytest.mark.parametrize("content, ca_content, exit_code, message", [
    ("fine", "CA", 0, None),
    (KEY, "CA", 0, "contains the agent key"),
    ("fine", "CA" + PRIVATE_KEY, 0, "ca.pem contains a private key"),
    ("fine", "CA", 1, "PyInstaller failed"),
])
def test_a_failed_build_leaves_no_package(tmp_path, key_file, content, ca_content, exit_code, message):
    fake = tmp_path / "modules" / "PyInstaller"
    (fake / "archive").mkdir(parents=True)
    (fake / "__init__.py").touch()
    (fake / "__main__.py").write_text(STAND_IN_PYINSTALLER)
    (fake / "archive" / "readers.py").write_text(
        "class CArchiveReader:\n    toc = {}\n    def __init__(self, path): pass\n")
    (tmp_path / "ca.pem").write_text(ca_content)
    old = tmp_path / "deploy" / "EndpointAgent"
    old.mkdir(parents=True)
    (old / "old.txt").touch()
    result, package = build(tmp_path / "deploy", tmp_path / "ca.pem", key_file, PYTHONPATH=str(fake.parent),
                            STAND_IN_CONTENT=content, STAND_IN_EXIT_CODE=str(exit_code))
    assert not (old / "old.txt").exists()
    if message is None:
        assert result.returncode == 0 and package.exists()
    else:
        assert result.returncode != 0 and not package.exists()
        assert squeeze(message) in squeeze(result.stderr)


@pytest.mark.parametrize("content", [None, "{ " + KEY, "{}"])
def test_no_build_without_a_usable_key_file(tmp_path, content):
    # Otherwise the check for the agent key would check nothing.
    (tmp_path / "ca.pem").write_text("CA")
    path = tmp_path / "key.json"
    if content is not None:
        path.write_text(content)
        result = subprocess.run(
            [ROOT / ".venv" / "Scripts" / "python.exe", ROOT / "scripts" / "check_package.py", tmp_path, path],
            capture_output=True, text=True)
        assert "no usable dev.apiKey" in result.stderr
        quoted = KEY in result.stdout + result.stderr
        assert not quoted
    else:
        result, _ = build(tmp_path / "deploy", tmp_path / "ca.pem", path)
        assert squeeze("Run scripts\\run-collector-dev.ps1") in squeeze(result.stderr)
    assert result.returncode != 0


# --- the real exe ---

def run_exe(package, tmp_path, server, ca_file):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "serverUrl": server.url, "apiKey": KEY, "caFile": str(ca_file), "logFile": str(tmp_path / "agent.log"),
    }), encoding="utf-8-sig")
    temp = tmp_path / "temp"
    temp.mkdir()
    result = subprocess.run(
        [package / "app" / "EndpointAgent.exe", "--config", config, "--once"], cwd=tmp_path,
        # No PATH, so no Python either. The agent variables must be ignored.
        env={"SystemRoot": os.environ["SystemRoot"], "SystemDrive": os.environ["SystemDrive"],
             "TEMP": str(temp), "TMP": str(temp),
             "EAM_AGENT_SERVER_URL": "not a url", "EAM_AGENT_API_KEY": "other"},
        capture_output=True, text=True, timeout=60,
    )
    assert list(temp.iterdir()) == []  # one-folder mode unpacks nothing
    log = (tmp_path / "agent.log").read_text()
    leaked = KEY in log + result.stdout + result.stderr
    assert not leaked
    return result, log


def test_exe_checks_in_over_https(package, tmp_path, tls_server):
    expect_check_in(tls_server)
    result, log = run_exe(package, tmp_path, tls_server, package / "ca.pem")
    assert result.returncode == 0, result.stderr
    assert "Check-in accepted." in log and "Check-in accepted." in result.stderr
    assert tls_server.paths == ["enroll", "checkins"]
    sent_key = [request.headers["X-API-Key"] == KEY for request in tls_server.requests]
    assert sent_key == [True, True]


def test_exe_refuses_an_untrusted_server(package, tmp_path, tls_server):
    trustme.CA().cert_pem.write_to_path(tmp_path / "other.pem")
    result, log = run_exe(package, tmp_path, tls_server, tmp_path / "other.pem")
    assert result.returncode == 1
    assert "certificate could not be verified" in log
    assert tls_server.requests == []


def test_installer_with_the_real_exe(package, pc, tls_server):  # noqa: F811
    shutil.copytree(package / "app", pc.package / "app")
    shutil.copy(package / "ca.pem", pc.package)
    script = pc.package / "install-agent.ps1"
    script.write_text(script.read_text().replace("$checkInSeconds = 4", "$checkInSeconds = 30"))
    pc.clipboard = KEY
    expect_check_in(tls_server)  # the test run
    expect_check_in(tls_server)  # the scheduled task
    result = pc.run(f"-ServerUrl {tls_server.url}")
    assert result.returncode == 0, result.stderr
    assert result.stderr.count("Check-in accepted.") == 1
    assert "Check-in accepted." in result.stdout
    assert tls_server.paths == ["enroll", "checkins"] * 2
    assert pc.running() == 1
    leaked = KEY in (pc.data / "agent.log").read_text()
    assert not leaked
    assert pc.run("-Uninstall").returncode == 0
    assert not pc.app.exists() and not pc.data.exists() and pc.running() == 0
