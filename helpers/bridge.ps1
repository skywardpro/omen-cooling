# Windows helper for omen_cooling.backends.windows: a long-lived process, JSON lines on stdin/stdout.
# It runs twice, so that a hung sensor library cannot hold up a fan command:
#   -Mode bios                     HP BIOS calls only
#   -Mode sensors                  LibreHardwareMonitorLib only, from the folder ..\lhm
# First line, once ready: {"id":0,"ok":true}, or {"id":0,"ok":false,"error":"..."} and the process ends.
# Every answer repeats the id of its request:
#   bios:    {"id":1,"op":"bios","cmd":131080,"type":39,"data":[1,0,0,0],"out":0}  -> {"id":1,"ok":true,"rc":0,"data":[...]}
#   sensors: {"id":1,"op":"sample"}  -> {"id":1,"ok":true,"temps":{"cpu.cpu_package":61.0,...},"extra":{"power.cpu.cpu_package":28.1,...}}
#   errors:  {"id":1,"ok":false,"error":"..."}
# {"op":"exit"} ends it. If the input ends without that, the program has died: the BIOS helper hands the fans back.
# It does the same after 120 s without a request: the program hangs, for example on a file that another one holds.
# Needs administrator rights: the HP BIOS WMI class and the CPU sensors are not readable otherwise.
# See docs/PROTOCOL.md for what the BIOS calls mean.
param([Parameter(Mandatory)][ValidateSet('bios', 'sensors')][string]$Mode)
$env:PSModulePath = "$PSHOME\Modules"   # first: nothing may be loaded from a folder a user can write to
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)

function Send-Json($obj) { [Console]::Out.WriteLine(($obj | ConvertTo-Json -Compress -Depth 6)); [Console]::Out.Flush() }

try {
    if ($Mode -eq 'sensors') {
        # --- LibreHardwareMonitorLib (CPU and GPU only) ---
        $lhm = Join-Path (Split-Path $PSScriptRoot) 'lhm'
        $loaded = @{}
        # These nine and nothing else; a dependency asked for by an older version number gets the one loaded here.
        [AppDomain]::CurrentDomain.add_AssemblyResolve({
            param($s, $e)
            $loaded[($e.Name -split ',')[0]]
        }.GetNewClosure())
        foreach ($n in 'System.Buffers', 'System.Numerics.Vectors', 'System.Runtime.CompilerServices.Unsafe', 'System.Memory',
                       'HidSharp', 'BlackSharp.Core', 'RAMSPDToolkit-NDD', 'DiskInfoToolkit', 'LibreHardwareMonitorLib') {
            $dll = Join-Path $lhm "$n.dll"
            if (-not (Test-Path -LiteralPath $dll)) { throw "$n.dll not found in $lhm (tools\install.ps1 puts it there)" }
            $loaded[$n] = [Reflection.Assembly]::LoadFrom($dll)
        }
        $pc = New-Object LibreHardwareMonitor.Hardware.Computer
        $pc.IsCpuEnabled = $true
        $pc.IsGpuEnabled = $true
        $pc.Open()
    } else {
        # --- HP WMI interface (root\wmi, class hpqBIntM) ---
        try {
            $dataInClass = Get-CimClass -Namespace root\wmi -ClassName hpqBDataIn
            $biosMethods = Get-CimInstance -Namespace root\wmi -ClassName hpqBIntM
        } catch { throw "HP BIOS WMI interface: $($_.Exception.Message) (run as administrator?)" }
        if (-not $biosMethods) { throw 'HP BIOS WMI class hpqBIntM not found (not a supported HP system?)' }
    }
} catch {
    Send-Json @{ id = 0; ok = $false; error = $_.Exception.Message }
    exit 1
}

function Get-Key([string]$text) { ($text.ToLowerInvariant() -creplace '[^a-z0-9]+', '_').Trim('_') }

# Temperatures, and power draw and load: what to look at when the machine shuts down under load.
function Get-Sample {
    $temps = [ordered]@{}
    $extra = [ordered]@{}
    $walk = {
        param($hw)
        $hw.Update()
        $device = $hw.HardwareType.ToString().ToLowerInvariant()
        foreach ($s in $hw.Sensors) {
            if ($null -eq $s.Value) { continue }
            $type = $s.SensorType.ToString()
            if ($type -notin 'Temperature', 'Power', 'Load') { continue }
            $name = Get-Key $s.Name
            $value = [math]::Round([double]$s.Value, 1)
            if ($type -eq 'Temperature') {
                # Per-core temperatures and "distance to TjMax" only bloat the log; the package/max/average say enough.
                if ($name -cnotmatch 'distance_to_tjmax$|^[pe]_core_\d+$|^core_\d+$') { $temps["$device.$name"] = $value }
            } elseif ($type -eq 'Power') {
                if ($value -le 400) { $extra["power.$device.$name"] = $value }   # above: a glitch of the library (590 W seen)
            } elseif ($name -cmatch '^(cpu_total|gpu_core|gpu_memory_controller)$') { $extra["load.$device.$name"] = $value }
        }
        foreach ($sub in $hw.SubHardware) { & $walk $sub }
    }
    foreach ($hw in $pc.Hardware) { & $walk $hw }
    @{ ok = $true; temps = $temps; extra = $extra }
}

# Every BIOS request this program needs, in full: command|type|input|size of the answer. Nothing else is sent.
function Test-Allowed($req) {
    foreach ($n in @($req.data)) { if ($n -isnot [int]) { return $false } }   # the text "1,0" would pass as two numbers
    $speed = '(1[5-9]|[2-5][0-9]|60)'
    $text = '{0}|{1}|{2}|{3}' -f $req.cmd, $req.type, ($req.data -join ','), $req.out
    $text -cmatch ('^131080\|(' + ((
        '16\|0,0,0,0\|4',                              # 0x10 fan count
        '35\|1,0,0,0\|4',                              # 0x23 a BIOS temperature
        '45\|0,0,0,0\|128',                            # 0x2D fan speeds
        '39\|[01],0,0,0\|0',                           # 0x27 full speed on, off
        "46\|(255,255|$speed,$speed),0,0\|0",          # 0x2E speeds cleared, or 1500-6000 RPM
        '26\|255,48,0,0\|0') -join '|') + ')\z')       # 0x1A mode Default
}

function Invoke-Bios($req) {
    # Sent as a true byte[]: an if-expression assigned to a variable would unroll it into object[]. Windows accepts that
    # too; whether the firmware then ignores the command was not isolated (docs/PROTOCOL.md).
    [byte[]]$data = $null
    if ($null -ne $req.data) { $data = [byte[]]@($req.data) }
    $props = @{ Sign = [byte[]](0x53, 0x45, 0x43, 0x55); Command = [uint32]$req.cmd; CommandType = [uint32]$req.type
                Size = [uint32]$(if ($null -ne $data) { $data.Length } else { 0 }) }
    if ($null -ne $data -and $data.Length -gt 0) { $props.hpqBData = $data }
    $in = New-CimInstance -CimClass $dataInClass -ClientOnly -Property $props
    $outSize = [int]$req.out   # one of 0, 4, 128, 1024, 4096: selects the method hpqBIOSInt<size>
    $r = Invoke-CimMethod -InputObject $biosMethods -MethodName "hpqBIOSInt$outSize" -Arguments @{ InData = $in }
    $o = $r.OutData
    @{ ok = $true; rc = [int]$o.rwReturnCode; data = $(if ($outSize -gt 0) { @($o.Data) } else { @() }) }
}

function Restore-Fans {
    # The same as set_fan_max(False) in windows.py. Three attempts: nobody may come after this one. True: it worked.
    foreach ($attempt in 1..3) {
        try {
            foreach ($r in @{ type = 16; data = 0, 0, 0, 0; out = 4 }, @{ type = 39; data = 0, 0, 0, 0; out = 0 },
                           @{ type = 46; data = 255, 255, 0, 0; out = 0 }) {
                $r.cmd = 131080
                if ((Invoke-Bios $r).rc -ne 0) { throw 'refused' }
            }
            return $true
        } catch { }
    }
    $false
}

# The running program asks for the fan speeds every 15 s or so, and selftest waits 60 s at most, so $silence is no normal
# pause. The waiting read is kept over it: no line is lost, and the next request is answered as always. The program then
# repeats its speed by itself, because its last command is older than resend_s (60 s at most).
function Start-Loop($reader, [int]$silence = 120000) {
    $commanded = $false   # this process has changed something about the fans
    $asked = $false       # to exit
    try {
        while ($true) {
            $next = $reader.ReadLineAsync()
            while (-not $next.Wait($silence)) { if ($commanded) { $commanded = -not (Restore-Fans) } }
            $line = $next.Result
            if ($null -eq $line) { return }
            $req = $null
            try {
                $req = $line | ConvertFrom-Json
                if ($req.op -eq 'exit') { $asked = $true; return }
                if ($Mode -eq 'bios' -and $req.op -eq 'bios') {
                    if (-not (Test-Allowed $req)) { throw 'this BIOS request is not on the list of allowed ones' }
                    if ($req.type -in 39, 46, 26) { $commanded = $true }
                    $reply = Invoke-Bios $req
                }
                elseif ($Mode -eq 'sensors' -and $req.op -eq 'sample') { $reply = Get-Sample }
                else { throw "unknown op in mode ${Mode}: $($req.op)" }
            } catch {
                $reply = @{ ok = $false; error = $_.Exception.Message }
            }
            $reply.id = $req.id
            Send-Json $reply   # fails when the program is gone; then the loop ends here
        }
    } finally {
        if ($commanded -and -not $asked) { [void](Restore-Fans) }
    }
}

Send-Json @{ id = 0; ok = $true }
# Not [Console]::In: its ReadLineAsync waits like ReadLine.
Start-Loop (New-Object IO.StreamReader ([Console]::OpenStandardInput()), (New-Object Text.UTF8Encoding $false))
