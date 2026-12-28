#Requires -Version 5.1
#Requires -RunAsAdministrator
<#
Installs, upgrades or removes the endpoint agent on a PC without Python. Run it from the package that
scripts\build-agent.ps1 created (next to app\ and ca.pem), in an elevated Windows PowerShell:

  powershell -ExecutionPolicy Bypass -File <package>\install-agent.ps1 [-ServerUrl <url>] [-Uninstall]

First put the agent key on the clipboard: scripts\copy-agent-key.ps1 on the PC with the collector.
An upgrade doesn't need it and keeps the installed key. The key is never printed.

If anything fails before the new agent has checked in, the previous installation is put back.
#>
param(
    [string]$ServerUrl = 'https://192.168.56.1:5001',
    [switch]$Uninstall
)
$ErrorActionPreference = 'Stop'

$name = 'EndpointAgent'
$app = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) $name
$data = Join-Path ([Environment]::GetFolderPath('CommonApplicationData')) $name
$exe = "$app\EndpointAgent.exe"
$config = "$data\config.json"
$log = "$data\agent.log"
$system = 'S-1-5-18'
$administrators = 'S-1-5-32-544'
$checkInSeconds = 60

function Invoke-Retry([scriptblock]$Action) {
    # Just after a program ran, a virus scan can still have its files open.
    for ($i = 1; ; $i++) {
        try { & $Action; return } catch { if ($i -ge 10) { throw } }
        Start-Sleep -Seconds 1
    }
}

function Remove-Folder([string]$Path) {
    Invoke-Retry { if (Test-Path -LiteralPath $Path) { Remove-Item -LiteralPath $Path -Recurse -Force } }
}

function Move-Folder([string]$Path, [string]$Destination) {
    Invoke-Retry { Move-Item -LiteralPath $Path -Destination $Destination }
}

function Assert-OwnDataFolder {
    if (-not (Test-Path -LiteralPath $data)) { return }
    # Every user can create folders in ProgramData, so don't trust one that somebody else made.
    if ((Get-Item -LiteralPath $data -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "$data is a link. Check where it leads, remove it and run this again."
    }
    $owner = (Get-Acl -LiteralPath $data).GetOwner([Security.Principal.SecurityIdentifier]).Value
    if ($owner -notin $system, $administrators) {
        throw "$data was not created by this installer (its owner is $owner). Check it, remove it and run this again."
    }
}

function Initialize-DataFolder {
    # Only SYSTEM and Administrators, nothing inherited. A new folder has this access from the start.
    $acl = New-Object Security.AccessControl.DirectorySecurity
    $acl.SetSecurityDescriptorSddlForm(
        "O:${administrators}D:PAI(A;OICI;FA;;;$system)(A;OICI;FA;;;$administrators)", 'Owner, Access')
    if (-not (Test-Path -LiteralPath $data)) { [IO.Directory]::CreateDirectory($data, $acl) | Out-Null }
    Assert-OwnDataFolder
    [IO.Directory]::SetAccessControl($data, $acl)
}

function Test-Key([string]$Value) { $Value -match '\A[A-Za-z0-9_-]{43}\z' }

function Get-ClipboardKey {
    try { $text = [string](Get-Clipboard -Raw) } catch { return }  # another program is using it
    $text = $text.Trim()
    if (-not (Test-Key $text)) { return }
    try { Set-Clipboard -Value $null }
    catch { Write-Warning 'The clipboard could not be cleared. Copy something else, so the key does not stay there.' }
    return $text
}

function Get-InstalledKey {
    # No parser message: it could quote the file's content.
    try { $value = [string](Get-Content -LiteralPath $config -Raw -Encoding UTF8 | ConvertFrom-Json).apiKey } catch { return }
    if (Test-Key $value) { return $value }
}

function Write-Config([string]$Path, [string]$Key, [string]$CaFile, [string]$LogFile) {
    $values = [ordered]@{ serverUrl = $ServerUrl; apiKey = $Key; caFile = $CaFile; intervalSeconds = 60 }
    if ($LogFile) { $values.logFile = $LogFile }
    [IO.File]::WriteAllText($Path, ($values | ConvertTo-Json))  # UTF-8 without a BOM
}

function Get-AgentTask { Get-ScheduledTask -TaskName $name -TaskPath '\' -ErrorAction SilentlyContinue }

function Get-AgentProcess { Get-Process -Name $name -ErrorAction SilentlyContinue | Where-Object Path -eq $exe }

function Stop-Agent {
    if (Get-AgentTask) { Stop-ScheduledTask -TaskName $name -TaskPath '\' }
    Get-AgentProcess | Stop-Process -Force
    for ($i = 0; Get-AgentProcess; $i++) {
        if ($i -ge 50) { throw 'The running agent could not be stopped.' }
        Start-Sleep -Milliseconds 200
    }
}

function Register-Agent {
    # The batteries matter: a VM on a laptop can see the laptop's battery.
    $task = @{
        TaskName    = $name
        TaskPath    = '\'
        Description = 'Sends health check-ins to the endpoint collector.'
        Action      = New-ScheduledTaskAction -Execute "`"$exe`"" -Argument "--config `"$config`""
        Trigger     = New-ScheduledTaskTrigger -AtStartup
        Principal   = New-ScheduledTaskPrincipal -UserId $system -LogonType ServiceAccount -RunLevel Highest
        Settings    = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew `
            -RestartCount 10 -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    }
    Register-ScheduledTask @task -Force | Out-Null
}

function Wait-CheckIn([string]$Since) {
    for ($i = 0; $i -lt $checkInSeconds; $i++) {
        Start-Sleep -Seconds 1
        # Lines start with the local time, like $Since, so an older check-in doesn't count.
        $lines = @(Get-Content -LiteralPath $log -Encoding UTF8 -ErrorAction SilentlyContinue |
            Where-Object { [string]::CompareOrdinal($_, $Since) -ge 0 })
        $accepted = $lines | Where-Object { $_ -like '*Check-in accepted.' } | Select-Object -First 1
        if ($accepted) { Write-Host $accepted; return }
    }
    $lines | Select-Object -Last 10 | Write-Host
    throw "The task was started, but no check-in was accepted within $checkInSeconds seconds."
}

function Uninstall-Agent {
    $task = Get-AgentTask
    Stop-Agent
    if ($task) { Unregister-ScheduledTask -TaskName $name -TaskPath '\' -Confirm:$false }
    foreach ($folder in $app, "$app.new", "$app.old", $data) { Remove-Folder $folder }
    Write-Host 'The endpoint agent, its settings, its key and its logs were removed from this PC.'
}

function Install-Agent {
    foreach ($item in 'app\EndpointAgent.exe', 'ca.pem') {
        if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot $item))) {
            throw "$item is missing next to this script. Copy the whole deploy\EndpointAgent folder."
        }
    }
    $key = Get-ClipboardKey
    if ($key) { Write-Host 'Took the agent key from the clipboard and cleared the clipboard.' }
    else {
        $key = Get-InstalledKey
        if (-not $key) {
            throw ('There is no agent key on the clipboard. On the PC with the collector, run ' +
                '"powershell -ExecutionPolicy Bypass -File scripts\copy-agent-key.ps1", then run this again.')
        }
        Write-Host 'No agent key on the clipboard. Keeping the installed one.'
    }

    $hadData = Test-Path -LiteralPath $data
    $hadTask = [bool](Get-AgentTask)
    $swapping = $false
    $done = $false
    Initialize-DataFolder
    try {
        # Test the new files next to the installed ones, which keep running meanwhile.
        foreach ($folder in "$app.new", "$data\new", "$data\old") { Remove-Folder $folder }
        Copy-Item -LiteralPath "$PSScriptRoot\app" -Destination "$app.new" -Recurse
        New-Item -ItemType Directory -Path "$data\new", "$data\old" | Out-Null
        Copy-Item -LiteralPath "$PSScriptRoot\ca.pem" -Destination "$data\new\ca.pem"
        Write-Config "$data\new\test.json" $key "$data\new\ca.pem"
        Write-Config "$data\new\config.json" $key "$data\ca.pem" $log
        Write-Host "Testing a check-in to ${ServerUrl}:"
        & { $ErrorActionPreference = 'Continue'; & "$app.new\EndpointAgent.exe" --config "$data\new\test.json" --once }
        if ($LASTEXITCODE -ne 0) { throw "The test check-in failed (exit code $LASTEXITCODE, see above)." }

        foreach ($file in 'ca.pem', 'config.json') {
            if (Test-Path -LiteralPath "$data\$file") { Copy-Item -LiteralPath "$data\$file" -Destination "$data\old" }
        }
        # An interrupted upgrade can leave only the old app: then that is the one to go back to.
        if (Test-Path -LiteralPath $app) { Remove-Folder "$app.old" }
        $swapping = $true
        Stop-Agent
        if (Test-Path -LiteralPath $app) { Move-Folder $app "$app.old" }
        Move-Folder "$app.new" $app
        foreach ($file in 'ca.pem', 'config.json') {
            Move-Item -LiteralPath "$data\new\$file" -Destination "$data\$file" -Force
        }
        Register-Agent
        $since = [DateTime]::Now.ToString('yyyy-MM-dd HH:mm:ss,fff', [Globalization.CultureInfo]::InvariantCulture)
        Start-ScheduledTask -TaskName $name -TaskPath '\'
        Write-Host 'Started the scheduled task. Waiting for its first check-in:'
        Wait-CheckIn $since
        $done = $true
    }
    finally {
        # Also runs after Ctrl+C, unlike catch.
        if ($swapping -and -not $done) { Restore-Agent $hadTask }
        Remove-Folder "$app.new"
        if ($done) { Remove-Folder "$app.old" }
        if ($done -or $hadData) { foreach ($folder in "$data\new", "$data\old") { Remove-Folder $folder } }
        elseif (Test-Path -LiteralPath $data) { Remove-Folder $data }
    }
    Write-Host "The endpoint agent is installed and running. Log: $log"
}

function Restore-Agent([bool]$HadTask) {
    Write-Host 'Going back to the state before this run.'
    Stop-Agent
    if (Test-Path -LiteralPath "$app.old") {
        Remove-Folder $app
        Move-Folder "$app.old" $app
    }
    elseif (-not (Test-Path -LiteralPath "$app.new")) { Remove-Folder $app }  # the new app was already in place
    foreach ($file in 'ca.pem', 'config.json') {
        if (Test-Path -LiteralPath "$data\old\$file") { Copy-Item -LiteralPath "$data\old\$file" -Destination "$data\$file" -Force }
        elseif (Test-Path -LiteralPath "$data\$file") { Remove-Item -LiteralPath "$data\$file" -Force }
    }
    if ($HadTask) { Start-ScheduledTask -TaskName $name -TaskPath '\' }
    elseif (Get-AgentTask) { Unregister-ScheduledTask -TaskName $name -TaskPath '\' -Confirm:$false }
}

if (-not [Environment]::Is64BitProcess) { throw 'Use the 64-bit Windows PowerShell.' }
Assert-OwnDataFolder
if ($Uninstall) { Uninstall-Agent } else { Install-Agent }
