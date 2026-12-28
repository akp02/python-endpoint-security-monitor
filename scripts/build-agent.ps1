<#
Builds deploy\EndpointAgent\, the folder to copy to a PC without Python: app\, install-agent.ps1 and ca.pem.

It needs the packages in requirements-dev.txt, certs\ca.pem (scripts\make_lab_cert.py) and the agent
key file (scripts\run-collector-dev.ps1). The key is only used to check that it is NOT in the package.
build\ and dist\ belong to V2 and aren't used.

  powershell -ExecutionPolicy Bypass -File scripts\build-agent.ps1
#>
param(
    [string]$DeployFolder = (Join-Path (Split-Path $PSScriptRoot -Parent) 'deploy'),
    [string]$CaFile = (Join-Path (Split-Path $PSScriptRoot -Parent) 'certs\ca.pem'),
    [string]$AgentKeyFile = (Join-Path (Split-Path $PSScriptRoot -Parent) 'collector-agent-key.private.json')
)
$ErrorActionPreference = 'Stop'

$root = Split-Path $PSScriptRoot -Parent
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw "$python not found. Create .venv first (see README.md)." }
if (-not (Test-Path -LiteralPath $CaFile)) { throw "$CaFile not found. Run scripts\make_lab_cert.py first." }
if (-not (Test-Path -LiteralPath $AgentKeyFile)) {
    throw "$AgentKeyFile not found. Run scripts\run-collector-dev.ps1 once to create it."
}

$package = Join-Path $DeployFolder 'EndpointAgent'
$work = Join-Path $DeployFolder 'work'
# The old package goes first, so a failed build can't be mistaken for a new one.
foreach ($folder in $package, $work) {
    if (Test-Path -LiteralPath $folder) { Remove-Item -LiteralPath $folder -Recurse -Force }
}
$staged = Join-Path $work 'EndpointAgent'
New-Item -ItemType Directory -Path $staged -Force | Out-Null

# One folder, not one file: a SYSTEM process must not unpack itself into a temp folder.
$arguments = @(
    '-m', 'PyInstaller', '--onedir', '--console', '--noupx', '--noconfirm', '--log-level', 'WARN',
    '--name', 'EndpointAgent', '--paths', $root,
    '--distpath', "$work\dist", '--workpath', "$work\build", '--specpath', $work
)
# Development packages that requests or urllib3 would use if they are there.
foreach ($module in 'cryptography', 'cffi', 'setuptools') { $arguments += '--exclude-module', $module }
& $python @arguments (Join-Path $root 'agent\__main__.py')
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed. Is requirements-dev.txt installed?' }

Move-Item -LiteralPath "$work\dist\EndpointAgent" -Destination "$staged\app"
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'install-agent.ps1') -Destination $staged
Copy-Item -LiteralPath $CaFile -Destination "$staged\ca.pem"

& $python (Join-Path $PSScriptRoot 'check_package.py') $staged $AgentKeyFile
if ($LASTEXITCODE -ne 0) {
    Remove-Item -LiteralPath $work -Recurse -Force
    throw 'The package was not created, because of the problems above.'
}
Move-Item -LiteralPath $staged -Destination $package
Remove-Item -LiteralPath $work -Recurse -Force
Write-Host "Created $package"
