# Installs Omen-Cooling into C:\Program Files\OmenCooling and starts it at every logon. Run from an elevated PowerShell:
#   powershell -ExecutionPolicy Bypass -File tools\install.ps1
# Run it again to update the program or its Python. Your settings and logs stay.
#
# Why a copy: the program runs with administrator rights, so nothing it loads may be changeable by an ordinary account.
# Folders below Program Files are; therefore the program, its own copy of Python and the sensor library all live there.
#Requires -RunAsAdministrator
param(
    [string]$Python,   # a python.exe, 3.11 or newer, to copy; default: the newest one installed, else the one `python` starts
    [string]$LhmZip,   # LibreHardwareMonitor.zip 0.9.6 if it is already downloaded
    [switch]$NoStart   # do not start the program at the end
)
$env:PSModulePath = "$PSHOME\Modules"   # first: nothing may be loaded from a folder a user can write to
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # the progress bar makes the download many times slower

$LhmUrl = 'https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/download/v0.9.6/LibreHardwareMonitor.zip'
$LhmHash = '086D9F1B5A99E643EDC2CFAAAC16051685B551E4C5AC0B32A57C58C0E529C001'
$LhmDlls = 'LibreHardwareMonitorLib', 'HidSharp', 'BlackSharp.Core', 'DiskInfoToolkit', 'RAMSPDToolkit-NDD', 'System.Buffers',
           'System.Memory', 'System.Numerics.Vectors', 'System.Runtime.CompilerServices.Unsafe'
$Task, $WindowTask = 'OmenCooling', 'OmenCooling window'

$system = [Environment]::SystemDirectory
$target = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'OmenCooling'
$new = "$target.new"
$aside = "$target.old"
$source = Split-Path $PSScriptRoot
if ("$source\" -like "$target\*") { throw "Run the installer from the downloaded folder, not from $target." }

function Test-OpenToAll([string]$folder) {
    # May every account write here? Everyone, Authenticated Users, Interactive, Users; by number, the names are translated.
    # Rules for new files only count too. A folder whose rights cannot be read is an error, not a "no".
    $everyone = 'S-1-1-0', 'S-1-5-11', 'S-1-5-4', 'S-1-5-32-545'
    # write, append, attributes (2), delete (2), permissions, owner, and the generic forms of write and all
    $write = 0x2 -bor 0x4 -bor 0x10 -bor 0x40 -bor 0x100 -bor 0x10000 -bor 0x40000 -bor 0x80000 -bor 0x10000000 -bor 0x40000000
    $acl = Get-Acl -LiteralPath $folder -ErrorAction Stop
    if ($acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -in $everyone) { return $true }
    foreach ($rule in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        if ("$($rule.AccessControlType)" -eq 'Allow' -and $rule.IdentityReference.Value -in $everyone -and ([int]$rule.FileSystemRights -band $write)) { return $true }
    }
    $false
}
function Assert-Private([string]$folder) {
    if (Test-OpenToAll $folder) { throw "$folder can be changed by every account on this computer. Move it into your user folder, or install Python for your account, and try again." }
}
Assert-Private $source   # what lies there is copied and then runs with administrator rights

# --- Python -----------------------------------------------------------------------------------------------------------
function Get-PythonInfo([string]$exe) {
    # Base64, because the console may not be able to show the letters of the path. No answer means: not a usable Python.
    $code = "import sys,base64;print(base64.b64encode(sys.base_prefix.encode('utf-8')).decode(),sys.version_info[0],sys.version_info[1],sys.maxsize)"
    $ErrorActionPreference = 'Continue'
    try { $answer = & $exe -I -c $code 2>$null } catch { return }
    if ($LASTEXITCODE -ne 0 -or "$answer" -notmatch '^(\S+) (\d+) (\d+) (\d+)$') { return }
    @{ Folder = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($Matches[1])).Replace('/', '\')
       Major = [int]$Matches[2]; Minor = [int]$Matches[3]; Is64 = ([decimal]$Matches[4] -gt 4294967296) }
}
function Find-Python {
    # From the registry and not from `py -3`, which would start a Python nobody has checked yet.
    $keys = foreach ($root in 'HKCU:', 'HKLM:') { Get-ChildItem "$root\SOFTWARE\Python\PythonCore" -ErrorAction SilentlyContinue }
    foreach ($key in $keys | Where-Object PSChildName -match '^3\.\d+$' | Sort-Object { [version]$_.PSChildName } -Descending) {
        $folder = (Get-ItemProperty -LiteralPath "$($key.PSPath)\InstallPath" -ErrorAction SilentlyContinue).'(default)'
        if ($folder -and (Test-Path -LiteralPath "$folder\python.exe")) { return Join-Path $folder 'python.exe' }
    }
    'python.exe'
}
$found = $null
$exe = if ($Python) { $Python } else { Find-Python }
$exe = (Get-Command $exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
if ($exe) {
    Assert-Private (Split-Path $exe)   # before it is started
    # A virtual environment starts the Python named in this file: take that one.
    $venv = "$(Split-Path $exe)\pyvenv.cfg", "$(Split-Path (Split-Path $exe))\pyvenv.cfg" | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    if ($venv -and [IO.File]::ReadAllText($venv) -match '(?m)^home\s*=\s*(.+?)\s*$') {
        $exe = Join-Path $Matches[1] 'python.exe'
        Assert-Private $Matches[1]
    }
    $found = Get-PythonInfo $exe
}
$help = 'Install Python 3.11 or newer from python.org, or pass -Python <path to python.exe>.'
if (-not $found) { throw "No usable Python found. $help" }
$from = $found.Folder
if ($from -like '*\WindowsApps\*') { throw "The Python from the Microsoft Store cannot be copied. $help" }
if ($found.Major -ne 3 -or $found.Minor -lt 11 -or -not $found.Is64) { throw "$from is not a 64-bit Python 3.11 or newer. $help" }
if (Test-Path -LiteralPath "$from\conda-meta") { throw "$from is an Anaconda or Miniconda Python, with many GB of packages. $help" }
Assert-Private $from
foreach ($f in 'python.exe', 'pythonw.exe', 'Lib\os.py', 'Lib\tkinter', 'DLLs') {
    if (-not (Test-Path -LiteralPath (Join-Path $from $f))) { throw "$from has no $f. $help" }
}

# --- Build the new version beside the old one: a failure up to here changes nothing ---------------------------------------
function Copy-Folder([string]$a, [string]$b, [string[]]$without) {
    # A copy, never a move: a moved file would keep the rights of its old folder. /XJ: do not follow links.
    & "$system\robocopy.exe" $a $b /E /XJ /R:2 /W:1 /NFL /NDL /NJH /NJS /NP /XD $without | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Copying $a failed (robocopy code $LASTEXITCODE)." }
}
function Move-Folder([string]$a, [string]$b) {
    # A rename: it happens completely or not at all. An open file or a virus scanner may block it for a moment.
    for ($i = 1; ; $i++) {
        try { [IO.Directory]::Move($a, $b); return } catch { if ($i -ge 10) { throw "Cannot rename $a to ${b}: $($_.Exception.InnerException.Message)" }; Start-Sleep 1 }
    }
}
if (Test-Path -LiteralPath $aside) {   # an earlier installation was cut off, for example by a power cut: save its logs first
    if (-not (Test-Path -LiteralPath $target)) { Move-Folder $aside $target }
    else {
        if (Test-Path -LiteralPath "$aside\logs") {
            [void](New-Item -ItemType Directory -Force "$target\logs")
            foreach ($file in Get-ChildItem -LiteralPath "$aside\logs" -Force) {
                $name = $file.Name
                if (Test-Path -LiteralPath "$target\logs\$name") { $name = "$($file.BaseName)-saved-$(Get-Date -Format yyyyMMddHHmmss)$($file.Extension)" }
                Move-Item -LiteralPath $file.FullName "$target\logs\$name"
            }
        }
        Remove-Item -LiteralPath $aside -Recurse -Force
    }
}
if (Test-Path -LiteralPath $new) { Remove-Item -LiteralPath $new -Recurse -Force }
[void](New-Item -ItemType Directory $new)
try {
    foreach ($d in 'omen_cooling', 'helpers', 'docs') { Copy-Folder (Join-Path $source $d) (Join-Path $new $d) '__pycache__' }
    [void](New-Item -ItemType Directory "$new\tools", "$new\lhm")
    Copy-Item -LiteralPath "$source\tools\uninstall.ps1" "$new\tools"
    foreach ($f in 'omen-cooling.cmd', 'config.example.json', 'LICENSE', 'README.md', 'CONTRIBUTING.md', 'SECURITY.md', 'CHANGELOG.md') { Copy-Item -LiteralPath (Join-Path $source $f) $new }

    "Copying Python $($found.Major).$($found.Minor) from $from ..."
    Copy-Folder $from "$new\python" ('site-packages', 'test', 'Doc', 'Tools', 'include', 'libs', 'Scripts', '__pycache__', 'idlelib', 'ensurepip')
    Remove-Item "$new\python\*._pth", "$new\python\pyvenv.cfg" -ErrorAction SilentlyContinue
    # This file makes Python ignore PYTHONPATH, PYTHONHOME, the registry and per-user packages.
    [IO.File]::WriteAllLines("$new\python\python$($found.Major)$($found.Minor)._pth", [string[]]('Lib', 'DLLs', '..'))

    $zip = "$new\lhm.zip"
    if ($LhmZip) { Copy-Item -LiteralPath $LhmZip $zip }
    else {
        'Downloading LibreHardwareMonitor 0.9.6 ...'
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -UseBasicParsing $LhmUrl -OutFile $zip
    }
    # Checked here, where nobody else can replace it between the check and the use.
    if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $LhmHash) { throw 'LibreHardwareMonitor.zip is not the expected file (SHA-256 differs).' }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::OpenRead($zip)
    try {
        foreach ($n in $LhmDlls) { [IO.Compression.ZipFileExtensions]::ExtractToFile($archive.GetEntry("$n.dll"), "$new\lhm\$n.dll") }
    } finally { $archive.Dispose() }
    Remove-Item -LiteralPath $zip

    & "$new\python\python.exe" -c "import sys, tkinter, ctypes, omen_cooling.cli; sys.exit(not sys.flags.isolated)"
    if ($LASTEXITCODE -ne 0) { throw 'The copied Python does not run the program.' }
} catch {
    Remove-Item -LiteralPath $new -Recurse -Force -ErrorAction SilentlyContinue
    "Nothing was changed."
    throw
}

# --- Tasks and folders ----------------------------------------------------------------------------------------------------
# The task commands get -ErrorAction Stop by name: they do not see $ErrorActionPreference of a script started as .\install.ps1.
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$scheduler = [Activator]::CreateInstance([Type]::GetTypeFromCLSID('0F87369F-A4E5-4CFC-BD3E-73E6154572DD'))   # Schedule.Service
$scheduler.Connect()
$config = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'OmenCooling\config.json'
function Register-OurTask([string]$name, [string]$command, [string]$level, $trigger) {
    $action = New-ScheduledTaskAction -Execute "$target\python\pythonw.exe" -Argument "-m omen_cooling --config `"$config`" $command" -WorkingDirectory $target
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel $level
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
    $all = @{ TaskName = $name; Action = $action; Principal = $principal; Settings = $settings; Force = $true; ErrorAction = 'Stop' }
    if ($trigger) {
        $settings.StartWhenAvailable = $true
        $settings.RestartCount = 999
        $settings.RestartInterval = 'PT1M'
        $settings.Priority = 4   # normal; the default 7 would make the fans wait behind the load that heats the laptop
        $all.Trigger = $trigger
    }
    # Every account may create a task, also one with our name. -Force may keep its owner, who could then change the rights.
    if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
        $owner = ([Security.AccessControl.RawSecurityDescriptor]$scheduler.GetFolder('\').GetTask($name).GetSecurityDescriptor(1)).Owner.Value
        if ($owner -notin 'S-1-5-32-544', 'S-1-5-18') { Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction Stop }
    }
    [void](Register-ScheduledTask @all)
    # Administrators and SYSTEM: everything. The user: read, and start the window; not the program with administrator rights.
    $rights = if ($trigger) { 'FR' } else { 'FRFX' }
    $scheduler.GetFolder('\').GetTask($name).SetSecurityDescriptor("O:BAG:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)(A;;$rights;;;$sid)", 0)
}
function Get-OwnProcesses {
    # The helpers are powershell.exe with our script. They end by themselves and may hand the fans back while doing so.
    Get-CimInstance Win32_Process | Where-Object { "$($_.ExecutablePath)" -like "$target\*" -or "$($_.CommandLine)" -like "*$target\helpers\*" }
}

# --- Swap: the old version is set aside in one step and stays complete until the new one is in place ------------------------
$before = @{}         # the tasks as they were
$registering = $false
$running = $false
$fresh = -not (Test-Path -LiteralPath $target)
try {
    foreach ($t in $Task, $WindowTask) {
        $present = Get-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue
        if ($present) { $before[$t] = Export-ScheduledTask -TaskName $t -ErrorAction Stop }
        if ($t -eq $Task) { $running = "$($present.State)" -eq 'Running' }
    }
    foreach ($t in $Task, $WindowTask) { Stop-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue }
    for ($i = 0; $i -lt 20 -and (Get-OwnProcesses); $i++) { Start-Sleep -Milliseconds 500 }
    Get-OwnProcesses | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

    if (-not $fresh) { Move-Folder $target $aside }
    Move-Folder $new $target
    if (Test-Path -LiteralPath "$aside\logs") { Move-Folder "$aside\logs" "$target\logs" }
    else { [void](New-Item -ItemType Directory "$target\logs") }

    $registering = $true
    Register-OurTask $Task 'run' 'Highest' (New-ScheduledTaskTrigger -AtLogOn -User $user)
    Register-OurTask $WindowTask 'curve' 'Limited'
} catch {
    $problem = $_
    try {
        if (Test-Path -LiteralPath $aside) {
            if (Test-Path -LiteralPath $target) {
                if ((Test-Path -LiteralPath "$target\logs") -and -not (Test-Path -LiteralPath "$aside\logs")) { Move-Folder "$target\logs" "$aside\logs" }
                Move-Folder $target $new
            }
            Move-Folder $aside $target
        } elseif ($fresh -and (Test-Path -LiteralPath $target)) { Move-Folder $target $new }
        if ($registering) {
            foreach ($t in $Task, $WindowTask) {
                if ($before[$t]) { [void](Register-ScheduledTask -TaskName $t -Xml $before[$t] -Force -ErrorAction Stop) }
                else { Unregister-ScheduledTask -TaskName $t -Confirm:$false -ErrorAction SilentlyContinue }
            }
        }
        Remove-Item -LiteralPath $new -Recurse -Force -ErrorAction SilentlyContinue
        Write-Host 'The installation failed. Everything is as it was before. If a file is in use, close programs that use the folder and try again.'
    } catch {
        Write-Host "The installation failed and going back failed too: $_" -ForegroundColor Red
        Write-Host "Your logs are in $target\logs or $aside\logs. Restart the laptop and run the installer again." -ForegroundColor Red
    }
    if ($running) {   # whatever happened above: a laptop with a program that runs is better off
        try { Start-ScheduledTask -TaskName $Task -ErrorAction Stop; Write-Host 'The program that was running is started again.' }
        catch { Write-Host "The program is stopped and could not be started: $_" -ForegroundColor Red }
    }
    throw $problem
}

$state = ' (not started)'
if (-not $NoStart) {
    try { Start-ScheduledTask -TaskName $Task -ErrorAction Stop; $state = ' and running' }
    catch { Write-Host "WARNING: the program could not be started now: $_ It starts at the next logon." -ForegroundColor Red }
}
try { if (Test-Path -LiteralPath $aside) { Remove-Item -LiteralPath $aside -Recurse -Force } }
catch { "The old version could not be deleted completely: $aside. The next installation does it." }

@"

Omen-Cooling is installed$state.
  Program and logs:  $target
  Settings:          $config (written when you save them in the window)
  Starts at logon of: $user
  Check the fans:    stop the task, then "$target\omen-cooling.cmd" selftest, both in an elevated prompt
  Remove:            powershell -ExecutionPolicy Bypass -File "$target\tools\uninstall.ps1"
Python in this folder is a copy: run the installer again after a Python update.
"@
if (-not (Test-Path 'HKLM:\SYSTEM\CurrentControlSet\Services\PawnIO')) {
    'NOTE: the PawnIO driver is not installed. CPU temperatures need it, and without them the fans run at full speed: https://pawnio.eu'
}
