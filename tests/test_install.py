"""The one function of tools/install.ps1 that can be tried without installing: who may write to a folder. It only reads."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = r"""
$env:PSModulePath = "$PSHOME\Modules"   # as the installer does: started from PowerShell 7, its modules would be found first
$ErrorActionPreference = 'Stop'
$ast = [Management.Automation.Language.Parser]::ParseFile('%(root)s\tools\install.ps1', [ref]$null, [ref]$null)
$f = $ast.Find({ $args[0] -is [Management.Automation.Language.FunctionDefinitionAst] -and $args[0].Name -eq 'Test-OpenToAll' }, $false)
Invoke-Expression $f.Extent.Text
$answers = foreach ($folder in [IO.File]::ReadAllLines('%(dir)s\folders.txt')) {
    try { "$(Test-OpenToAll $folder)" } catch { [Console]::Error.WriteLine("$_"); 'error' }
}
[Console]::Out.WriteLine((ConvertTo-Json -Compress @($answers)))
"""
CASES = [  # (account and rights for icacls, open to everyone)
    ("*S-1-5-32-544:(OI)(CI)F", "False"),
    ("*S-1-5-32-545:(OI)(CI)RX", "False"),  # Users may read
    ("*S-1-5-11:(OI)(CI)M", "True"),
    ("*S-1-5-32-545:(OI)(CI)(IO)M", "True"),  # only for what is created in it
    ("*S-1-5-11:(OI)(CI)(IO)(GW)", "True"),
    ("*S-1-5-4:(AD)", "True"),  # Interactive may create folders in it
    ("*S-1-1-0:(WDAC)", "True"),
]


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class OpenFolderTest(unittest.TestCase):
    def test_who_may_write(self):
        with tempfile.TemporaryDirectory() as d:
            folders = []
            for i, (rights, _) in enumerate(CASES):
                folders.append(os.path.join(d, "folder %d" % i))
                os.mkdir(folders[-1])
                me = "%s\\%s" % (os.environ["USERDOMAIN"], os.environ["USERNAME"])
                subprocess.run(["icacls", folders[-1], "/inheritance:r", "/grant:r", me + ":(OI)(CI)F", "/grant", rights],
                               check=True, capture_output=True)
            with open(os.path.join(d, "folders.txt"), "w", encoding="utf-8") as f:
                f.write("\n".join(folders + [os.path.join(d, "missing")]))
            script = os.path.join(d, "test.ps1")
            with open(script, "w", encoding="utf-8-sig") as f:
                f.write(SCRIPT % {"root": ROOT.replace("'", "''"), "dir": d.replace("'", "''")})
            done = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script],
                                  capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual(0, done.returncode, done.stderr)
        for (rights, expected), got in zip(CASES + [("no such folder", "error")], json.loads(done.stdout), strict=True):
            with self.subTest(rights):
                self.assertEqual(expected, got, done.stderr)


if __name__ == "__main__":
    unittest.main()
