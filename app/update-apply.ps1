# Mongdang Bunpil Ttukttak - hands an automatic update over (started by app/updater.js, which
# copies this file into <userData>\updates, writes args.json and pending.json, starts this script
# and quits only once the script has said "begin" in phase.json).
#
# Mode "apply":
#   1. waits for the app to be gone (if it does not quit: does nothing at all)
#   2. unpacks the verified release zip into %TEMP%\mdbf-ttukttak\update
#   3. keeps a copy of the program folder (<Local>\program.prev)
#   4. runs the NEW package's install.ps1 -Update -NoLaunch (settings stay, nothing is
#      downloaded that is already there, Python libraries only as pinned with hashes, no shortcuts)
#   5. starts the new version and waits for it to write <Updates>\health-<Version>.ok
#   6. if that does not come: stops it, puts the old program back and starts the old one
#      (the app then never tries that version again)
# Mode "restore": the app found an update that was cut off (the PC went off while the program
#   folder was being replaced): puts program.prev back and starts the app again.
#
# phase.json {token, version, phase, pid, at} tells the app how far this got, so that a later
# start can tell "still at work" (pid alive) from "cut off while the program folder was changing"
# (phase installing/restoring: put the old one back) from "never touched anything".
# Result for the app: <Updates>\result.json {version, from, outcome}. apply.log: steps only.
# Started with -Spawn by the app (inside the app's job, which dies with it): then this only
# starts itself again outside that job and ends.
# ASCII only: Windows PowerShell 5.1 reads a file without BOM in the ANSI code page.

param(
  [Parameter(Mandatory = $true)][string]$ArgsFile,
  [switch]$Spawn
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$ps = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'

if ($Spawn) {
  # (paths never hold a double quote; a file path never ends in a backslash)
  $list = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $PSCommandPath + '" -ArgsFile "' + $ArgsFile + '"'
  Start-Process -FilePath $ps -WindowStyle Hidden -ArgumentList $list | Out-Null
  exit 0
}

$a = Get-Content -LiteralPath $ArgsFile -Raw -Encoding UTF8 | ConvertFrom-Json
$Mode = [string]$a.mode
$Token = [string]$a.token
$Zip = [string]$a.zip
$Version = [string]$a.version
$From = [string]$a.from
$Local = [string]$a.local
$Electron = [string]$a.electron
$Program = [string]$a.program
$Updates = [string]$a.updates
$ParentPid = [int]$a.parentPid
$HealthSeconds = [int]$a.healthSeconds
$ShortcutDir = [string]$a.shortcutDir

$logFile = Join-Path $Updates 'apply.log'
$phaseFile = Join-Path $Updates 'phase.json'
$pendingFile = Join-Path $Updates 'pending.json'
$prev = Join-Path $Local 'program.prev'
$work = Join-Path $env:TEMP 'mdbf-ttukttak\update'
$health = Join-Path $Updates "health-$Version.ok"

function Log($text) {
  try { Add-Content -LiteralPath $logFile -Value ('[{0}] {1} -> {2}: {3}' -f (Get-Date).ToString('s'), $From, $Version, $text) -Encoding UTF8 } catch { }
}
function Set-Phase($phase) {
  $json = @{ token = $Token; version = $Version; phase = $phase; pid = $PID; at = (Get-Date).ToUniversalTime().ToString('o') } | ConvertTo-Json -Compress
  try { [IO.File]::WriteAllText($phaseFile, $json) } catch { }
}
# the app removes pending.json when it gave up waiting for this script: then nothing is done
function Test-Wanted {
  try { return ((Get-Content -LiteralPath $pendingFile -Raw -Encoding UTF8 | ConvertFrom-Json).token -eq $Token) } catch { return $false }
}
function Write-Result($outcome) {
  $json = @{ version = $Version; from = $From; outcome = $outcome; at = (Get-Date).ToUniversalTime().ToString('o') } | ConvertTo-Json -Compress
  [IO.File]::WriteAllText((Join-Path $Updates 'result.json'), $json)
  Set-Phase 'done'
  Log "result $outcome"
}
function Start-App {
  try { Start-Process -FilePath $Electron -ArgumentList ('"' + $Program + '"') -WorkingDirectory $Program | Out-Null; Log 'started the app' }
  catch { Log 'could not start the app' }
}
# only what runs from this installation (as install.ps1 does)
function Stop-App {
  $mine = @(Get-CimInstance Win32_Process | Where-Object {
    ($_.Name -eq 'electron.exe' -and $_.ExecutablePath -and $_.ExecutablePath.StartsWith($Local, [StringComparison]::OrdinalIgnoreCase)) -or
    ($_.Name -eq 'python.exe' -and $_.CommandLine -and $_.CommandLine.Contains($Local) -and $_.CommandLine.Contains('worker.py'))
  })
  foreach ($p in $mine) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
  if ($mine.Count -gt 0) { Start-Sleep -Seconds 2 }
}
function Copy-Tree($from, $to) {
  & robocopy $from $to /MIR /R:2 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
  return ($LASTEXITCODE -lt 8)
}
function Clean-Up {
  Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
  if ($Zip) { Remove-Item -LiteralPath $Zip -Force -ErrorAction SilentlyContinue }
  Remove-Item -LiteralPath $health -Force -ErrorAction SilentlyContinue
  Remove-Item -LiteralPath $ArgsFile -Force -ErrorAction SilentlyContinue
}
function Restore-Program {
  Set-Phase 'restoring'
  if ((Test-Path -LiteralPath (Join-Path $prev 'app\main.js')) -and (Copy-Tree $prev $Program)) { Log 'old program put back'; return $true }
  Log 'could not put the old program back'
  return $false
}
$script:backedUp = $false
function Give-Up($outcome, [switch]$Restore) {
  if ($Restore -and $script:backedUp) {
    Stop-App
    Restore-Program | Out-Null
  }
  Write-Result $outcome
  Clean-Up
  Start-App
  exit 1
}

if (-not (Test-Wanted)) { Log 'not wanted any more: nothing done'; exit 0 }
Set-Phase 'begin'
Log "begin $Mode"

# 1. the app quits once it has seen "begin"; if it does not, nothing is touched
if ($ParentPid -gt 0) {
  try { Wait-Process -Id $ParentPid -Timeout 90 -ErrorAction Stop } catch { }
  if (Get-Process -Id $ParentPid -ErrorAction SilentlyContinue) { Log 'the app did not quit: nothing done'; Set-Phase 'abandoned'; exit 0 }
}
if (-not (Test-Wanted)) { Log 'not wanted any more: nothing done'; Set-Phase 'abandoned'; exit 0 }

if ($Mode -eq 'restore') {
  try {
    Stop-App
    if (Restore-Program) { Write-Result 'restored' } else { Write-Result 'restore-failed' }
  } catch { Log ('error ' + $_.Exception.GetType().Name); Write-Result 'restore-failed' }
  Remove-Item -LiteralPath $ArgsFile -Force -ErrorAction SilentlyContinue
  Start-App
  exit 0
}

try {
  Stop-App

  # 2. unpack
  Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
  New-Item -ItemType Directory -Force -Path $work | Out-Null
  $tar = Join-Path $env:SystemRoot 'System32\tar.exe'
  $ok = $false
  if (Test-Path -LiteralPath $tar) {
    $ErrorActionPreference = 'Continue'
    & $tar -xf $Zip -C $work *> $null
    $ok = ($LASTEXITCODE -eq 0)
    $ErrorActionPreference = 'Stop'
  }
  if (-not $ok) {
    try { Expand-Archive -LiteralPath $Zip -DestinationPath $work -Force; $ok = $true } catch { $ok = $false }
  }
  $installer = @(Get-ChildItem -LiteralPath $work -Directory | ForEach-Object { Join-Path $_.FullName 'install.ps1' } | Where-Object { Test-Path -LiteralPath $_ })
  if (-not $ok -or $installer.Count -ne 1) { Log 'unpack failed'; Give-Up 'unpack-failed' }
  $installer = $installer[0]
  $package = Join-Path (Split-Path -Parent $installer) 'program\package.json'
  $said = ''
  try { $said = (Get-Content -LiteralPath $package -Raw -Encoding UTF8 | ConvertFrom-Json).version } catch { }
  if ($said -ne $Version) { Log "package says $said"; Give-Up 'wrong-package' }
  Set-Phase 'unpacked'
  Log 'unpacked'

  # 3. keep the old program (the program folder itself is not touched yet)
  Set-Phase 'backup'
  if (-not (Copy-Tree $Program $prev)) { Log 'backup failed'; Give-Up 'backup-failed' }
  $script:backedUp = $true
  Set-Phase 'kept'
  Log 'old program kept'

  # 4. the new installer, quiet. From here on the program folder may be half old, half new until
  #    the installer ends: a later start that finds phase "installing" puts program.prev back.
  Set-Phase 'installing'
  $arguments = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', $installer, '-Update', '-NoLaunch')
  if ($ShortcutDir) { $arguments += @('-ShortcutDir', $ShortcutDir) }
  $old = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  & $ps @arguments *> $null
  $code = $LASTEXITCODE
  $ErrorActionPreference = $old
  Log "installer exit $code"
  if ($code -ne 0) { Give-Up 'install-failed' -Restore }
  Set-Phase 'installed'

  # 5. start it and wait for "I am up"
  Remove-Item -LiteralPath $health -Force -ErrorAction SilentlyContinue
  Set-Phase 'starting'
  Start-App
  $until = (Get-Date).AddSeconds($HealthSeconds)
  while ((Get-Date) -lt $until) {
    if (Test-Path -LiteralPath $health) { break }
    Start-Sleep -Milliseconds 700
  }
  if (Test-Path -LiteralPath $health) {
    Write-Result 'ok'
    Clean-Up
    exit 0
  }
  # 6. it did not come up
  Log "no sign of life in $HealthSeconds s"
  Give-Up 'rolled-back' -Restore
} catch {
  Log ('error ' + $_.Exception.GetType().Name)
  Give-Up 'error' -Restore
}
