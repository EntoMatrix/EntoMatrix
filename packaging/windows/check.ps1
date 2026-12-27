# Run at GitHub after the build: install, start, update over it, uninstall. The collection must stay.
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$setup = (Get-ChildItem dist\out\*-Setup.exe).FullName
$app = "$env:LOCALAPPDATA\Programs\Collection Database"
$data = "$env:USERPROFILE\Jörg Müller\Sammlung 100%"

function Invoke-Quiet($file, $arguments) {
    $p = Start-Process $file $arguments -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw "$file ended with $($p.ExitCode)" }
}

Invoke-Quiet $setup '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /LOG=install.log'
& "$app\python\python.exe" packaging\check.py $app $data
if (-not (Test-Path "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Collection Database.lnk")) { throw 'No entry in the Start menu' }

# As the Start menu does it: no console.
$p = Start-Process "$app\python\pythonw.exe" "`"$app\run.py`" --no-browser" -WorkingDirectory $app -PassThru
$end = (Get-Date).AddSeconds(90)
while ($true) {
    try { Invoke-WebRequest http://127.0.0.1:8080/ -UseBasicParsing | Out-Null; break }
    catch { if ($p.HasExited -or (Get-Date) -gt $end) { Get-Content "$env:LOCALAPPDATA\Collection Database\log.txt"; throw 'It does not start without a console' }; Start-Sleep 1 }
}
# While it is open, an update must not go ahead.
$u = Start-Process $setup '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART' -Wait -PassThru
if ($u.ExitCode -eq 0) { throw 'It was updated while it was open' }
Stop-Process $p -Force; Start-Sleep 2

Set-Content "$app\app\left_behind.py" 'x'
Invoke-Quiet $setup '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART'
if (Test-Path "$app\app\left_behind.py") { throw 'A file of the old version is still there' }
& "$app\python\python.exe" packaging\check.py $app $data --again

Invoke-Quiet "$app\unins000.exe" '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART'
if (-not (Test-Path "$data\collection.db")) { throw 'The collection is gone' }
Start-Sleep 3
if (Test-Path "$app\python") { throw 'Uninstalling left the program behind' }
'All fine.'
exit 0
