# 몽당분필 뚝딱 - 처음 한 번만 실행하는 설치 스크립트
#
#   PowerShell에서:  powershell -ExecutionPolicy Bypass -File setup.ps1
#
# 무거운 것(화면 엔진, 파이썬 처리 엔진, AI 모델)은 구글 드라이브가 아니라
# 이 PC의 %LOCALAPPDATA%\mdbf-ttukttak 에 설치합니다.

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$local = Join-Path $env:LOCALAPPDATA 'mdbf-ttukttak'
$electron = Join-Path $local 'runtime\node_modules\electron\dist\electron.exe'
$python = Join-Path $local 'venv\Scripts\python.exe'

function Need($cmd, $hint) {
  if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
    Write-Host "[필요] '$cmd' 가 설치되어 있지 않습니다. $hint" -ForegroundColor Red
    exit 1
  }
}
Need node 'https://nodejs.org 에서 LTS 버전을 설치한 뒤 다시 실행해 주세요.'
Need uv   'PowerShell에서  winget install astral-sh.uv  를 실행한 뒤 다시 실행해 주세요.'

New-Item -ItemType Directory -Force -Path $local, "$local\runtime", "$local\models" | Out-Null

Write-Host '1/3  화면 엔진(Electron) 준비' -ForegroundColor Cyan
if (-not (Test-Path $electron)) {
  Push-Location "$local\runtime"
  try {
    if (-not (Test-Path 'package.json')) { '{"name":"mdbf-ttukttak-runtime","private":true}' | Out-File -Encoding ascii 'package.json' }
    npm install electron@45 --no-audit --no-fund
    if (-not (Test-Path $electron)) { node 'node_modules\electron\install.js' }
  } finally { Pop-Location }
}
if (-not (Test-Path $electron)) { Write-Host 'Electron 설치에 실패했습니다.' -ForegroundColor Red; exit 1 }

Write-Host '2/3  처리 엔진(Python) 준비' -ForegroundColor Cyan
if (-not (Test-Path $python)) { uv venv --python 3.13 "$local\venv" }
uv pip install --python $python -r "$root\backend\requirements.txt"

# 한글 문서는 한컴오피스 한글을 자동으로 움직여서 바꿉니다. 한글의 "자동화 보안 모듈"이
# 등록되어 있지 않으면 파일마다 허용 창이 떠서 쓸 수 없으므로, 있는지만 확인해서 알려 줍니다.
$hwpKey = 'HKCU:\Software\HNC\HwpAutomation\Modules'
$hwpOk = $false
if (Test-Path $hwpKey) {
  $item = Get-ItemProperty $hwpKey
  foreach ($name in (Get-Item $hwpKey).Property) { if (Test-Path -LiteralPath ([string]$item.$name)) { $hwpOk = $true } }
}
if (-not $hwpOk) {
  Write-Host '[안내] 한글 자동화 보안 모듈이 등록되어 있지 않습니다.' -ForegroundColor Yellow
  Write-Host '       한글 → PDF와 HWP 용량 줄이기만 동작하지 않고(HWPX 용량 줄이기는 됩니다) 나머지 기능은 그대로 쓸 수 있습니다.' -ForegroundColor Yellow
  Write-Host '       한컴 개발자 사이트의 "한글 오토메이션 보안 승인 모듈"을 설치하면 됩니다(README 참고).' -ForegroundColor Yellow
}

Write-Host '3/3  바탕화면 바로가기 만들기' -ForegroundColor Cyan
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) '몽당분필 뚝딱.lnk'))
$link.TargetPath = $electron
$link.Arguments = "`"$root`""
$link.WorkingDirectory = $root
$link.IconLocation = "$root\app\img\icon.ico"
$link.Description = '파일을 떨구면 뚝딱! 몽당분필 도우미'
$link.Save()

Write-Host ''
Write-Host '설치 끝! 바탕화면의 "몽당분필 뚝딱"을 실행하세요.' -ForegroundColor Green
Write-Host '(배경 지우기를 처음 쓸 때 AI 모델을 한 번 내려받습니다.)'
