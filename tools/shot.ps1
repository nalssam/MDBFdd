# Dev helper: render a page with the local Electron runtime and save a PNG.
#   tools\shot.ps1 -Out C:\tmp\a.png [-Page app/chooser.html] [-Query "demo=ask7&bg=check"] [-Size 1400x900] [-Wait 600]
param(
  [Parameter(Mandatory = $true)][string]$Out,
  [string]$Page = "app/chooser.html",
  [string]$Query = "demo=ask7",
  [string]$Size = "1400x900",
  [int]$Wait = 600,
  [switch]$Transparent
)
$electron = Join-Path $env:LOCALAPPDATA "mdbf-ttukttak\runtime\node_modules\electron\dist\electron.exe"
$root = Split-Path -Parent $PSScriptRoot
$log = [System.IO.Path]::ChangeExtension($Out, ".log")
$list = @("`"$root\tools\shot.js`"", "--page", "`"$Page`"", "--out", "`"$Out`"", "--size", $Size, "--wait", $Wait, "--offscreen", "--verbose")
if ($Query) { $list += @("--query", "`"$Query`"") }
if ($Transparent) { $list += "--transparent" }
$p = Start-Process -FilePath $electron -ArgumentList $list -NoNewWindow -Wait -PassThru -RedirectStandardOutput $log -RedirectStandardError "$log.err"
Get-Content $log | Where-Object { $_ -match "^\[(shot|write|done|page (error|info))" -or $_ -match "rror" } | Select-Object -First 40
"exit=$($p.ExitCode)"
