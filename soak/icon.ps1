# The desktop icon's own command, on a real layout, with pythonw (no console, no output)
$ErrorActionPreference = 'Continue'
$sl = 'C:\B7 Collective\- Apps\Studio Lock'
New-Item -ItemType Directory -Force "$sl\versions", 'C:\B7Dev' | Out-Null
git show origin/claude/small-phone:studio_lock.py | Set-Content -Encoding utf8 door.tmp
git archive -o v5.zip $env:CODE studiolock studio_lock.py
Expand-Archive v5.zip "$sl\versions\4.0.0-beta.5"
Copy-Item "$sl\versions\4.0.0-beta.5\studio_lock.py" "$sl\studio_lock.py"
[IO.File]::WriteAllText("$sl\versions\current.txt", "4.0.0-beta.5`nstudio_pc`n")
$pyw = (Get-Command pythonw.exe).Source; "pythonw: $pyw"
python -I "$sl\studio_lock.py" version
function Look($name) {
  "--- $name"; for ($i = 0; $i -lt 50; $i++) { if (Test-Path C:\B7Dev\studio-lock-4\page.json) { break }; Start-Sleep -Milliseconds 500 }
  "after $($i/2) s: page.json $(Test-Path C:\B7Dev\studio-lock-4\page.json)"
  Start-Sleep 4
  Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'studio|127\.0\.0\.1' } | ForEach-Object { "  $($_.Name): " + ($_.CommandLine -replace '#[\w-]+', '#KEY') }
}
"=== as the icon starts it (a shortcut)"
$w = New-Object -ComObject WScript.Shell; $s = $w.CreateShortcut("$pwd\t.lnk"); $s.TargetPath = $pyw
$s.Arguments = "-I `"$sl\studio_lock.py`" dashboard --open"; $s.WorkingDirectory = $sl; $s.Save()
Start-Process "$pwd\t.lnk"; Look 'shortcut'
"=== the same, with every error written down"
$t = @"
import sys, runpy, traceback, faulthandler
log = open(r'C:\B7Dev\icon.log', 'w', buffering=1)
log.write('streams %r %r %r\n' % (sys.stdin, sys.stdout, sys.stderr)); faulthandler.enable(log)
import webbrowser
real = webbrowser.open
def tell(u, *a, **k):
    said = real(u, *a, **k); log.write('open %s -> %r with %r\n' % (u.split('#')[0], said, webbrowser._tryorder)); return said
webbrowser.open = tell
sys.argv = sys.argv[1:]
try: runpy.run_path(sys.argv[0], run_name='__main__')
except SystemExit as e: log.write('exit %r\n' % (e.code,))
except BaseException: traceback.print_exc(file=log)
"@
[IO.File]::WriteAllText('C:\B7Dev\tell.py', $t)
Start-Process $pyw -ArgumentList '-I', 'C:\B7Dev\tell.py', "`"$sl\studio_lock.py`"", 'dashboard', '--open'; Look 'told'
Get-Content C:\B7Dev\icon.log
Get-ChildItem C:\B7Dev\studio-lock-4 | Select-Object Name, Length | Format-Table -HideTableHeaders
