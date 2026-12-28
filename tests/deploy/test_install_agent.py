"""Runs install-agent.ps1 in a copy, with other folders and stand-ins for the task and the clipboard."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.deploy.conftest import KEY, OLD_KEY, ROOT, powershell, squeeze

# Behaves as told by behavior.txt next to it: the exit code of --once and whether check-ins work.
FAKE_AGENT = r"""
using System; using System.IO; using System.Text.RegularExpressions; using System.Threading;
class Agent {
    static int Main(string[] args) {
        string[] behavior = File.ReadAllLines(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "behavior.txt"));
        string config = File.ReadAllText(args[1]);
        if (Array.IndexOf(args, "--once") >= 0) {
            Console.Error.WriteLine("message from " + behavior[0]);
            return int.Parse(behavior[1]);
        }
        string log = Regex.Match(config, "\"logFile\": *\"([^\"]*)\"").Groups[1].Value.Replace(@"\\", @"\");
        string text = behavior[2] == "works" ? "INFO Check-in accepted." : "WARNING Check-in failed.";
        File.AppendAllText(log, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss,fff ") + text + "\n");
        Thread.Sleep(60000);
        return 0;
    }
}
"""

# The real New-ScheduledTask* only build objects. Everything that would change this PC is replaced.
STAND_INS = r"""
$ErrorActionPreference = 'Stop'
Import-Module ScheduledTasks -Function New-ScheduledTask*
$state = $env:STAND_IN_STATE
function Note($text) { Add-Content -LiteralPath "$state\calls.txt" $text }
function Get-Clipboard([switch]$Raw) { [IO.File]::ReadAllText("$state\clipboard.txt") }
function Set-Clipboard($Value) { [IO.File]::WriteAllText("$state\clipboard.txt", [string]$Value) }
function Get-ScheduledTask($TaskName, $TaskPath) { if (Test-Path "$state\task.json") { $TaskName } }
function Register-ScheduledTask($TaskName, $TaskPath, $Description, $Action, $Trigger, $Principal, $Settings, [switch]$Force) {
    Note 'register'
    [IO.File]::WriteAllText("$state\task.json", (ConvertTo-Json @{
        name = "$TaskPath$TaskName"; execute = $Action.Execute; arguments = $Action.Arguments
        trigger = $Trigger.CimClass.CimClassName; user = $Principal.UserId
        logon = [string]$Principal.LogonType; level = [string]$Principal.RunLevel
        limit = $Settings.ExecutionTimeLimit; instances = [string]$Settings.MultipleInstances
        restarts = $Settings.RestartCount; restartAfter = $Settings.RestartInterval
        needsMains = $Settings.DisallowStartIfOnBatteries; stopsOnBattery = $Settings.StopIfGoingOnBatteries
    }))
}
function Start-ScheduledTask($TaskName, $TaskPath) {
    Note 'start'
    $task = [IO.File]::ReadAllText("$state\task.json") | ConvertFrom-Json
    # Through the shell, so it doesn't keep the test's output pipes open.
    $start = New-Object Diagnostics.ProcessStartInfo $task.execute.Trim('"'), $task.arguments
    $start.UseShellExecute = $true
    $start.WindowStyle = 'Hidden'
    [Diagnostics.Process]::Start($start) | Out-Null
}
function Stop-ScheduledTask($TaskName, $TaskPath) { Note 'stop' }
function Unregister-ScheduledTask($TaskName, $TaskPath, [switch]$Confirm) {
    Note 'unregister'
    Remove-Item "$state\task.json"
}
foreach ($command in 'Get-Clipboard', 'Set-Clipboard', 'Get-ScheduledTask', 'Register-ScheduledTask',
    'Start-ScheduledTask', 'Stop-ScheduledTask', 'Unregister-ScheduledTask') {
    $found = Get-Command $command
    if ($found.CommandType -ne 'Function' -or $found.Module) { throw "$command is not the stand-in" }
}
"""


@pytest.fixture(scope="session")
def fake_agent(tmp_path_factory):
    folder = tmp_path_factory.mktemp("fake")
    (folder / "agent.cs").write_text(FAKE_AGENT)
    compiler = Path(os.environ["SystemRoot"], "Microsoft.NET", "Framework64", "v4.0.30319", "csc.exe")
    subprocess.run([compiler, "/nologo", f"/out:{folder / 'EndpointAgent.exe'}", folder / "agent.cs"], check=True)
    return folder / "EndpointAgent.exe"


@pytest.fixture(scope="session")
def user_sid():
    output = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, check=True)
    return output.stdout.strip().split(",")[1].strip('"')


class Pc:
    """The folders, the task and the clipboard of a pretended PC."""

    def __init__(self, root, user_sid):
        self.package = root / "share" / "EndpointAgent"
        self.programs, self.program_data = root / "Program Files", root / "ProgramData"
        self.app, self.data = self.programs / "EndpointAgent", self.program_data / "EndpointAgent"
        self.state = root / "state"
        for folder in (self.package, self.programs, self.program_data, self.state):
            folder.mkdir(parents=True)
        (root / "stand-ins.ps1").write_text(STAND_INS)
        self.stand_ins = root / "stand-ins.ps1"
        self.calls_file = self.state / "calls.txt"
        self.clipboard = ""
        (self.package / "ca.pem").write_text("CA one")
        script = (ROOT / "scripts" / "install-agent.ps1").read_text()
        # Tests don't run elevated, so the current user takes the place of the Administrators group.
        for old, new in [
            ("[Environment]::GetFolderPath('ProgramFiles')", f"'{self.programs}'"),
            ("[Environment]::GetFolderPath('CommonApplicationData')", f"'{self.program_data}'"),
            ("#Requires -RunAsAdministrator\n", ""),
            ("$administrators = 'S-1-5-32-544'", f"$administrators = '{user_sid}'"),
            ("$checkInSeconds = 60", "$checkInSeconds = 4"),
        ]:
            assert script.count(old) == 1
            script = script.replace(old, new)
        (self.package / "install-agent.ps1").write_text(script)

    @property
    def clipboard(self):
        return (self.state / "clipboard.txt").read_text()

    @clipboard.setter
    def clipboard(self, text):
        (self.state / "clipboard.txt").write_text(text)

    def use_fake(self, fake_agent, version, once=0, service="works"):
        shutil.rmtree(self.package / "app", ignore_errors=True)
        (self.package / "app").mkdir()
        shutil.copy(fake_agent, self.package / "app")
        (self.package / "app" / "behavior.txt").write_text(f"{version}\n{once}\n{service}\n")

    def run(self, arguments="", package=None):
        self.calls_file.unlink(missing_ok=True)
        script = f"{package or self.package}\\install-agent.ps1"
        return powershell("-Command", f". '{self.stand_ins}'; & '{script}' {arguments}",
                          STAND_IN_STATE=str(self.state))

    @property
    def calls(self):
        return self.calls_file.read_text().split() if self.calls_file.exists() else []

    @property
    def task(self):
        path = self.state / "task.json"
        return json.loads(path.read_text()) if path.exists() else None

    @property
    def version(self):
        return (self.app / "behavior.txt").read_text().split()[0]

    @property
    def config(self):
        return json.loads((self.data / "config.json").read_text())

    def has_key(self, key):
        return self.config["apiKey"] == key

    def running(self):
        query = "Get-Process EndpointAgent -ErrorAction SilentlyContinue | ForEach-Object Path"
        lines = powershell("-Command", query).stdout.splitlines()
        return sum(line.lower() == str(self.app / "EndpointAgent.exe").lower() for line in lines)

    def leftovers(self):
        return sorted(path.name for folder in (self.programs, self.data) if folder.exists()
                      for path in folder.iterdir() if path.name not in ("EndpointAgent", "config.json", "ca.pem", "agent.log"))

    def stop(self):
        query = (f"Get-Process EndpointAgent -ErrorAction SilentlyContinue | "
                 f"Where-Object Path -like '{self.programs}\\*' | Stop-Process -Force")
        powershell("-Command", query)


@pytest.fixture
def pc(tmp_path, user_sid):
    pc = Pc(tmp_path, user_sid)
    yield pc
    pc.stop()


@pytest.fixture
def installed(pc, fake_agent):
    """A PC with version one, installed with the old key."""
    pc.use_fake(fake_agent, "one")
    pc.clipboard = OLD_KEY
    result = pc.run()
    assert result.returncode == 0, result.stderr
    return pc


def access(path):
    """Who has access, and whether anything is inherited from the parent folder."""
    query = (f"$acl = Get-Acl -LiteralPath '{path}'; $acl.AreAccessRulesProtected; "
             "$acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier]) | "
             "ForEach-Object { \"$($_.IdentityReference.Value) $($_.FileSystemRights) $($_.AccessControlType)\" }")
    protected, *rules = powershell("-Command", query).stdout.splitlines()
    return protected == "True", sorted(rules)


def test_the_real_script_needs_an_elevated_powershell():
    script = ROOT / "scripts" / "install-agent.ps1"
    elevated = powershell("-Command", "([Security.Principal.WindowsPrincipal]"
                          "[Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(544)").stdout.strip()
    if elevated == "True":
        pytest.skip("this test run is elevated")
    result = powershell("-File", script, "-Uninstall")
    assert result.returncode != 0
    assert "Administrator" in result.stderr


def test_first_install(pc, fake_agent, user_sid):
    pc.use_fake(fake_agent, "one")
    pc.clipboard = f" {KEY}\r\n"
    result = pc.run()
    assert result.returncode == 0, result.stderr
    assert "message from one" in result.stderr  # the agent's own output
    assert "INFO Check-in accepted." in result.stdout
    assert pc.clipboard == ""
    assert pc.version == "one" and pc.running() == 1
    assert pc.calls == ["register", "start"]
    assert pc.has_key(KEY)
    config = pc.config
    del config["apiKey"]
    assert config == {
        "serverUrl": "https://192.168.56.1:5001", "caFile": str(pc.data / "ca.pem"),
        "intervalSeconds": 60, "logFile": str(pc.data / "agent.log"),
    }
    assert (pc.data / "config.json").read_bytes()[:1] == b"{"  # no BOM
    assert (pc.data / "ca.pem").read_text() == "CA one"
    assert pc.leftovers() == []

    full = sorted(f"{sid} FullControl Allow" for sid in ("S-1-5-18", user_sid))
    assert access(pc.data) == (True, full)
    for name in ("config.json", "ca.pem", "agent.log"):
        assert access(pc.data / name) == (False, full)  # inherited, nothing else

    assert pc.task == {
        "name": "\\EndpointAgent", "execute": f'"{pc.app}\\EndpointAgent.exe"',
        "arguments": f'--config "{pc.data}\\config.json"', "trigger": "MSFT_TaskBootTrigger",
        "user": "SYSTEM", "logon": "ServiceAccount", "level": "Highest",
        "limit": "PT0S", "instances": "IgnoreNew", "restarts": 10, "restartAfter": "PT1M",
        "needsMains": False, "stopsOnBattery": False,
    }


def test_server_url_and_a_network_share(pc, fake_agent):
    pc.use_fake(fake_agent, "one")
    pc.clipboard = KEY
    share = "\\\\localhost\\" + str(pc.package).replace(":", "$", 1)
    if not os.path.exists(share):
        pytest.skip("the administrative share is not reachable")
    result = pc.run("-ServerUrl https://10.0.0.1:5002", package=share)
    assert result.returncode == 0, result.stderr
    assert pc.config["serverUrl"] == "https://10.0.0.1:5002"


@pytest.mark.parametrize("clipboard", ["", "some text", KEY + "x", KEY[:-1], KEY[:-1] + "!", f"{KEY}\n{KEY}"])
def test_without_a_valid_key(pc, fake_agent, clipboard):
    pc.use_fake(fake_agent, "one")
    pc.clipboard = clipboard
    result = pc.run()
    assert result.returncode != 0
    assert squeeze("scripts\\copy-agent-key.ps1") in squeeze(result.stderr)
    unchanged = pc.clipboard == clipboard.replace("\r\n", "\n")
    assert unchanged
    assert not pc.app.exists() and not pc.data.exists() and pc.calls == []


@pytest.mark.parametrize("missing", ["app/EndpointAgent.exe", "ca.pem"])
def test_incomplete_package(pc, fake_agent, missing):
    pc.use_fake(fake_agent, "one")
    (pc.package / missing).unlink()
    pc.clipboard = KEY
    result = pc.run()
    assert result.returncode != 0 and "is missing" in result.stderr
    kept = pc.clipboard == KEY  # not used up
    assert kept and not pc.data.exists()


@pytest.mark.parametrize("once, service, calls", [
    (1, "works", []),
    (0, "fails", ["register", "start", "stop", "unregister"]),
])
def test_failed_first_install_leaves_nothing(pc, fake_agent, once, service, calls):
    pc.use_fake(fake_agent, "one", once, service)
    pc.clipboard = KEY
    result = pc.run()
    assert result.returncode != 0
    assert "message from one" in result.stderr
    if service == "fails":
        assert "WARNING Check-in failed." in result.stdout  # the log is shown before it is removed
    assert pc.calls == calls and pc.task is None and pc.running() == 0
    assert not pc.app.exists() and not pc.data.exists() and pc.leftovers() == []


def test_upgrade_keeps_the_key(installed, fake_agent):
    installed.use_fake(fake_agent, "two")
    (installed.package / "ca.pem").write_text("CA two")
    installed.clipboard = "some text"
    result = installed.run()
    assert result.returncode == 0, result.stderr
    assert "Keeping the installed one" in result.stdout
    assert installed.version == "two" and installed.running() == 1
    assert installed.has_key(OLD_KEY) and installed.clipboard == "some text"
    assert (installed.data / "ca.pem").read_text() == "CA two"
    assert (installed.data / "agent.log").read_text().count("accepted") == 2
    assert installed.calls == ["stop", "register", "start"] and installed.leftovers() == []


def test_upgrade_with_a_new_key(installed, fake_agent):
    installed.use_fake(fake_agent, "two")
    installed.clipboard = KEY
    assert installed.run().returncode == 0
    assert installed.has_key(KEY) and installed.clipboard == ""


@pytest.mark.parametrize("once, service, calls", [
    (1, "works", []),  # the installed agent is never stopped
    (0, "fails", ["stop", "register", "start", "stop", "start"]),
])
def test_failed_upgrade_keeps_the_old_version(installed, fake_agent, once, service, calls):
    installed.use_fake(fake_agent, "two", once, service)
    (installed.package / "ca.pem").write_text("CA two")
    installed.clipboard = KEY
    result = installed.run()
    assert result.returncode != 0
    assert installed.calls == calls and installed.task is not None
    assert installed.version == "one" and installed.running() == 1
    assert installed.has_key(OLD_KEY)
    assert (installed.data / "ca.pem").read_text() == "CA one"
    assert installed.leftovers() == []


def test_interrupted_upgrade_is_repaired(installed, fake_agent):
    installed.stop()
    installed.app.rename(installed.programs / "EndpointAgent.old")
    (installed.programs / "EndpointAgent.new").mkdir()
    (installed.data / "new").mkdir()
    installed.use_fake(fake_agent, "two")
    result = installed.run()
    assert result.returncode == 0, result.stderr
    assert installed.version == "two" and installed.leftovers() == []


def test_uninstall(installed):
    result = installed.run("-Uninstall")
    assert result.returncode == 0, result.stderr
    assert installed.calls == ["stop", "unregister"] and installed.task is None
    assert installed.running() == 0
    assert not installed.app.exists() and not installed.data.exists()
    assert installed.run("-Uninstall").returncode == 0  # nothing left to remove


@pytest.mark.parametrize("arguments", ["", "-Uninstall"])
def test_data_folder_that_is_a_link(pc, fake_agent, tmp_path, arguments):
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "new").mkdir()
    subprocess.run(["cmd", "/c", "mklink", "/J", str(pc.data), str(target)], check=True, capture_output=True)
    pc.use_fake(fake_agent, "one")
    pc.clipboard = KEY
    result = pc.run(arguments)
    assert result.returncode != 0 and "is a link" in result.stderr
    assert (target / "new").exists() and list(target.iterdir()) == [target / "new"]
    pc.data.rmdir()  # the link only


def test_data_folder_of_somebody_else(pc, fake_agent, user_sid):
    script = pc.package / "install-agent.ps1"
    script.write_text(script.read_text().replace(user_sid, "S-1-5-32-544"))  # now the user is an outsider
    pc.data.mkdir()
    (pc.data / "config.json").write_text(json.dumps({"apiKey": OLD_KEY}))
    pc.use_fake(fake_agent, "one")
    result = pc.run()
    assert result.returncode != 0
    assert squeeze("was not created by this installer") in squeeze(result.stderr)
    assert pc.calls == [] and not pc.app.exists()
