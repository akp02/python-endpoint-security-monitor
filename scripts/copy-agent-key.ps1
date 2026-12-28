<#
Puts key A (agents -> collector) on the clipboard, for install-agent.ps1 on the VM. Never prints it.

The key is marked so that Windows keeps it out of the clipboard history and the cloud clipboard.

  powershell -ExecutionPolicy Bypass -File scripts\copy-agent-key.ps1 [-AgentKeyFile <path>]
#>
param(
    [string]$AgentKeyFile = (Join-Path (Split-Path $PSScriptRoot -Parent) 'collector-agent-key.private.json')
)
$ErrorActionPreference = 'Stop'

if (-not (Test-Path -LiteralPath $AgentKeyFile)) {
    throw "$AgentKeyFile not found. Run scripts\run-collector-dev.ps1 once to create it."
}
# No parser message: it could quote the file's content.
try { $key = [string](Get-Content -LiteralPath $AgentKeyFile -Raw -Encoding UTF8 | ConvertFrom-Json).dev.apiKey }
catch { throw "$AgentKeyFile is not valid JSON." }
# The format run-collector-dev.ps1 creates. install-agent.ps1 accepts nothing else.
if ($key -notmatch '\A[A-Za-z0-9_-]{43}\z') { throw "$AgentKeyFile has no agent key in the expected format." }

Add-Type -AssemblyName System.Windows.Forms
$data = New-Object Windows.Forms.DataObject
$data.SetText($key)
foreach ($format in 'CanIncludeInClipboardHistory', 'CanUploadToCloudClipboard') {
    $data.SetData($format, (New-Object IO.MemoryStream (, [BitConverter]::GetBytes([int]0))))
}
[Windows.Forms.Clipboard]::SetDataObject($data, $true, 10, 100)  # stays after this script ends

Write-Host 'The agent key is on the clipboard. Now run install-agent.ps1 on the VM.'
Write-Host 'Afterwards copy something else on this PC, so the key does not stay on its clipboard.'
