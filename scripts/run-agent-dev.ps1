<#
Runs the V3 agent against the local Java app, or against the collector, with the development API key.

The key is read from dev.apiKey in the Java repo's git-ignored http-client.private.env.json (the
file its scripts\run-with-agent-key.ps1 uses). It is set for the agent process only, never printed.
Other EAM_AGENT_* variables, such as EAM_AGENT_SERVER_URL, are passed through.

-Collector uses the collector instead: the key that scripts\run-collector-dev.ps1 created,
https://192.168.56.1:5001 and certs\ca.pem.

  powershell -ExecutionPolicy Bypass -File scripts\run-agent-dev.ps1 [-Once] [-Collector] [-KeyFile <path>]
#>
param(
    [switch]$Once,
    [switch]$Collector,
    [string]$KeyFile
)
$ErrorActionPreference = 'Stop'

$root = Split-Path $PSScriptRoot -Parent
if (-not $KeyFile) {
    $KeyFile = if ($Collector) { Join-Path $root 'collector-agent-key.private.json' }
    else { Join-Path $HOME 'IdeaProjects\enterprise-asset-manager\http\http-client.private.env.json' }
}
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw "$python not found. Create .venv first (see README.md)." }
if (-not (Test-Path -LiteralPath $KeyFile)) { throw "Key file not found: $KeyFile" }

# No parser message: it could quote the file's content.
try { $key = [string](Get-Content -LiteralPath $KeyFile -Raw -Encoding UTF8 | ConvertFrom-Json).dev.apiKey }
catch { throw "$KeyFile is not valid JSON." }
if ([string]::IsNullOrEmpty($key)) { throw "$KeyFile has no dev.apiKey." }

$start = New-Object Diagnostics.ProcessStartInfo
$start.FileName = $python
$start.Arguments = '-m agent'
if ($Once) { $start.Arguments += ' --once' }
$start.WorkingDirectory = $root
$start.UseShellExecute = $false
$start.EnvironmentVariables['EAM_AGENT_API_KEY'] = $key
if ($Collector) {
    $start.EnvironmentVariables['EAM_AGENT_SERVER_URL'] = 'https://192.168.56.1:5001'
    $start.EnvironmentVariables['EAM_AGENT_CA_FILE'] = Join-Path $root 'certs\ca.pem'
}

$process = [Diagnostics.Process]::Start($start)
# Short waits, so PowerShell can react to Ctrl+C (which the agent receives too).
while (-not $process.WaitForExit(200)) { }
exit $process.ExitCode
