# 몽당분필 뚝딱 - 설치 스크립트 ("설치.bat"이 실행합니다)
#
# 하는 일
#   1. 프로그램 파일을 이 PC의  %LOCALAPPDATA%\mdbf-ttukttak\program  에 복사합니다.
#   2. 실행에 필요한 것들을 각 공식 배포처에서 내려받습니다(검증값을 확인합니다).
#        화면 엔진 Electron (github.com/electron), 파이썬 설치 도구 uv (github.com/astral-sh),
#        Python 3.13 (python.org 의 공식 윈도우용: 파이썬 재단이 서명한 파일. 이 묶음의 bundled 폴더에
#        함께 들어 있으면 내려받지 않고 그것을 씁니다), 라이브러리 (PyPI),
#        배경 지우기 모델 둘 (github.com/danielgatis/rembg: 누끼 따기용 224MB, 컬러링 도안·협동화용 179MB)
#      "오프라인 설치 파일"(이 폴더 안에 offline 폴더가 있는 묶음)이면 아무것도 내려받지 않고
#      모두 그 폴더에서 가져옵니다(검증값은 똑같이 확인합니다). 인터넷이 막힌 PC에서 씁니다.
#   3. 바탕화면·시작 메뉴 바로가기, 윈도우 시작 때 켜지는 바로가기(시작프로그램), "앱 제거" 항목을 만듭니다.
#   (-Update: 프로그램의 자동 업데이트가 부르는 조용한 모드. 설정은 그대로, 바로가기는 새로 만들지 않습니다.)
# 관리자 권한은 쓰지 않고, 지금 로그인한 사용자 계정 안에만 설치합니다.
#
# 파이썬은  <설치 폴더>\pyrt  에 풉니다(python.exe 를 그대로 씁니다: 실행용 꼬리표 exe 를 만들지 않습니다).
# 0.3.1 까지 쓰던  venv, python  폴더는 새 것이 잘 도는 것을 확인한 뒤에 지웁니다
# (직접 설치: 이 스크립트가, 자동 업데이트: 새 버전이 켜진 뒤 프로그램이).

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
$APP_VERSION = '0.3.2'
$ELECTRON_VERSION = '45.4.1'
$ELECTRON_URL = "https://github.com/electron/electron/releases/download/v$ELECTRON_VERSION/electron-v$ELECTRON_VERSION-win32-x64.zip"
$ELECTRON_SHA256 = '2ba6223afa9121f42831fefe92c434334907540165294fc56697449d12e7cfe9'
$ELECTRON_FILE = "electron-v$ELECTRON_VERSION-win32-x64.zip"
$UV_VERSION = '0.12.23'
$UV_URL = "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-x86_64-pc-windows-msvc.zip"
$UV_SHA256 = '75d05de6762778c31ee183398de7dd15093fad0ed90b1f236d8205ea5ec00c90'
$UV_FILE = "uv-$UV_VERSION-x86_64-pc-windows-msvc.zip"
# python.org 의 "Windows embeddable package (64-bit)": python.exe, pythonw.exe, python313.dll, *.pyd 가
# 모두 Python Software Foundation 의 서명을 달고 있습니다. (검증값: python.org 에서 내려받은 파일의 sha256 을
# 직접 계산한 것. 그 파일 안의 exe·dll·pyd 서명은 Get-AuthenticodeSignature 로 확인했습니다.)
# 이 파일(11MB)은 배포 묶음의 bundled 폴더에도 들어 있어서, 있으면 내려받지 않고 그것을 씁니다
# (python.org 가 막힌 인터넷에서도 설치·자동 업데이트가 되게 하려는 것입니다).
$PYTHON_VERSION = '3.13.17'
$PYTHON_URL = "https://www.python.org/ftp/python/$PYTHON_VERSION/python-$PYTHON_VERSION-embed-amd64.zip"
$PYTHON_SHA256 = '9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38'
$PYTHON_FILE = "python-$PYTHON_VERSION-embed-amd64.zip"

$src = $PSScriptRoot
$payload = Join-Path $src 'program'
$local = Join-Path $env:LOCALAPPDATA 'mdbf-ttukttak'
$program = Join-Path $local 'program'
$electronDir = Join-Path $local 'runtime\node_modules\electron\dist'
$electron = Join-Path $electronDir 'electron.exe'
$uvDir = Join-Path $local 'tools\uv'
$uv = Join-Path $uvDir 'uv.exe'
$pyDir = Join-Path $local 'pyrt'
$python = Join-Path $pyDir 'python.exe'
$pyMark = 'mdbf-runtime.txt'               # pyrt 안: 다 지은 파이썬이라는 표시 (파이썬 버전이 적혀 있음)
$downloads = Join-Path $local 'downloads'
$checkLog = Join-Path $local 'install-check.log'
# 오프라인 설치 파일: 이 폴더가 있으면 인터넷을 전혀 쓰지 않습니다.
$offline = Join-Path $src 'offline'
$useOffline = Test-Path -LiteralPath (Join-Path $offline 'wheels')
$OFFLINE_NAME = "몽당분필뚝딱-$APP_VERSION-오프라인.zip"
$OFFLINE_ALIAS = "mdbf-ttukttak-$APP_VERSION-offline.zip"     # 같은 파일의 영문 이름 (내려받는 곳에는 이 이름으로 올라가 있습니다)
# 배포 묶음에 함께 넣어 둔 작은 파일 (지금은 Python 압축 파일 하나): 검증값이 맞으면 내려받지 않고 씁니다.
$bundled = Join-Path $src 'bundled'

function Step($text) { Write-Host ''; Write-Host $text -ForegroundColor Cyan }
function Note($text) { Write-Host "     $text" }
function Write-CheckLine($text) {
  try { Add-Content -LiteralPath $checkLog -Value ('[{0}] {1} {2}' -f (Get-Date).ToString('s'), $APP_VERSION, $text) -Encoding UTF8 } catch { }
}
function Stop-Install($text) {
  # 왜 멈췄는지 점검 기록에도 남깁니다 (설치 폴더 경로는 폴더 이름 없이 줄여서).
  Write-CheckLine ('stopped: ' + ([string]$text).Replace($local, '<install>'))
  Write-Host ''
  Write-Host "[설치 중단] $text" -ForegroundColor Red
  Write-Host '문제를 해결한 뒤 "설치.bat"을 다시 실행하면 이어서 설치합니다.'
  exit 1
}
# 내려받기가 안 될 때: 인터넷이 막힌 PC에서는 오프라인 설치 파일을 쓰라고 알려 줍니다.
function Stop-Network($what, $detail) {
  Write-CheckLine "stopped: download failed ($detail)"
  Write-Host ''
  Write-Host "[설치 중단] $what 내려받지 못했습니다. ($detail)" -ForegroundColor Red
  Write-Host '  이 PC의 인터넷이 내려받기를 막고 있거나 연결이 끊겼습니다.' -ForegroundColor Yellow
  Write-Host '  (학교·교육청 업무망처럼 걸러 내는 인터넷에서는 자주 생기는 일입니다.)'
  Write-Host ''
  Write-Host '  해결 방법'
  Write-Host '   1) 집이나 인터넷이 잘 되는 곳이면: 잠시 뒤 "설치.bat"을 다시 실행해 주세요. 이미 받은 것은 다시 받지 않습니다.'
  Write-Host '   2) 내려받기가 막힌 PC이면: 이 프로그램을 받은 곳에 함께 있는 "오프라인 설치 파일"을 쓰세요.'
  Write-Host "        파일 이름: $OFFLINE_ALIAS"
  Write-Host "        (한글 이름으로는 $OFFLINE_NAME : 같은 파일입니다)"
  Write-Host '      인터넷 없이 설치됩니다. 인터넷이 되는 PC에서 받아 USB에 담아 온 뒤, 압축을 풀고 그 안의 "설치.bat"을 실행하면 됩니다.'
  exit 1
}
# 오프라인 설치 파일이 온전하지 않을 때 (인터넷으로 대신 받지 않습니다)
function Stop-Offline($detail) {
  Write-CheckLine "stopped: offline package incomplete ($detail)"
  Write-Host ''
  Write-Host "[설치 중단] 오프라인 설치 파일이 온전하지 않습니다. ($detail)" -ForegroundColor Red
  Write-Host '  압축 파일을 옮기는 도중에 깨졌거나, 압축을 일부만 풀었을 수 있습니다.'
  Write-Host '  압축 파일을 다시 받아(또는 USB에 다시 담아) 모두 푼 다음, 풀린 폴더 안의 "설치.bat"을 실행해 주세요.'
  exit 1
}
# 화면과 기록에 적을 경로: 짓는 동안의 임시 폴더(pyrt.new)가 아니라 설치가 끝난 뒤의 자리(pyrt)로 적습니다
# (전산 담당자가 화면에 적힌 경로로 허용 규칙을 만들어도 맞게).
function Get-FinalPath($path) {
  return ([string]$path).Replace((Join-Path $local 'pyrt.new') + '\', (Join-Path $local 'pyrt') + '\')
}
# PC의 보안 정책(스마트 앱 컨트롤, WDAC, AppLocker 같은 "애플리케이션 제어")이 프로그램 파일을 막았을 때.
# 인터넷 문제가 아니고, 다시 해도 같으므로 바로 멈추고 누구에게 물어야 하는지 알려 줍니다.
function Stop-Blocked($file, $reason = '') {
  $shown = Get-FinalPath $file
  Write-CheckLine ('stopped: blocked by application control: ' + (Get-Shown $shown))
  Write-Host ''
  Write-Host '[설치 중단] 이 PC의 보안 정책이 프로그램 파일을 막았습니다.' -ForegroundColor Red
  Write-Host "  막힌 파일: $shown"
  if ($reason) { Write-Host "  (윈도우가 알려 준 까닭: `"$reason`")" }
  else { Write-Host '  (윈도우의 "애플리케이션 제어 정책"이 이 파일을 차단했습니다)' }
  Write-Host ''
  Write-Host '  인터넷 문제가 아닙니다. 다시 실행해도 똑같이 막힙니다.' -ForegroundColor Yellow
  Write-Host '  - 학교·기관 PC: 전산(정보) 담당 선생님이나 관리자에게 이 화면을 보여 주고,'
  Write-Host '    아래 설치 폴더 안의 프로그램을 허용해 달라고 요청해 주세요.'
  Write-Host "      $local"
  Write-Host '  - 개인 PC: 윈도우 보안 > 앱 및 브라우저 컨트롤 > "스마트 앱 컨트롤"이 켜져 있으면 생깁니다.'
  Write-Host '    이 기능이 꺼져 있는 다른 PC(집 PC 등)에서는 그대로 설치됩니다.'
  Write-Host '  자세한 설명은 "읽어보세요.txt"의 "보안 프로그램이 막는 PC"에 있습니다.'
  exit 1
}
# 윈도우가 "액세스가 거부되었습니다"(오류 5)라며 프로그램 파일을 실행시켜 주지 않을 때.
# 백신이 방금 푼 파일을 검사하는 동안 잠깐 그럴 수도 있어서 몇 번 다시 해 본 뒤에 여기로 옵니다.
# 그래도 안 되면 보안 프로그램(백신, 실행 차단 프로그램)이나 PC 정책이 막는 것입니다.
function Stop-Denied($file, $reason = '') {
  $shown = Get-FinalPath $file
  Write-CheckLine ('stopped: not allowed to run (access denied): ' + (Get-Shown $shown))
  Write-Host ''
  Write-Host '[설치 중단] 이 PC가 프로그램 파일의 실행을 막았습니다.' -ForegroundColor Red
  Write-Host "  막힌 파일: $shown"
  if ($reason) { Write-Host "  (윈도우가 알려 준 까닭: `"$reason`")" }
  Write-Host ''
  Write-Host '  인터넷 문제가 아닙니다.' -ForegroundColor Yellow
  Write-Host '  - 백신이 방금 푼 파일을 검사하는 중이었다면, 몇 분 뒤 "설치.bat"을 다시 실행하면 됩니다.'
  Write-Host '  - 다시 해도 같으면 보안 프로그램(백신, 실행 차단 프로그램)이나 PC의 보안 정책이 막는 것입니다.'
  Write-Host '    학교·기관 PC: 전산(정보) 담당 선생님이나 관리자에게 이 화면을 보여 주고,'
  Write-Host '    아래 설치 폴더 안의 프로그램을 허용해 달라고 요청해 주세요.'
  Write-Host "      $local"
  Write-Host '  - 개인 PC(집 PC 등)에서는 대개 그대로 설치됩니다.'
  Write-Host '  자세한 설명은 "읽어보세요.txt"의 "보안 프로그램이 막는 PC"에 있습니다.'
  exit 1
}
# 설치 폴더 안의 경로는 폴더 이름 없이 줄여서 적습니다 (기록에 사용자 이름이 남지 않게).
function Get-Shown($path) {
  $text = [string]$path
  if ($text.StartsWith($local, [StringComparison]::OrdinalIgnoreCase)) { return $text.Substring($local.Length).TrimStart('\') }
  return (Split-Path -Leaf $text)
}
# 바깥 프로그램은 진행 상황을 오류 출력으로 내보내기도 하므로, 그것 때문에 멈추지 않게 합니다.
function Invoke-Native([scriptblock]$block) {
  $old = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try { & $block } finally { $ErrorActionPreference = $old }
}
# "애플리케이션 제어 정책" 때문에 막힌 것인지: 윈도우 오류 4551 (WDAC·스마트 앱 컨트롤), 1260 (AppLocker·그룹 정책)
function Test-PolicyText([string]$text) {
  if (-not $text) { return $false }
  return ($text -match 'os error (4551|1260)' -or $text -match '애플리케이션 제어 정책' -or $text -match 'Application Control polic' -or
          $text -match '그룹 정책에 의해 차단' -or $text -match 'blocked by group policy')
}
# "액세스가 거부되었습니다" (윈도우 오류 5): 보안 프로그램이 실행을 막을 때 흔히 이렇게 나옵니다.
function Test-DeniedText([string]$text) {
  if (-not $text) { return $false }
  return ($text -match 'os error 5\)' -or $text -match '액세스가 거부' -or $text -match 'Access is denied')
}
# 오류 안에 든 윈도우 오류 번호 (없으면 0)
function Get-WinCode($err) {
  $e = $err.Exception
  while ($e) {
    if ($e -is [System.ComponentModel.Win32Exception]) { return [int]$e.NativeErrorCode }
    $e = $e.InnerException
  }
  return 0
}
function Test-PolicyError($err) {
  if (@(4551, 1260) -contains (Get-WinCode $err)) { return $true }
  $e = $err.Exception
  while ($e) {
    if (Test-PolicyText ([string]$e.Message)) { return $true }
    $e = $e.InnerException
  }
  return $false
}
function Test-DeniedError($err) {
  if ((Get-WinCode $err) -eq 5) { return $true }
  $e = $err.Exception
  while ($e) {
    if (Test-DeniedText ([string]$e.Message)) { return $true }
    $e = $e.InnerException
  }
  return $false
}
# 윈도우가 알려 준 까닭 한 줄 (화면에 보여 줄 것): 오류 안쪽의 윈도우 메시지, 없으면 나온 글에서 그 줄.
function Get-Reason($err, [string]$text) {
  $said = ''
  if ($err) {
    $e = $err.Exception
    while ($e) {
      if ($e -is [System.ComponentModel.Win32Exception]) { $said = ('{0} (윈도우 오류 {1})' -f ([string]$e.Message).Trim(), $e.NativeErrorCode) }
      $e = $e.InnerException
    }
  }
  if (-not $said -and $text) {
    foreach ($line in ($text -split "`r?`n")) {
      if ((Test-PolicyText $line) -or (Test-DeniedText $line)) { $said = ($line -replace '^\s*(Caused by|cause)\s*:\s*', '').Trim(); break }
    }
  }
  $said = $said.Replace('"', "'")
  if ($said.Length -gt 200) { $said = $said.Substring(0, 200) }
  return $said
}
# 바깥 프로그램을 돌리고 {Code, Text, Started, Blocked, Denied, Reason} 을 돌려줍니다. -Show: 나오는 줄을 화면에도 보여 줍니다.
#   Started: 윈도우가 그 exe 를 시작시켜 주었는지 (막힌 exe 는 시작조차 안 되어 PowerShell 오류가 됩니다: 여기서 받아 냅니다)
#   Blocked: 애플리케이션 제어 정책이 막음 (오류 4551, 1260)   Denied: 액세스 거부 (오류 5)
function Invoke-Tool([string]$exe, [string[]]$arguments, [switch]$Show) {
  $result = @{ Code = -1; Text = ''; Started = $true; Blocked = $false; Denied = $false; Reason = '' }
  $lines = New-Object 'System.Collections.Generic.List[string]'
  $global:LASTEXITCODE = -1
  $caught = $null
  try {
    Invoke-Native {
      & $exe @arguments 2>&1 | ForEach-Object {
        # (오류 출력의 빈 줄은 글이 빈 오류 기록으로 옵니다: 그 형식 이름이 찍히지 않게 글만 꺼냅니다)
        $t = if ($_ -is [System.Management.Automation.ErrorRecord]) { [string]$_.Exception.Message } else { [string]$_ }
        $lines.Add($t)
        if ($Show) { Write-Host "     $t" }
      }
    }
    $result.Code = $LASTEXITCODE
  } catch {
    $caught = $_
    $result.Started = $false
    $lines.Add((([string]$_.Exception.Message) -split "`r?`n")[0])
    if (Test-PolicyError $_) { $result.Blocked = $true }
    elseif (Test-DeniedError $_) { $result.Denied = $true }
  }
  $result.Text = ($lines -join "`n")
  if (Test-PolicyText $result.Text) { $result.Blocked = $true }
  elseif (Test-DeniedText $result.Text) { $result.Denied = $true }
  if ($result.Blocked -or $result.Denied) { $result.Reason = Get-Reason $caught $result.Text }
  return $result
}
# 방금 푼 파일을 백신 프로그램이 검사하는 동안에는 잠깐 실행이 안 될 수 있어서 몇 번 다시 해 봅니다.
# 보안 정책(오류 4551, 1260)이 막은 것이면 다시 해도 같으므로 바로 돌아옵니다.
# -Ok: 시작된 것만으로는 안 되고 끝난 값이 0 이어야 성공으로 봅니다.
function Invoke-Start([string]$exe, [string[]]$arguments, [switch]$Ok) {
  $run = $null
  for ($try = 1; $try -le 3; $try++) {
    if ($try -gt 1) { Note ('다시 시도합니다 ({0}/3)...' -f $try); Start-Sleep -Seconds (4 * $try) }
    $run = Invoke-Tool $exe $arguments
    if ($run.Blocked) { break }
    if ($run.Started -and (-not $Ok -or $run.Code -eq 0)) { break }
  }
  return $run
}
# 실행이 안 된 프로그램 파일 때문에 멈춥니다: 까닭에 맞는 안내를 고릅니다.
function Stop-NotRunning($file, $run, $what) {
  if ($run.Blocked) { Stop-Blocked $file $run.Reason }
  if ($run.Denied) { Stop-Denied $file $run.Reason }
  if ($run.Text) { Write-Host ('     ' + (($run.Text -split "`r?`n") | Select-Object -First 6 | Out-String).Trim()) }
  Stop-Install ('{0} 실행하지 못했습니다 ({1}). 백신 프로그램이 검사 중이거나 파일을 치웠을 수 있습니다. 잠시 뒤 다시 실행해 주세요.' -f $what, (Get-Shown (Get-FinalPath $file)))
}

function Get-CurlHint($code) {
  switch ([int]$code) {
    6  { return '주소를 찾지 못함' }
    7  { return '연결이 거부됨' }
    22 { return '서버가 파일을 주지 않음' }
    28 { return '시간 초과' }
    35 { return '보안 연결을 맺지 못함' }
    56 { return '받는 도중 끊김' }
    60 { return '보안 인증서를 확인하지 못함' }
    default { return '내려받기 실패' }
  }
}
function Get-Download($url, $dest, $sha256, $label) {
  if ((Test-Path -LiteralPath $dest) -and ((Get-FileHash -LiteralPath $dest -Algorithm SHA256).Hash -eq $sha256)) { return }
  Note "$label 내려받는 중..."
  $curl = Join-Path $env:SystemRoot 'System32\curl.exe'
  if (Test-Path -LiteralPath $curl) {
    Invoke-Native { & $curl -L --fail --connect-timeout 30 --retry 3 --retry-delay 2 --progress-bar -o $dest $url }
    if ($LASTEXITCODE -ne 0) { Stop-Network "$label 을(를)" ('{0}, curl {1}' -f (Get-CurlHint $LASTEXITCODE), $LASTEXITCODE) }
  } else {
    try { Invoke-WebRequest -Uri $url -OutFile $dest -UseBasicParsing }
    catch { Stop-Network "$label 을(를)" $_.Exception.Message }
  }
  if ((Get-FileHash -LiteralPath $dest -Algorithm SHA256).Hash -ne $sha256) {
    Remove-Item -LiteralPath $dest -Force
    Stop-Install "$label 파일의 검증값이 맞지 않습니다. 내려받는 도중 파일이 바뀌었을 수 있습니다."
  }
}
# 받아야 하는 파일 하나: 오프라인 설치 파일이면 offline 폴더에서, 묶음에 함께 들어 있으면(bundled 폴더) 거기서,
# 아니면 내려받습니다. 어디서 오든 여기 적힌 검증값(sha256)과 같을 때만 씁니다. 돌려주는 값: 그 파일의 경로.
function Get-Package($url, $file, $sha256, $label) {
  $inBundle = Join-Path $bundled $file
  $haveBundle = (Test-Path -LiteralPath $inBundle) -and ((Get-FileHash -LiteralPath $inBundle -Algorithm SHA256).Hash -eq $sha256)
  if ($useOffline) {
    $path = Join-Path $offline $file
    if ((Test-Path -LiteralPath $path) -and ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -eq $sha256)) {
      Note "$label 오프라인 설치 파일에서 가져옵니다."
      return $path
    }
    if ($haveBundle) {
      Note "$label 오프라인 설치 파일에서 가져옵니다."
      return $inBundle
    }
    if (-not (Test-Path -LiteralPath $path) -and -not (Test-Path -LiteralPath $inBundle)) { Stop-Offline "$file 이(가) 없습니다" }
    Stop-Offline "$file 의 검증값이 맞지 않습니다"
  }
  if ($haveBundle) {
    Note "$label 함께 온 파일을 씁니다 (내려받지 않습니다)."
    return $inBundle
  }
  $dest = Join-Path $downloads $file
  Get-Download $url $dest $sha256 $label | Out-Null
  return $dest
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

# 설치가 끝난 뒤의 점검 기록 (install-check.log): 설치 폴더의 exe·dll·pyd 가운데 서명이 없거나 맞지 않는
# 파일이 몇 개인지. 보안 정책이 엄한 PC에서 문제가 생겼을 때 무엇이 막혔을지 짐작하는 데 씁니다.
# 프로그램·라이브러리 파일 이름만 적습니다(사용자 파일은 보지 않습니다). 이 점검 때문에 설치가 멈추지는 않습니다.
function Write-InstallCheck($mode) {
  try {
    # 세지 않는 곳: 받아 둔 것, 사용자 자료, 되돌리기용 사본, 짓다 만 것, 그리고 0.3.1 까지 쓰던 venv·python
    # (자동 업데이트 직후에는 아직 남아 있지만 곧 지워지고, 0.3.2 는 쓰지 않습니다).
    $skip = @('downloads', 'userdata', 'program.prev', 'pyrt.new', 'venv', 'python') | ForEach-Object { (Join-Path $local $_).ToLowerInvariant() + '\' }
    $files = @(Get-ChildItem -LiteralPath $local -Recurse -File -Force -ErrorAction SilentlyContinue | Where-Object {
      $name = $_.FullName.ToLowerInvariant()
      (@('.exe', '.dll', '.pyd') -contains $_.Extension.ToLowerInvariant()) -and -not ($skip | Where-Object { $name.StartsWith($_) })
    })
    $bad = @()
    foreach ($f in $files) {
      $status = 'Unknown'
      try { $status = [string](Get-AuthenticodeSignature -LiteralPath $f.FullName -ErrorAction Stop).Status } catch { }
      if ($status -ne 'Valid') { $bad += $f.FullName.Substring($local.Length).TrimStart('\') }
    }
    # 이름을 적는 차례: 라이브러리 폴더 밖의 것(화면 엔진 등: 실행 파일 먼저), 그다음 라이브러리에 딸린 것(실행 파일 먼저).
    $bad = @($bad | Sort-Object @{ Expression = { $(if ($_ -match '\\site-packages\\') { 2 } else { 0 }) + $(if ($_ -match '\.exe$') { 0 } else { 1 }) } }, @{ Expression = { $_ } })
    $outside = @($bad | Where-Object { $_ -notmatch '\\site-packages\\' }).Count
    $groups = $bad | Group-Object {
      if ($_ -match '\\site-packages\\([^\\]+)\\') { $Matches[1] }
      elseif ($_ -match '\\site-packages\\') { 'site-packages' }
      else { ($_ -split '\\')[0] }
    } | Sort-Object Count -Descending | ForEach-Object { '{0} {1}' -f $_.Name, $_.Count }
    # 스마트 앱 컨트롤 상태 (읽기만 합니다): 0 꺼짐, 1 켜짐, 2 평가 중
    $sac = 'unknown'
    try {
      $state = (Get-ItemProperty -LiteralPath 'HKLM:\SYSTEM\CurrentControlSet\Control\CI\Policy' -Name VerifiedAndReputablePolicyState -ErrorAction Stop).VerifiedAndReputablePolicyState
      $sac = @{ 0 = 'off'; 1 = 'on'; 2 = 'evaluation' }[[int]$state]
      if (-not $sac) { $sac = "state $state" }
    } catch { }
    $launchers = @(Get-ChildItem -LiteralPath (Join-Path $pyDir 'Scripts') -Filter *.exe -File -ErrorAction SilentlyContinue).Count
    try { if ((Get-Item -LiteralPath $checkLog -ErrorAction Stop).Length -gt 200KB) { Remove-Item -LiteralPath $checkLog -Force } } catch { }
    Write-CheckLine ('{0}: windows {1}, python {2}, smart app control {3}' -f $mode, [Environment]::OSVersion.Version, $PYTHON_VERSION, $sac)
    Write-CheckLine ('  program files (exe, dll, pyd): {0}, validly signed: {1}, not signed: {2}, launcher exe left: {3}' -f $files.Count, ($files.Count - $bad.Count), $bad.Count, $launchers)
    if ($bad.Count -gt 0) {
      Write-CheckLine ('  not signed, by package: ' + ($groups -join ', '))
      Write-CheckLine ('  not signed, first ones (outside the libraries first, exe first): ' + (($bad | Select-Object -First 12) -join ', '))
    }
    Note ('점검 기록: 프로그램 파일 {0}개 가운데 서명 없는 것 {1}개 (화면 엔진 등 라이브러리 밖의 파일 {2}개, 나머지는 라이브러리에 딸린 파일).' -f $files.Count, $bad.Count, $outside)
    Note 'install-check.log 에 적어 두었습니다.'
    if ($sac -eq 'on') {
      Write-Host '     [안내] 이 PC는 "스마트 앱 컨트롤"이 켜져 있습니다. 서명 없는 라이브러리 파일이 막혀 일부 기능이 안 될 수 있습니다.' -ForegroundColor Yellow
      Write-Host '            그럴 때는 "읽어보세요.txt"의 "보안 프로그램이 막는 PC"를 봐 주세요.' -ForegroundColor Yellow
    }
  } catch { }
}

# ---------------------------------------------------------------------------------------
Write-Host ''
if ($Update) {
  Write-Host "  $APP_NAME $APP_VERSION 으로 업데이트" -ForegroundColor Yellow
} elseif (Test-Path -LiteralPath (Join-Path $program 'app\main.js')) {
  Write-Host "  $APP_NAME $APP_VERSION 설치 (덮어 설치)" -ForegroundColor Yellow
  if ($useOffline) { Write-Host '  오프라인 설치 파일입니다. 인터넷을 쓰지 않습니다. 설정은 그대로 둡니다.' }
  else { Write-Host '  이미 있는 것은 다시 받지 않고, 새로 필요한 것만 내려받습니다. 설정은 그대로 둡니다.' }
} else {
  Write-Host "  $APP_NAME $APP_VERSION 설치" -ForegroundColor Yellow
  if ($useOffline) { Write-Host '  오프라인 설치 파일입니다. 인터넷을 쓰지 않고, 함께 온 파일로 설치합니다. 보통 3~10분쯤 걸립니다.' }
  else { Write-Host '  인터넷에서 약 800MB를 내려받습니다. 보통 5~15분쯤 걸립니다.' }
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
# (처리 엔진은 0.3.1 까지 venv\Scripts\python.exe, 0.3.2 부터 pyrt\python.exe: 어느 쪽이든 이름은 python.exe)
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
  $zip = Get-Package $ELECTRON_URL $ELECTRON_FILE $ELECTRON_SHA256 'Electron (158MB)'
  if (Test-Path -LiteralPath $electronDir) { Remove-Item -LiteralPath $electronDir -Recurse -Force }
  Note '압축 푸는 중...'
  Expand-Zip $zip $electronDir
  if (-not (Test-Path -LiteralPath $electron)) { Stop-Install 'Electron 압축을 풀지 못했습니다.' }
}
# electron.exe 는 서명이 없는 파일입니다(공식 배포 파일이 그렇습니다). 보안 정책이나 보안 프로그램이 막는 PC라면
# 나머지를 다 받은 뒤가 아니라 여기서 바로 알 수 있게, 버전만 물어봅니다(창을 띄우지 않고 곧 끝납니다).
# 윈도우가 시작조차 시켜 주지 않으면 여기서 멈춥니다(끝난 값은 따지지 않습니다).
$probe = Invoke-Start $electron @('--version')
if ($probe.Blocked -or -not $probe.Started) { Stop-NotRunning $electron $probe '화면 엔진(electron.exe)을' }

# ---------------------------------------------------------------------------------------
Step '3/6  파이썬 설치 도구 (uv)'
$haveUv = ''
if (Test-Path -LiteralPath $uv) {
  $probe = Invoke-Start $uv @('--version')
  if ($probe.Blocked -or -not $probe.Started) { Stop-NotRunning $uv $probe '파이썬 설치 도구(uv.exe)를' }
  $haveUv = $probe.Text
}
if ($haveUv -match [regex]::Escape($UV_VERSION)) {
  Note '이미 있습니다.'
} else {
  $zip = Get-Package $UV_URL $UV_FILE $UV_SHA256 'uv (18MB)'
  if (Test-Path -LiteralPath $uvDir) { Remove-Item -LiteralPath $uvDir -Recurse -Force }
  Expand-Zip $zip $uvDir
  if (-not (Test-Path -LiteralPath $uv)) { Stop-Install 'uv 압축을 풀지 못했습니다.' }
  $probe = Invoke-Start $uv @('--version')
  if ($probe.Blocked -or -not $probe.Started) { Stop-NotRunning $uv $probe '파이썬 설치 도구(uv.exe)를' }
}
# uv 의 임시 파일은 설치 폴더 안에 둡니다. uv 가 파이썬을 따로 내려받는 일은 없게 합니다
# (파이썬은 아래에서 python.org 의 것을 직접 풉니다).
$env:UV_CACHE_DIR = Join-Path $downloads 'uv-cache'
$env:UV_PYTHON_DOWNLOADS = 'never'
$env:UV_NO_PROGRESS = '1'
if ($useOffline) { $env:UV_OFFLINE = '1' }

# ---------------------------------------------------------------------------------------
Step '4/6  처리 엔진 (Python 3.13 + 라이브러리, 약 180MB)'
# 이미 다 지어 둔 파이썬이 있고 잘 돌면 그대로 씁니다(라이브러리만 맞춥니다). 아니면 pyrt.new 에 새로 짓고,
# 점검까지 통과한 다음에 pyrt 로 바꿉니다: 도중에 멈춰도 쓰던 것은 그대로 남습니다.
# 쓰던 것이 점검에서 떨어지면(보안 프로그램이 라이브러리 파일을 치웠을 때 등) 한 번 새로 지어 봅니다.
$pyNew = Join-Path $local 'pyrt.new'
# 파이썬은 늘 -s 를 붙여 부릅니다: 사용자 계정에 따로 깔린 파이썬 라이브러리(%APPDATA%\Python\...)를 보지 않게.
# (python313._pth 가 있으면 PYTHONPATH 같은 환경 변수와 PC의 다른 파이썬은 보지 않지만, 이것만은 -s 가 있어야 꺼집니다.
#  프로그램도 처리 엔진을 -s 로 켭니다: app/backend.js)
$pyQuiet = @('-s', '-c', "print('ok')")
# (파이썬 코드 안에 큰따옴표를 쓰지 않습니다: Windows PowerShell이 바깥 프로그램에 넘길 때 떼어 버립니다.)
$check = "import numpy, cv2, PIL.Image, onnxruntime, pymupdf, psutil, pillow_heif, pythoncom, win32com.client, win32job; print('ok')"
$lock = Join-Path $program 'backend\requirements.lock'
if (-not (Test-Path -LiteralPath $lock)) { Stop-Install '라이브러리 목록(requirements.lock)이 없습니다. 배포 묶음이 온전한지 확인해 주세요.' }
# uv 와 파이썬이 이 단계에서 만드는 임시 파일(잠금 파일, gen_py)은 설치 폴더의 downloads 안에 두었다가 함께 지웁니다.
$savedTemp = @($env:TEMP, $env:TMP)
$stepTemp = Join-Path $downloads 'tmp'
New-Item -ItemType Directory -Force -Path $stepTemp | Out-Null
$env:TEMP = $stepTemp
$env:TMP = $stepTemp

$forceNew = $false
for ($round = 1; $round -le 2; $round++) {
  $haveMark = ''
  try { $haveMark = (Get-Content -LiteralPath (Join-Path $pyDir $pyMark) -Raw -ErrorAction Stop).Trim() } catch { }
  $rtOk = $false
  if (-not $forceNew -and (Test-Path -LiteralPath $python) -and $haveMark -eq $PYTHON_VERSION) {
    $probe = Invoke-Tool $python $pyQuiet
    if ($probe.Blocked) { Stop-Blocked $python $probe.Reason }
    $rtOk = ($probe.Code -eq 0)
  }
  $buildDir = $pyDir
  if (-not $rtOk) {
    $buildDir = $pyNew
    $zip = Get-Package $PYTHON_URL $PYTHON_FILE $PYTHON_SHA256 "Python $PYTHON_VERSION (11MB)"
    if (Test-Path -LiteralPath $pyNew) { Remove-Item -LiteralPath $pyNew -Recurse -Force }
    Expand-Zip $zip $pyNew
    if (-not (Test-Path -LiteralPath (Join-Path $pyNew 'python.exe'))) { Stop-Install 'Python 압축을 풀지 못했습니다.' }
    # 라이브러리 폴더(Lib\site-packages)를 이 파이썬이 보게 합니다. 이 파일이 있으면 파이썬은
    # PC에 깔린 다른 파이썬이나 환경 변수(PYTHONPATH 등)를 보지 않습니다.
    # (사용자 계정의 라이브러리 폴더까지 보지 않게 하는 것은 위의 -s 입니다.)
    [IO.File]::WriteAllText((Join-Path $pyNew 'python313._pth'), "python313.zip`r`n.`r`nLib\site-packages`r`nimport site`r`n", (New-Object Text.ASCIIEncoding))
  }
  $py = Join-Path $buildDir 'python.exe'
  # 방금 푼 파일을 백신 프로그램이 검사하는 동안에는 잠깐 실패할 수 있어서 몇 번 다시 해 봅니다.
  # 보안 정책이 막은 것이면 다시 해도 같으므로 바로 멈춥니다.
  $probe = Invoke-Start $py $pyQuiet -Ok
  if ($probe.Blocked -or -not $probe.Started) { Stop-NotRunning $py $probe '처리 엔진(python.exe)을' }
  if ($probe.Code -ne 0) {
    Write-Host $probe.Text
    Stop-Install 'Python을 실행하지 못했습니다. 백신 프로그램이 검사 중일 수 있습니다. 잠시 뒤 다시 실행해 주세요.'
  }
  # 라이브러리는 requirements.lock 에 적힌 판만, 파일마다 적힌 검증값(sha256)이 맞을 때만 설치합니다.
  # (자동 업데이트도 이 단계를 지나므로, 배포한 사람이 정하지 않은 라이브러리는 들어오지 않습니다.)
  # 오프라인 설치 파일이면 offline\wheels 의 파일만 씁니다(검증값은 똑같이 확인합니다).
  $pip = @('pip', 'install', '--no-config', '--python', $py, '--require-hashes', '--only-binary', ':all:')
  if ($useOffline) { $pip += @('--offline', '--no-index', '--find-links', (Join-Path $offline 'wheels')) }
  $pip += @('-r', $lock)
  $libsOk = $false
  $pipRun = $null
  for ($try = 1; $try -le 3 -and -not $libsOk; $try++) {
    if ($try -gt 1) { Note ('다시 시도합니다 ({0}/3)...' -f $try); Start-Sleep -Seconds (4 * $try) }
    $pipRun = Invoke-Tool $uv $pip -Show
    if ($pipRun.Blocked) { break }                     # 보안 정책: 다시 해도 같습니다
    $libsOk = ($pipRun.Code -eq 0)
    if ($useOffline -and -not $libsOk -and -not $pipRun.Denied -and $pipRun.Started) { break }   # 인터넷을 쓰지 않으니 다시 해도 같습니다
  }
  if (-not $libsOk) {
    # uv 가 파이썬을 켜지 못한 것인지, uv 자신이 막힌 것인지 가려서 알려 줍니다.
    $aboutPython = ($pipRun.Text -match 'Python interpreter' -or $pipRun.Text -match [regex]::Escape((Split-Path -Leaf $buildDir) + '\python.exe'))
    if ($pipRun.Blocked -or -not $pipRun.Started) {
      if ($pipRun.Started -and $aboutPython) { Stop-NotRunning $py $pipRun '처리 엔진(python.exe)을' }
      Stop-NotRunning $uv $pipRun '파이썬 설치 도구(uv.exe)를'
    }
    if ($pipRun.Denied -and $aboutPython) { Stop-Denied $py $pipRun.Reason }
    if ($useOffline) { Stop-Offline '라이브러리 파일(offline\wheels)이 빠졌거나 검증값이 맞지 않습니다' }
    if ($pipRun.Text -match 'Failed to fetch|error sending request|dns error|timed out|[Cc]onnect|certificate|tls|Network|network') {
      Stop-Network '라이브러리(PyPI)를' 'uv: 서버에 연결하지 못함'
    }
    Stop-Install ('라이브러리를 설치하지 못했습니다. 잠시 뒤 다시 실행해 주세요. 인터넷 내려받기가 막힌 PC라면 "오프라인 설치 파일"({0}, 한글 이름 {1})을 쓰세요.' -f $OFFLINE_ALIAS, $OFFLINE_NAME)
  }
  # uv 는 라이브러리에 딸린 명령마다 Scripts 폴더에 작은 실행용 exe 를 만듭니다. 이 프로그램은 쓰지 않고,
  # PC마다 내용이 달라 보안 프로그램이 낯설어하는 파일이라 지웁니다. (처리 엔진은 python.exe 를 바로 씁니다.)
  Get-ChildItem -LiteralPath (Join-Path $buildDir 'Scripts') -Filter *.exe -File -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue

  $probe = Invoke-Tool $py @('-s', '-X', 'utf8', '-c', $check)
  if ($probe.Code -eq 0) { break }
  # 라이브러리에 딸린 파일(.pyd, .dll)은 대부분 서명이 없어서, 정책이 엄한 PC에서는 여기서 막힐 수 있습니다.
  $libFile = "$py 가 불러오는 라이브러리 파일 (위 오류에 적힌 것)"
  if ($probe.Text -match "([A-Za-z]:\\[^'`"\r\n]+\.(pyd|dll))") { $libFile = $Matches[1] }
  if ($probe.Blocked) { Write-Host $probe.Text; Stop-Blocked $libFile $probe.Reason }
  if ($buildDir -eq $pyDir -and $round -eq 1) {
    # 쓰던 처리 엔진에서 라이브러리 파일이 빠졌거나 망가졌습니다(보안 프로그램이 치운 파일 등): 새로 짓습니다.
    Write-CheckLine 'runtime failed the import check: building it again'
    $lastLine = [string](($probe.Text -split "`r?`n") | Where-Object { $_ -match 'Error' } | Select-Object -Last 1)
    if ($lastLine.Length -gt 160) { $lastLine = $lastLine.Substring(0, 160) }
    if ($lastLine) { Note $lastLine }
    Note '쓰던 처리 엔진의 라이브러리 파일이 빠졌거나 망가져 있습니다. 처리 엔진을 새로 짓습니다.'
    $forceNew = $true
    continue
  }
  Write-Host $probe.Text
  if ($probe.Denied) { Stop-Denied $libFile $probe.Reason }
  if ($probe.Text -match 'DLL load failed') {
    Write-Host '     라이브러리를 불러오지 못했습니다. "Microsoft Visual C++ 재배포 가능 패키지(x64)"가 없는 PC에서 생기는 일입니다.' -ForegroundColor Yellow
    if ($useOffline) {
      Write-Host '     인터넷이 되는 PC에서 Microsoft 의 vc_redist.x64.exe (https://aka.ms/vs/17/release/vc_redist.x64.exe) 를 받아 USB로 옮겨' -ForegroundColor Yellow
      Write-Host '     이 PC에 설치한 뒤 "설치.bat"을 다시 실행해 주세요. 학교·기관 PC라면 전산 담당 선생님께 설치를 부탁해 주세요.' -ForegroundColor Yellow
    } else {
      Write-Host '     https://aka.ms/vs/17/release/vc_redist.x64.exe 를 설치한 뒤 "설치.bat"을 다시 실행해 주세요.' -ForegroundColor Yellow
    }
    Write-Host '     (그 패키지가 이미 있는데도 이러면, 보안 프로그램이 라이브러리 파일을 막거나 치운 것일 수 있습니다: 전산 담당 선생님께 문의해 주세요.)' -ForegroundColor Yellow
    Stop-Install '처리 엔진 점검에 실패했습니다. (라이브러리 파일을 불러오지 못함)'
  }
  Write-Host '     라이브러리를 불러오지 못했습니다. 보안 프로그램이 라이브러리 파일을 치웠거나 막았을 수 있습니다.' -ForegroundColor Yellow
  Write-Host '     잠시 뒤 "설치.bat"을 다시 실행해 주세요. 다시 해도 같으면 위에 나온 글을 전산 담당 선생님께 보여 주세요.' -ForegroundColor Yellow
  Stop-Install '처리 엔진 점검에 실패했습니다.'
}
if ($buildDir -ne $pyDir) {
  # 새로 지은 것이 점검을 통과했습니다: 이제 pyrt 로 바꿉니다.
  [IO.File]::WriteAllText((Join-Path $pyNew $pyMark), $PYTHON_VERSION, (New-Object Text.ASCIIEncoding))
  for ($try = 1; $try -le 5 -and (Test-Path -LiteralPath $pyDir); $try++) {
    Remove-Item -LiteralPath $pyDir -Recurse -Force -ErrorAction SilentlyContinue
    if (Test-Path -LiteralPath $pyDir) { Start-Sleep -Seconds 2 }
  }
  if (Test-Path -LiteralPath $pyDir) { Stop-Install '쓰던 처리 엔진 폴더(pyrt)를 바꾸지 못했습니다. PC를 다시 켠 뒤 다시 실행해 주세요.' }
  $moved = $false
  for ($try = 1; $try -le 5 -and -not $moved; $try++) {
    try { Rename-Item -LiteralPath $pyNew -NewName 'pyrt' -ErrorAction Stop; $moved = $true } catch { Start-Sleep -Seconds 2 }
  }
  if (-not $moved) { Stop-Install '처리 엔진 폴더(pyrt)를 만들지 못했습니다. 백신 프로그램이 검사 중일 수 있습니다. 잠시 뒤 다시 실행해 주세요.' }
  $probe = Invoke-Start $python $pyQuiet -Ok
  if ($probe.Blocked -or -not $probe.Started) { Stop-NotRunning $python $probe '처리 엔진(python.exe)을' }
  if ($probe.Code -ne 0) { Stop-Install '처리 엔진을 실행하지 못했습니다. 잠시 뒤 다시 실행해 주세요.' }
}
$env:TEMP = $savedTemp[0]
$env:TMP = $savedTemp[1]
Note '처리 엔진 점검 통과'

# ---------------------------------------------------------------------------------------
Step '5/6  AI 모델 (누끼 따기 224MB + 컬러링 도안·협동화 179MB)'
# 선 따는 모델·얼굴 찾기 모델은 프로그램 안에 들어 있습니다. 여기서는 큰 것 둘만 받습니다.
# 하나씩 따로 받습니다: 하나가 실패해도 다른 하나는 받아 둡니다.
# 오프라인 설치 파일이면 offline\models 의 파일을 검증값을 확인하고 옮겨 둡니다(내려받지 않습니다).
$fetch = Join-Path $program 'backend\tools\fetch_models.py'
if ($NoModel) {
  Note '건너뜁니다. 누끼 따기나 컬러링 도안을 처음 쓸 때 내려받습니다.'
} elseif ($useOffline) {
  $from = Join-Path $offline 'models'
  Invoke-Native { & $python -s -X utf8 $fetch --from $from birefnet_lite }
  if ($LASTEXITCODE -ne 0) { Write-Host '     누끼 따기 모델을 옮기지 못했습니다. 오프라인 설치 파일을 다시 풀어 설치해 주세요. (누끼 따기만 안 됩니다)' -ForegroundColor Yellow }
  Invoke-Native { & $python -s -X utf8 $fetch --from $from isnet }
  if ($LASTEXITCODE -ne 0) { Write-Host '     컬러링 도안 모델을 옮기지 못했습니다. 오프라인 설치 파일을 다시 풀어 설치해 주세요. (컬러링 도안·협동화만 안 됩니다)' -ForegroundColor Yellow }
} else {
  Invoke-Native { & $python -s -X utf8 $fetch birefnet_lite }
  if ($LASTEXITCODE -ne 0) { Write-Host '     지금은 받지 못했습니다. 누끼 따기를 처음 쓸 때 다시 내려받습니다.' -ForegroundColor Yellow }
  Invoke-Native { & $python -s -X utf8 $fetch isnet }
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
Remove-Item -LiteralPath $pyNew -Recurse -Force -ErrorAction SilentlyContinue

# 0.3.1 까지 쓰던 파이썬(venv 와, uv 가 받아 둔 python 폴더)은 이제 쓰지 않습니다: 설치 폴더 안의 그 둘만 지웁니다.
# 자동 업데이트에서는 지우지 않습니다: 새 버전이 켜지지 않으면 이전 프로그램으로 되돌리는데, 그것이 venv 를 씁니다.
# (새 버전이 잘 켜진 뒤에 프로그램이 지웁니다: app/backend.js 의 removeOldRuntime)
# 진짜 폴더일 때만 지웁니다(다른 곳을 가리키는 연결 폴더이면 그대로 둡니다). venv 가 설치 폴더 밖의 파이썬으로
# 만든 것이면(개발용 setup.ps1 이 만든 것: pyvenv.cfg 의 home 이 설치 폴더 밖) 이 설치의 것이 아니므로 그대로 둡니다.
if (-not $Update) {
  foreach ($old in @('venv', 'python')) {
    $oldDir = Join-Path $local $old
    $oldItem = Get-Item -LiteralPath $oldDir -Force -ErrorAction SilentlyContinue
    if (-not $oldItem -or -not $oldItem.PSIsContainer) { continue }
    if ($oldItem.Attributes -band [IO.FileAttributes]::ReparsePoint) { Note "$old 폴더는 다른 곳을 가리키는 연결 폴더라서 그대로 둡니다."; continue }
    if ($old -eq 'venv') {
      $venvHome = ''
      try { $venvHome = [string]((Get-Content -LiteralPath (Join-Path $oldDir 'pyvenv.cfg') -Encoding UTF8 -ErrorAction Stop | Where-Object { $_ -match '^\s*home\s*=' } | Select-Object -First 1) -replace '^\s*home\s*=\s*', '').Trim() } catch { }
      if ($venvHome -and -not $venvHome.StartsWith($local + '\', [StringComparison]::OrdinalIgnoreCase)) { Note 'venv 폴더는 이 설치가 만든 것이 아니라서(개발용) 그대로 둡니다.'; continue }
    }
    Remove-Item -LiteralPath $oldDir -Recurse -Force -ErrorAction SilentlyContinue
    if (-not (Test-Path -LiteralPath $oldDir)) { Note "이전 버전이 쓰던 $old 폴더를 지웠습니다." }
  }
}

$mode = if ($Update) { 'update' } elseif ($useOffline) { 'install (offline package)' } else { 'install' }
Write-InstallCheck $mode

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
  try {
    Start-Process -FilePath $electron -ArgumentList $arguments -WorkingDirectory $program
  } catch {
    if (Test-PolicyError $_) { Stop-Blocked $electron }
    Write-Host '프로그램을 바로 켜지 못했습니다. 바탕화면의 바로가기로 켜 주세요.' -ForegroundColor Yellow
  }
}
exit 0
