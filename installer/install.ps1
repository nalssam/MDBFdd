# 몽당분필 뚝딱 - 설치 스크립트 ("설치.bat"이 실행합니다)
#
# 하는 일
#   1. 프로그램 파일을 이 PC의  %LOCALAPPDATA%\mdbf-ttukttak\program  에 복사합니다.
#   2. 실행에 필요한 것들을 각 공식 배포처에서 내려받습니다(검증값을 확인합니다).
#        화면 엔진 Electron (github.com/electron), 파이썬 설치 도구 uv (github.com/astral-sh),
#        Python 3.13 과 라이브러리 (PyPI), 배경 지우기 모델 둘 (github.com/danielgatis/rembg:
#        누끼 따기용 224MB, 컬러링 도안·협동화용 179MB)
#   3. 바탕화면·시작 메뉴 바로가기, 윈도우 시작 때 켜지는 바로가기(시작프로그램), "앱 제거" 항목을 만듭니다.
#   (-Update: 프로그램의 자동 업데이트가 부르는 조용한 모드. 설정은 그대로, 바로가기는 새로 만들지 않습니다.)
# 관리자 권한은 쓰지 않고, 지금 로그인한 사용자 계정 안에만 설치합니다.

param(
  [switch]$NoModel,          # 모델 둘(224MB + 179MB)을 지금 받지 않음 (처음 쓸 때 받습니다)
  [switch]$NoLaunch,         # 설치가 끝나도 프로그램을 켜지 않음
  [switch]$Update,           # 자동 업데이트: 있는 것은 그대로 쓰고, 바로가기는 건드리지 않음
  [string]$ShortcutDir = ''  # 시험용: 바로가기를 이 폴더에 만들고 "앱 제거" 항목은 등록하지 않음
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$APP_NAME = '몽당분필 뚝딱'
$APP_VERSION = '0.3.1'
$ELECTRON_VERSION = '45.4.1'
$ELECTRON_URL = "https://github.com/electron/electron/releases/download/v$ELECTRON_VERSION/electron-v$ELECTRON_VERSION-win32-x64.zip"
$ELECTRON_SHA256 = '2ba6223afa9121f42831fefe92c434334907540165294fc56697449d12e7cfe9'
$UV_VERSION = '0.12.23'
$UV_URL = "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-x86_64-pc-windows-msvc.zip"
$UV_SHA256 = '75d05de6762778c31ee183398de7dd15093fad0ed90b1f236d8205ea5ec00c90'

$src = $PSScriptRoot
$payload = Join-Path $src 'program'
$local = Join-Path $env:LOCALAPPDATA 'mdbf-ttukttak'
$program = Join-Path $local 'program'
$electronDir = Join-Path $local 'runtime\node_modules\electron\dist'
$electron = Join-Path $electronDir 'electron.exe'
$uvDir = Join-Path $local 'tools\uv'
$uv = Join-Path $uvDir 'uv.exe'
$python = Join-Path $local 'venv\Scripts\python.exe'
$downloads = Join-Path $local 'downloads'

function Step($text) { Write-Host ''; Write-Host $text -ForegroundColor Cyan }
function Note($text) { Write-Host "     $text" }
function Stop-Install($text) {
  Write-Host ''
  Write-Host "[설치 중단] $text" -ForegroundColor Red
  Write-Host '문제를 해결한 뒤 "설치.bat"을 다시 실행하면 이어서 설치합니다.'
  exit 1
}
# 바깥 프로그램은 진행 상황을 오류 출력으로 내보내기도 하므로, 그것 때문에 멈추지 않게 합니다.
function Invoke-Native([scriptblock]$block) {
  $old = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try { & $block } finally { $ErrorActionPreference = $old }
}

function Get-Download($url, $dest, $sha256, $label) {
  if ((Test-Path -LiteralPath $dest) -and ((Get-FileHash -LiteralPath $dest -Algorithm SHA256).Hash -eq $sha256)) { return }
  Note "$label 내려받는 중..."
  $curl = Join-Path $env:SystemRoot 'System32\curl.exe'
  if (Test-Path -LiteralPath $curl) {
    Invoke-Native { & $curl -L --fail --retry 3 --retry-delay 2 --progress-bar -o $dest $url }
    if ($LASTEXITCODE -ne 0) { Stop-Install "$label 내려받기에 실패했습니다. 인터넷 연결을 확인해 주세요. (curl $LASTEXITCODE)" }
  } else {
    try { Invoke-WebRequest -Uri $url -OutFile $dest -UseBasicParsing }
    catch { Stop-Install "$label 내려받기에 실패했습니다. 인터넷 연결을 확인해 주세요. ($($_.Exception.Message))" }
  }
  if ((Get-FileHash -LiteralPath $dest -Algorithm SHA256).Hash -ne $sha256) {
    Remove-Item -LiteralPath $dest -Force
    Stop-Install "$label 파일의 검증값이 맞지 않습니다. 내려받는 도중 파일이 바뀌었을 수 있습니다."
  }
}

function Expand-Zip($zip, $dest) {
  New-Item -ItemType Directory -Force -Path $dest | Out-Null
  $tar = Join-Path $env:SystemRoot 'System32\tar.exe'
  if (Test-Path -LiteralPath $tar) {
    Invoke-Native { & $tar -xf $zip -C $dest }
    if ($LASTEXITCODE -eq 0) { return }
  }
  Expand-Archive -LiteralPath $zip -DestinationPath $dest -Force
}

function New-Shortcut($path, $target, $arguments, $workdir, $icon, $description) {
  $shell = New-Object -ComObject WScript.Shell
  $link = $shell.CreateShortcut($path)
  $link.TargetPath = $target
  $link.Arguments = $arguments
  $link.WorkingDirectory = $workdir
  $link.IconLocation = $icon
  $link.Description = $description
  $link.Save()
}

# ---------------------------------------------------------------------------------------
Write-Host ''
if ($Update) {
  Write-Host "  $APP_NAME $APP_VERSION 으로 업데이트" -ForegroundColor Yellow
} elseif (Test-Path -LiteralPath (Join-Path $program 'app\main.js')) {
  Write-Host "  $APP_NAME $APP_VERSION 설치 (덮어 설치)" -ForegroundColor Yellow
  Write-Host '  이미 있는 것은 다시 받지 않고, 새로 필요한 것만 내려받습니다. 설정은 그대로 둡니다.'
} else {
  Write-Host "  $APP_NAME $APP_VERSION 설치" -ForegroundColor Yellow
  Write-Host '  인터넷에서 약 800MB를 내려받습니다. 보통 5~15분쯤 걸립니다.'
}

if ([Environment]::OSVersion.Version.Major -lt 10 -or -not [Environment]::Is64BitOperatingSystem) {
  Stop-Install '64비트 윈도우 10 또는 11에서만 설치할 수 있습니다.'
}
if (-not (Test-Path -LiteralPath (Join-Path $payload 'app\main.js'))) {
  Stop-Install '프로그램 파일을 찾을 수 없습니다. 압축을 모두 푼 다음, 풀린 폴더 안의 "설치.bat"을 실행해 주세요.'
}
New-Item -ItemType Directory -Force -Path $local, $downloads | Out-Null
$free = (New-Object IO.DriveInfo ([IO.Path]::GetPathRoot($local))).AvailableFreeSpace
$need = if ($Update) { 1GB } else { 3GB }
if ($free -lt $need) { Stop-Install ('디스크 여유 공간이 부족합니다. {0}GB 이상 필요합니다. (지금 {1:N1}GB)' -f ($need / 1GB), ($free / 1GB)) }

# 켜져 있으면 잠시 끕니다 (파일을 바꾸는 동안 쓰이고 있으면 안 되므로).
$running = @(Get-CimInstance Win32_Process -Filter "Name='electron.exe'" | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($local, [StringComparison]::OrdinalIgnoreCase) })
if ($running.Count -gt 0) {
  Note "켜져 있는 $APP_NAME 을(를) 잠시 끕니다."
  foreach ($p in $running) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
  for ($i = 0; $i -lt 20; $i++) {
    $workers = @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -and $_.CommandLine.Contains($local) -and $_.CommandLine.Contains('worker.py') })
    if ($workers.Count -eq 0) { break }
    if ($i -eq 19) { foreach ($w in $workers) { Stop-Process -Id $w.ProcessId -Force -ErrorAction SilentlyContinue } }
    Start-Sleep -Milliseconds 500
  }
}

# ---------------------------------------------------------------------------------------
Step '1/6  프로그램 파일 복사'
robocopy $payload $program /MIR /R:2 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { Stop-Install "프로그램 파일을 복사하지 못했습니다. (robocopy $LASTEXITCODE)" }
Copy-Item -LiteralPath (Join-Path $src 'uninstall.ps1') -Destination (Join-Path $local 'uninstall.ps1') -Force
Note $program

# ---------------------------------------------------------------------------------------
Step '2/6  화면 엔진 (Electron)'
$have = ''
if (Test-Path -LiteralPath (Join-Path $electronDir 'version')) { $have = (Get-Content -LiteralPath (Join-Path $electronDir 'version') -Raw).Trim() }
if ((Test-Path -LiteralPath $electron) -and ($have -eq $ELECTRON_VERSION -or $have -eq "v$ELECTRON_VERSION")) {
  Note '이미 있습니다.'
} else {
  $zip = Join-Path $downloads "electron-$ELECTRON_VERSION.zip"
  Get-Download $ELECTRON_URL $zip $ELECTRON_SHA256 'Electron (158MB)'
  if (Test-Path -LiteralPath $electronDir) { Remove-Item -LiteralPath $electronDir -Recurse -Force }
  Note '압축 푸는 중...'
  Expand-Zip $zip $electronDir
  if (-not (Test-Path -LiteralPath $electron)) { Stop-Install 'Electron 압축을 풀지 못했습니다.' }
}

# ---------------------------------------------------------------------------------------
Step '3/6  파이썬 설치 도구 (uv)'
$haveUv = ''
if (Test-Path -LiteralPath $uv) { $haveUv = (Invoke-Native { & $uv --version } | Out-String) }
if ($haveUv -match [regex]::Escape($UV_VERSION)) {
  Note '이미 있습니다.'
} else {
  $zip = Join-Path $downloads "uv-$UV_VERSION.zip"
  Get-Download $UV_URL $zip $UV_SHA256 'uv (18MB)'
  if (Test-Path -LiteralPath $uvDir) { Remove-Item -LiteralPath $uvDir -Recurse -Force }
  Expand-Zip $zip $uvDir
  if (-not (Test-Path -LiteralPath $uv)) { Stop-Install 'uv 압축을 풀지 못했습니다.' }
}
# uv가 받는 파이썬과 임시 파일도 모두 설치 폴더 안에 둡니다 (제거하면 함께 지워집니다).
$env:UV_PYTHON_INSTALL_DIR = Join-Path $local 'python'
$env:UV_CACHE_DIR = Join-Path $downloads 'uv-cache'

# ---------------------------------------------------------------------------------------
Step '4/6  처리 엔진 (Python 3.13 + 라이브러리, 약 180MB)'
$venvOk = $false
if (Test-Path -LiteralPath $python) {
  Invoke-Native { & $python -c "print('ok')" | Out-Null }
  $venvOk = ($LASTEXITCODE -eq 0)
  if (-not $venvOk) { Remove-Item -LiteralPath (Join-Path $local 'venv') -Recurse -Force }
}
# 방금 받은 파일을 백신 프로그램이 검사하는 동안에는 잠깐 실패할 수 있어서 몇 번 다시 해 봅니다.
if (-not $venvOk) {
  for ($try = 1; $try -le 3 -and -not $venvOk; $try++) {
    if ($try -gt 1) {
      Note ('다시 시도합니다 ({0}/3)...' -f $try)
      Start-Sleep -Seconds (4 * $try)
      Remove-Item -LiteralPath (Join-Path $local 'venv') -Recurse -Force -ErrorAction SilentlyContinue
      Remove-Item -LiteralPath (Join-Path $local 'python\.temp') -Recurse -Force -ErrorAction SilentlyContinue
    }
    Invoke-Native { & $uv venv --managed-python --python 3.13 (Join-Path $local 'venv') }
    $venvOk = ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath $python))
  }
  if (-not $venvOk) { Stop-Install 'Python을 준비하지 못했습니다. 인터넷 연결을 확인하고, 잠시 뒤 다시 실행해 주세요.' }
}
# 라이브러리는 requirements.lock 에 적힌 판만, 파일마다 적힌 검증값(sha256)이 맞을 때만 설치합니다.
# (자동 업데이트도 이 단계를 지나므로, 배포한 사람이 정하지 않은 라이브러리는 들어오지 않습니다.)
$lock = Join-Path $program 'backend\requirements.lock'
if (-not (Test-Path -LiteralPath $lock)) { Stop-Install '라이브러리 목록(requirements.lock)이 없습니다. 배포 묶음이 온전한지 확인해 주세요.' }
$libsOk = $false
for ($try = 1; $try -le 3 -and -not $libsOk; $try++) {
  if ($try -gt 1) { Note ('다시 시도합니다 ({0}/3)...' -f $try); Start-Sleep -Seconds (4 * $try) }
  Invoke-Native { & $uv pip install --no-config --python $python --require-hashes --only-binary ':all:' -r $lock }
  $libsOk = ($LASTEXITCODE -eq 0)
}
if (-not $libsOk) { Stop-Install '라이브러리를 설치하지 못했습니다. 인터넷 연결을 확인하고, 잠시 뒤 다시 실행해 주세요.' }

# (파이썬 코드 안에 큰따옴표를 쓰지 않습니다: Windows PowerShell이 바깥 프로그램에 넘길 때 떼어 버립니다.)
$check = "import numpy, cv2, PIL.Image, onnxruntime, pymupdf, psutil, pillow_heif, pythoncom, win32com.client, win32job; print('ok')"
$out = Invoke-Native { & $python -X utf8 -c $check 2>&1 | Out-String }
if ($LASTEXITCODE -ne 0) {
  Write-Host $out
  Write-Host '     라이브러리를 불러오지 못했습니다. 대개 "Microsoft Visual C++ 재배포 가능 패키지"가 없을 때 생깁니다.' -ForegroundColor Yellow
  Write-Host '     https://aka.ms/vs/17/release/vc_redist.x64.exe 를 설치한 뒤 다시 실행해 주세요.' -ForegroundColor Yellow
  Stop-Install '처리 엔진 점검에 실패했습니다.'
}
Note '처리 엔진 점검 통과'

# ---------------------------------------------------------------------------------------
Step '5/6  AI 모델 (누끼 따기 224MB + 컬러링 도안·협동화 179MB)'
# 선 따는 모델·얼굴 찾기 모델은 프로그램 안에 들어 있습니다. 여기서는 큰 것 둘만 받습니다.
# 하나씩 따로 받습니다: 하나가 실패해도 다른 하나는 받아 둡니다.
if ($NoModel) {
  Note '건너뜁니다. 누끼 따기나 컬러링 도안을 처음 쓸 때 내려받습니다.'
} else {
  Invoke-Native { & $python -X utf8 (Join-Path $program 'backend\tools\fetch_models.py') birefnet_lite }
  if ($LASTEXITCODE -ne 0) { Write-Host '     지금은 받지 못했습니다. 누끼 따기를 처음 쓸 때 다시 내려받습니다.' -ForegroundColor Yellow }
  Invoke-Native { & $python -X utf8 (Join-Path $program 'backend\tools\fetch_models.py') isnet }
  if ($LASTEXITCODE -ne 0) { Write-Host '     지금은 받지 못했습니다. 컬러링 도안·협동화를 처음 쓸 때 다시 내려받습니다.' -ForegroundColor Yellow }
}

# ---------------------------------------------------------------------------------------
Step '6/6  바로가기 만들기'
$icon = Join-Path $program 'app\img\icon.ico'
$arguments = '"' + $program + '"'
$description = '파일을 떨구면 뚝딱! 몽당분필 도우미'
if ($ShortcutDir) {
  New-Item -ItemType Directory -Force -Path $ShortcutDir | Out-Null
  $places = @($ShortcutDir)
  $startup = Join-Path $ShortcutDir 'Startup'
} else {
  $places = @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))
  $startup = [Environment]::GetFolderPath('Startup')
}
if ($Update) {
  Note '자동 업데이트라서 바로가기는 그대로 둡니다.'
} else {
  foreach ($place in $places) {
    New-Shortcut (Join-Path $place "$APP_NAME.lnk") $electron $arguments $program $icon $description
  }
  # 윈도우 시작 때 켜기: 아침에 PC를 켜면 함께 켜지고, 그때 새 버전도 받습니다.
  # 메뉴에서 끈 적이 있으면(settings.json 의 startAtLogin 이 false) 다시 만들지 않습니다.
  $startAtLogin = $true
  try {
    $saved = Get-Content -LiteralPath (Join-Path $local 'userdata\settings.json') -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json
    if ($saved.startAtLogin -eq $false) { $startAtLogin = $false }
  } catch { }
  if ($startAtLogin -and $startup) {
    New-Item -ItemType Directory -Force -Path $startup | Out-Null
    New-Shortcut (Join-Path $startup "$APP_NAME.lnk") $electron $arguments $program $icon $description
    Note '윈도우를 켤 때 함께 켜지게 했습니다. (메뉴의 "윈도우 시작 때 켜기"로 끌 수 있습니다)'
  }
}
if (-not $ShortcutDir) {
  # 설정 > 앱 > 설치된 앱 에서 지울 수 있게 등록합니다 (이 사용자 계정에만).
  $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\mdbf-ttukttak'
  New-Item -Path $key -Force | Out-Null
  $uninstall = 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "' + (Join-Path $local 'uninstall.ps1') + '"'
  Set-ItemProperty -Path $key -Name DisplayName -Value $APP_NAME
  Set-ItemProperty -Path $key -Name DisplayVersion -Value $APP_VERSION
  Set-ItemProperty -Path $key -Name Publisher -Value '몽당분필 (MDBF)'
  Set-ItemProperty -Path $key -Name DisplayIcon -Value $icon
  Set-ItemProperty -Path $key -Name InstallLocation -Value $local
  Set-ItemProperty -Path $key -Name UninstallString -Value $uninstall
  Set-ItemProperty -Path $key -Name NoModify -Value 1 -Type DWord
  Set-ItemProperty -Path $key -Name NoRepair -Value 1 -Type DWord
  Set-ItemProperty -Path $key -Name EstimatedSize -Value 1450000 -Type DWord
}

# 한글 문서는 한컴오피스 한글을 자동으로 움직여서 바꿉니다. 한글의 "자동화 보안 모듈"이
# 등록되어 있지 않으면 쓸 수 없으므로, 있는지만 확인해서 알려 줍니다.
$hwpKey = 'HKCU:\Software\HNC\HwpAutomation\Modules'
$hwpOk = $false
if (Test-Path $hwpKey) {
  $item = Get-ItemProperty $hwpKey
  foreach ($name in (Get-Item $hwpKey).Property) { if (Test-Path -LiteralPath ([string]$item.$name)) { $hwpOk = $true } }
}

Remove-Item -LiteralPath $downloads -Recurse -Force -ErrorAction SilentlyContinue

if ($Update) {
  Write-Host "업데이트 끝 ($APP_VERSION)" -ForegroundColor Green
  exit 0
}
Write-Host ''
Write-Host "설치 끝! 바탕화면의 `"$APP_NAME`"을 실행하세요." -ForegroundColor Green
Write-Host '이 설치 폴더와 압축 파일은 지워도 됩니다.'
if (-not $hwpOk) {
  Write-Host ''
  Write-Host '[안내] 이 PC에는 한글 자동화 보안 모듈이 등록되어 있지 않습니다.' -ForegroundColor Yellow
  Write-Host '       한글 → PDF와 HWP 용량 줄이기만 동작하지 않고(HWPX 용량 줄이기는 됩니다) 나머지 기능은 그대로 쓸 수 있습니다.' -ForegroundColor Yellow
  Write-Host '       자세한 방법은 "읽어보세요.txt"에 있습니다.' -ForegroundColor Yellow
}
if (-not $NoLaunch) {
  Start-Process -FilePath $electron -ArgumentList $arguments -WorkingDirectory $program
}
exit 0
