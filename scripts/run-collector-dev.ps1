<#
Runs the V3 collector between the agents and the local Java app, with the development keys.

Key A (agents -> collector) is created on first use in collector-agent-key.private.json (git-ignored,
readable only by the current user). The collector only gets its SHA-256.
Key B (collector -> Java) is dev.apiKey in the Java repo's git-ignored http-client.private.env.json.
Both are set for the collector process only and never printed. Other EAM_COLLECTOR_* variables are
passed through. Create the certificates first with scripts\make_lab_cert.py.

  powershell -ExecutionPolicy Bypass -File scripts\run-collector-dev.ps1 [-KeyFile <path>] [-AgentKeyFile <path>]
#>
param(
    [string]$KeyFile = (Join-Path $HOME 'IdeaProjects\enterprise-asset-manager\http\http-client.private.env.json'),
    [string]$AgentKeyFile = (Join-Path (Split-Path $PSScriptRoot -Parent) 'collector-agent-key.private.json')
)
$ErrorActionPreference = 'Stop'

function Read-DevKey([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { throw "Key file not found: $Path" }
    # No parser message: it could quote the file's content.
    try { $value = [string](Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json).dev.apiKey }
    catch { throw "$Path is not valid JSON." }
    if ([string]::IsNullOrEmpty($value)) { throw "$Path has no dev.apiKey." }
    return $value
}

function New-DevKeyFile([string]$Path) {
    $bytes = New-Object byte[] 32
    $random = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $random.GetBytes($bytes) } finally { $random.Dispose() }
    $value = [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
    # Set the access before the key is in the file.
    New-Item -ItemType File -Path $Path | Out-Null
    try {
        $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        & "$env:SystemRoot\System32\icacls.exe" $Path /inheritance:r /grant:r "*${sid}:(F)" | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Could not restrict the access to $Path" }
        # WriteAllText writes UTF-8 without a BOM.
        $file = (Get-Item -LiteralPath $Path).FullName
        [IO.File]::WriteAllText($file, (@{ dev = @{ apiKey = $value } } | ConvertTo-Json))
    }
    catch { Remove-Item -LiteralPath $Path -Force; throw }
    Write-Host "Created a new agent key in $Path"
}

$root = Split-Path $PSScriptRoot -Parent
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw "$python not found. Create .venv first (see README.md)." }

$javaKey = Read-DevKey $KeyFile
if (-not (Test-Path -LiteralPath $AgentKeyFile)) { New-DevKeyFile $AgentKeyFile }
$sha = [Security.Cryptography.SHA256]::Create()
try { $digest = $sha.ComputeHash([Text.Encoding]::UTF8.GetBytes((Read-DevKey $AgentKeyFile))) }
finally { $sha.Dispose() }

$start = New-Object Diagnostics.ProcessStartInfo
$start.FileName = $python
$start.Arguments = '-m collector'
$start.WorkingDirectory = $root
$start.UseShellExecute = $false
$start.EnvironmentVariables['EAM_COLLECTOR_AGENT_KEY_SHA256'] = [BitConverter]::ToString($digest).Replace('-', '')
$start.EnvironmentVariables['EAM_COLLECTOR_JAVA_API_KEY'] = $javaKey

$process = [Diagnostics.Process]::Start($start)
# Short waits, so PowerShell can react to Ctrl+C (which the collector receives too).
while (-not $process.WaitForExit(200)) { }
exit $process.ExitCode
