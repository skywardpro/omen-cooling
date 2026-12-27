# Hands the fans back to the BIOS and removes Omen-Cooling. Logs and settings stay. Run from an elevated PowerShell.
#Requires -RunAsAdministrator
$env:PSModulePath = "$PSHOME\Modules"   # first: nothing may be loaded from a folder a user can write to
$ErrorActionPreference = 'Stop'
$target = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'OmenCooling'
$tasks = 'OmenCooling', 'OmenCooling window'
# A folder in use cannot be removed, and Set-Location alone does not change the one this process holds.
Set-Location ([Environment]::SystemDirectory)
[Environment]::CurrentDirectory = [Environment]::SystemDirectory

foreach ($t in $tasks) { Stop-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue }
function Get-OwnProcesses {
    Get-CimInstance Win32_Process | Where-Object { "$($_.ExecutablePath)" -like "$target\*" -or "$($_.CommandLine)" -like "*$target\helpers\*" }
}
for ($i = 0; $i -lt 20 -and (Get-OwnProcesses); $i++) { Start-Sleep -Milliseconds 500 }
Get-OwnProcesses | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

# The program was stopped from outside, so it may not have handed the fans back itself.
$python = "$target\python\python.exe"
if (Test-Path -LiteralPath $python) {
    $code = 1
    try { & $python -m omen_cooling fan auto; $code = $LASTEXITCODE } catch { "$_" }
    if ($code -ne 0) {
        Write-Host 'WARNING: the fans could not be handed back to the BIOS. If they stay loud or quiet, restart the laptop.' -ForegroundColor Red
    }
}

foreach ($t in $tasks) {   # -ErrorAction by name: these commands do not see $ErrorActionPreference of a script started as .\uninstall.ps1
    if (Get-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue) { Unregister-ScheduledTask -TaskName $t -Confirm:$false -ErrorAction Stop }
}
$folders = $target, "$target.new", "$target.old" | Where-Object { Test-Path -LiteralPath $_ }   # the last two: an installation cut off
foreach ($folder in $folders) {
    for ($i = 1; ; $i++) {   # Windows may hold the files of an ended process for a moment
        try { Get-ChildItem -LiteralPath $folder -Force | Where-Object Name -ne 'logs' | Remove-Item -Recurse -Force; break }
        catch { if ($i -ge 10) { throw }; Start-Sleep 1 }
    }
}
$config = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'OmenCooling'
"Omen-Cooling is removed. Kept, delete them if you do not need them:"
foreach ($folder in $folders) {
    if (Test-Path -LiteralPath "$folder\logs") { "  logs:     $folder\logs" } else { Remove-Item -LiteralPath $folder }
}
"  settings: $config"
exit 0
