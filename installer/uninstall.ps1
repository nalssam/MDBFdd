# 몽당분필 뚝딱 - 제거 스크립트 ("제거.bat" 또는 설정 > 앱 > 설치된 앱 에서 실행합니다)
#
# 지우는 것: %LOCALAPPDATA%\mdbf-ttukttak 폴더(프로그램, 실행 환경, 모델, 설정),
#            작업용 임시 폴더(%TEMP%\mdbf-ttukttak: 작업하다 남은 문서 사본), 바로가기,
#            "윈도우 시작 때 켜기"(시작프로그램 바로가기와 0.2의 등록), "앱 제거" 항목,
#            자동 업데이트가 남긴 것(받아 둔 새 버전, 이전 프로그램 사본 program.prev: 모두 위 폴더 안).
# 지우지 않는 것: 프로그램이 만들어 준 결과 파일(원본 옆, 다운로드\몽당분필 뚝딱).

param(
  [switch]$Yes,              # 묻지 않고 지움
  [string]$ShortcutDir = ''  # 시험용: 바로가기를 이 폴더에서 찾음 (LOCALAPPDATA 와 TEMP·TMP 도 시험용으로 바꿔서 실행)
)

$ErrorActionPreference = 'Stop'
$APP_NAME = '몽당분필 뚝딱'
$local = Join-Path $env:LOCALAPPDATA 'mdbf-ttukttak'

Write-Host ''
Write-Host "  $APP_NAME 제거" -ForegroundColor Yellow
Write-Host "  지울 폴더: $local"
if (-not $Yes) {
  $answer = Read-Host '  정말 지울까요? 지우려면 Y 를 누르고 Enter'
  if ($answer -notmatch '^[Yy]') { Write-Host '  그만둡니다.'; exit 0 }
}

# 켜져 있으면 끕니다.
$mine = @(Get-CimInstance Win32_Process | Where-Object {
  ($_.Name -eq 'electron.exe' -and $_.ExecutablePath -and $_.ExecutablePath.StartsWith($local, [StringComparison]::OrdinalIgnoreCase)) -or
  ($_.Name -eq 'python.exe' -and $_.CommandLine -and $_.CommandLine.Contains($local) -and $_.CommandLine.Contains('worker.py'))
})
foreach ($p in $mine) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
if ($mine.Count -gt 0) { Start-Sleep -Seconds 2 }

# 작업하다 남은 임시 사본도 지웁니다: 임시 폴더 바로 아래의 mdbf-ttukttak 폴더만, 다른 것은 건드리지 않습니다.
# (처리 엔진은 TEMP 를, 윈도우는 TMP 를 먼저 보므로 둘 다 살핍니다. 보통은 같은 폴더입니다.)
$tempLeft = @()
$tempSeen = @()
$realTemp = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'Temp'
foreach ($base in @([IO.Path]::GetTempPath(), $env:TEMP, $env:TMP)) {
  # 시험 실행(-ShortcutDir)에서는 진짜 임시 폴더를 건드리지 않습니다.
  if ($ShortcutDir -and $base -and $base.TrimEnd('\').Equals($realTemp, [StringComparison]::OrdinalIgnoreCase)) { continue }
  if (-not $base -or -not [IO.Path]::IsPathRooted($base)) { continue }
  $tempWork = Join-Path $base 'mdbf-ttukttak'
  if ($tempSeen -contains $tempWork.ToLowerInvariant()) { continue }
  $tempSeen += $tempWork.ToLowerInvariant()
  $tempItem = Get-Item -LiteralPath $tempWork -Force -ErrorAction SilentlyContinue
  # 진짜 폴더일 때만 (다른 곳을 가리키는 연결 폴더이면 그대로 둡니다)
  if (-not $tempItem -or -not $tempItem.PSIsContainer -or ($tempItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) { continue }
  Remove-Item -LiteralPath $tempWork -Recurse -Force -ErrorAction SilentlyContinue
  if (Test-Path -LiteralPath $tempWork) { $tempLeft += $tempWork }
}

# 바로가기: 이 설치를 가리키는 것만 지웁니다.
# (시작프로그램 폴더의 것은 "윈도우 시작 때 켜기")
if ($ShortcutDir) { $places = @($ShortcutDir, (Join-Path $ShortcutDir 'Startup')) }
else { $places = @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Startup')) }
$shell = New-Object -ComObject WScript.Shell
foreach ($place in $places) {
  $lnk = Join-Path $place "$APP_NAME.lnk"
  if (Test-Path -LiteralPath $lnk) {
    $target = $shell.CreateShortcut($lnk).TargetPath
    if ($target -and $target.StartsWith($local, [StringComparison]::OrdinalIgnoreCase)) { Remove-Item -LiteralPath $lnk -Force }
  }
}

if (-not $ShortcutDir) {
  # "윈도우 시작할 때 함께 켜기"
  foreach ($run in @('HKCU:\Software\Microsoft\Windows\CurrentVersion\Run', 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run')) {
    if (-not (Test-Path $run)) { continue }
    $names = @()
    $item = Get-ItemProperty $run
    foreach ($name in (Get-Item $run).Property) {
      $value = $item.$name
      if ($value -is [string] -and $value.IndexOf($local, [StringComparison]::OrdinalIgnoreCase) -ge 0) { $names += $name }
    }
    foreach ($name in $names) {
      Remove-ItemProperty -Path $run -Name $name -ErrorAction SilentlyContinue
      Remove-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run' -Name $name -ErrorAction SilentlyContinue
    }
  }
  Remove-Item -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\mdbf-ttukttak' -Recurse -Force -ErrorAction SilentlyContinue
}

if (Test-Path -LiteralPath $local) {
  Remove-Item -LiteralPath $local -Recurse -Force -ErrorAction SilentlyContinue
  if (Test-Path -LiteralPath $local) {
    Write-Host '  일부 파일이 쓰이고 있어 다 지우지 못했습니다. PC를 다시 켠 뒤 아래 폴더를 직접 지워 주세요.' -ForegroundColor Yellow
    Write-Host "  $local"
    exit 1
  }
}
if ($tempLeft.Count -gt 0) {
  Write-Host '  작업하다 남은 임시 파일이 쓰이고 있어 다 지우지 못했습니다. 한글·오피스를 닫은 뒤 아래 폴더를 직접 지워 주세요.' -ForegroundColor Yellow
  foreach ($left in $tempLeft) { Write-Host "  $left" }
}
Write-Host ''
Write-Host '제거했습니다. 만들어 둔 결과 파일은 그대로 있습니다.' -ForegroundColor Green
exit 0
