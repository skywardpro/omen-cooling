import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Takes the functions out of the real bridge.ps1 without running it, and replaces the one that talks to the BIOS.
SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$errors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile('%(root)s\helpers\bridge.ps1', [ref]$null, [ref]$errors)
foreach ($f in $ast.FindAll({ $args[0] -is [Management.Automation.Language.FunctionDefinitionAst] }, $false)) {
    Invoke-Expression $f.Extent.Text
}
$result = [ordered]@{ allowed = @(); loops = @(); parse = @() }
foreach ($line in [IO.File]::ReadAllLines('%(dir)s\requests.txt')) { $result.allowed += [bool](Test-Allowed ($line | ConvertFrom-Json)) }

$Mode = 'bios'
function Invoke-Bios($r) {
    [void]$sent.Add("$($r.type):$($r.data[0])")
    if ($script:fail-- -gt 0) { throw 'no answer' }
    @{ ok = $true; rc = 0; data = $null }
}
$cases = [IO.File]::ReadAllText('%(dir)s\loops.json') | ConvertFrom-Json
foreach ($case in $cases) {
    $sent = New-Object Collections.ArrayList
    $answers = New-Object Collections.ArrayList
    $script:fail = $case.fail
    function Send-Json($o) { if ($case.deaf) { throw 'the pipe is closed' }; [void]$answers.Add($o.ok) }
    try { Start-Loop (New-Object IO.StringReader ($case.lines -join "`n")) } catch { }
    $result.loops += @{ sent = ($sent -join ' '); answers = ($answers -join ' ') }
}
foreach ($file in Get-ChildItem '%(root)s' -Recurse -Filter *.ps1) {
    [void][Management.Automation.Language.Parser]::ParseFile($file.FullName, [ref]$null, [ref]$errors)
    foreach ($e in $errors) { $result.parse += "$($file.Name): $e" }
}
[Console]::Out.WriteLine(($result | ConvertTo-Json -Compress -Depth 5))
"""


def request(kind, data, out=0, cmd=0x20008):
    return json.dumps({"id": 1, "op": "bios", "cmd": cmd, "type": kind, "data": data, "out": out})


ALLOWED = [request(0x10, [0, 0, 0, 0], 4), request(0x23, [1, 0, 0, 0], 4), request(0x2D, [0, 0, 0, 0], 128),
           request(0x27, [0, 0, 0, 0]), request(0x27, [1, 0, 0, 0]), request(0x2E, [255, 255, 0, 0]),
           request(0x2E, [15, 15, 0, 0]), request(0x2E, [60, 60, 0, 0]), request(0x2E, [44, 44, 0, 0]),
           request(0x1A, [255, 48, 0, 0])]
FORBIDDEN = [request(0x27, [2, 0, 0, 0]), request(0x27, [1, 0, 0]), request(0x27, [1, 0, 0, 1]), request(0x27, None),
             request(0x27, [1, 0, 0, 0], 4), request(0x27, [1, 0, 0, 0], cmd=0x20009), request(0x27, [1.5, 0, 0, 0]),
             request(0x2E, [14, 14, 0, 0]), request(0x2E, [61, 61, 0, 0]), request(0x2E, [0, 0, 0, 0]),
             request(0x2E, [255, 40, 0, 0]), request(0x2E, [40, 255, 0, 0]), request(0x2E, [44, 44, 0, 0, 0]),
             request(0x2E, [144, 44, 0, 0]), request(0x1A, [255, 49, 0, 0]), request(0x1A, [0, 48, 0, 0]),
             request(0x32, [0, 0, 0, 0]), request(0x26, [0, 0, 0, 0], 4), request(0x10, [0, 0, 0, 0], 128),
             request("39|1,0,0,0|0", [1, 0, 0, 0]), request(0x27, ["1,0", 0, 0]), "{}"]

SPEED, FULL = request(0x2E, [44, 44, 0, 0]), request(0x27, [1, 0, 0, 0])
READ, EXIT = request(0x2D, [0, 0, 0, 0], 128), '{"op":"exit"}'
BACK = "16:0 39:0 46:255"
LOOPS = [  # (what, input lines, failing BIOS calls, output pipe closed, what reached the BIOS)
    ("the program died on the curve", [SPEED], 0, False, "46:44 " + BACK),
    ("the program died at full speed", [FULL, READ], 0, False, "39:1 45:0 " + BACK),
    ("a normal end", [SPEED, EXIT], 0, False, "46:44"),
    ("nothing was commanded", [READ], 0, False, "45:0"),
    ("a forbidden request", [request(0x32, [1, 0, 0, 0]), "not json"], 0, False, ""),
    ("the program died before the answer", [FULL, READ], 0, True, "39:1 " + BACK),
    ("handing back fails once", [FULL], 2, False, "39:1 16:0 " + BACK),
]


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class BridgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "requests.txt"), "w") as f:
                f.write("\n".join(ALLOWED + FORBIDDEN))
            with open(os.path.join(d, "loops.json"), "w") as f:
                json.dump([{"lines": lines, "fail": fail, "deaf": deaf} for _, lines, fail, deaf, _ in LOOPS], f)
            script = os.path.join(d, "test.ps1")
            with open(script, "w", encoding="utf-8-sig") as f:
                f.write(SCRIPT % {"root": ROOT.replace("'", "''"), "dir": d.replace("'", "''")})
            done = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script],
                                  capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120)
        if done.returncode:
            raise AssertionError(done.stderr)
        cls.result = json.loads(done.stdout)

    def test_only_the_requests_of_this_program_reach_the_bios(self):
        for text, allowed in zip(ALLOWED + FORBIDDEN, self.result["allowed"], strict=True):
            with self.subTest(text):
                self.assertEqual(text in ALLOWED, allowed)

    def test_the_fans_are_handed_back_when_the_program_dies(self):
        for (what, _, _, _, sent), got in zip(LOOPS, self.result["loops"], strict=True):
            with self.subTest(what):
                self.assertEqual(sent, got["sent"])

    def test_a_forbidden_request_gets_an_error(self):
        self.assertEqual("False False", self.result["loops"][4]["answers"])

    def test_all_scripts_parse(self):
        self.assertEqual([], self.result["parse"])


# The real loop on a real pipe, with a short limit of silence. Prints what reaches the BIOS between the answers.
LIVE = r"""
$ErrorActionPreference = 'Stop'
$ast = [Management.Automation.Language.Parser]::ParseFile('%(root)s\helpers\bridge.ps1', [ref]$null, [ref]$null)
foreach ($f in $ast.FindAll({ $args[0] -is [Management.Automation.Language.FunctionDefinitionAst] }, $false)) {
    Invoke-Expression $f.Extent.Text
}
$Mode = 'bios'
function Invoke-Bios($r) {
    [Console]::Out.WriteLine("$($r.type):$($r.data[0])")
    if ($script:fail-- -gt 0) { throw 'no answer' }
    @{ ok = $true; rc = 0; data = $null }
}
$script:fail = 0
[Console]::Out.WriteLine('ready')
Start-Loop (New-Object IO.StreamReader ([Console]::OpenStandardInput()), (New-Object Text.UTF8Encoding $false)) %(silence)d
"""


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class SilenceTest(unittest.TestCase):
    SILENCE = 1.5  # seconds

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        script = os.path.join(folder.name, "live.ps1")
        with open(script, "w", encoding="utf-8-sig") as f:
            f.write(LIVE % {"root": ROOT.replace("'", "''"), "silence": self.SILENCE * 1000})
        self.proc = subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self.addCleanup(self.proc.communicate)
        self.addCleanup(self.proc.kill)
        self.assertEqual("ready\n", self.proc.stdout.readline())

    def send(self, *lines):
        self.proc.stdin.write("".join(line + "\n" for line in lines))
        self.proc.stdin.flush()

    def end(self):
        """Closes the input; what reached the BIOS, and the ids of the answers as #1."""
        out, _ = self.proc.communicate(timeout=30)
        return " ".join("#%s" % json.loads(line)["id"] if line.startswith("{") else line for line in out.split("\n") if line)

    @staticmethod
    def numbered(line, number):
        return json.dumps({**json.loads(line), "id": number})

    def test_silence_after_a_command_hands_the_fans_back_once(self):
        self.send(self.numbered(SPEED, 1))
        time.sleep(3 * self.SILENCE)
        self.assertEqual("46:44 #1 " + BACK, self.end())  # and not again at the end of the input

    def test_a_command_after_it_works_and_arms_it_again(self):
        self.send(self.numbered(SPEED, 1))
        time.sleep(2 * self.SILENCE)
        self.send(self.numbered(FULL, 2), self.numbered(READ, 3), self.numbered(SPEED, 4))  # none lost, in order
        time.sleep(2 * self.SILENCE)
        self.assertEqual("46:44 #1 %s 39:1 #2 45:0 #3 46:44 #4 %s" % (BACK, BACK), self.end())

    def test_silence_without_a_command_does_nothing(self):
        self.send(self.numbered(READ, 1))
        time.sleep(2 * self.SILENCE)
        self.assertEqual("45:0 #1", self.end())

    def test_requests_that_keep_coming_hold_it_off(self):
        self.send(self.numbered(FULL, 1))
        for number in range(2, 14):  # 3 s in all, twice the limit
            time.sleep(0.25)
            self.send(self.numbered(READ, number))
        self.send(EXIT)
        self.assertEqual("39:1 #1 " + " ".join("45:0 #%d" % n for n in range(2, 14)), self.end())


if __name__ == "__main__":
    unittest.main()
