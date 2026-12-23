# 써봄 숏폼 움직임 프로그램 설치(현재 사용자, 관리자 권한 불필요). 사용자는 이 파일 하나만 실행한다.
#   설치:   powershell -ExecutionPolicy Bypass -File scripts\install_motion_agent.ps1 -Root D:\prod\motion-agent
#   해제:   powershell -ExecutionPolicy Bypass -File scripts\install_motion_agent.ps1 -Uninstall
# 하는 일: 전용 파이썬 환경과 깊이 모델을 -Root 폴더에 두고, 그 환경의 실행 파일만 고성능(NVIDIA) 그래픽으로 정하고,
#          되는지 시험한 뒤 Windows 로그인 때 창 없이 켜지는 예약 작업을 등록한다. 다시 실행하면 이어서 고친다.
# -Root를 안 주면 지난번 폴더, 처음이면 %LOCALAPPDATA%\blog-auto\motion-agent.
# -ModelFile: 이미 받아 둔 모델(.onnx)을 쓴다. -Yes: 묻지 않는다(모델 해시가 정해져 있을 때만).
param(
    [switch]$Uninstall,
    [string]$Root = "",
    [string]$Python = "",
    [string]$ModelFile = "",
    [switch]$Yes
)

$ErrorActionPreference = "Stop"
$taskName = "blog-auto 움직임 프로그램"
$exeName = "sseobom-motion.exe"
$gpuKey = "HKCU:\Software\Microsoft\DirectX\UserGpuPreferences"
$settingsFile = Join-Path $env:LOCALAPPDATA "blog-auto\motion-agent.json"

# 지난번 설치가 어디였는지(해제·다시 설치 때 쓴다)
$last = $null
if (Test-Path -LiteralPath $settingsFile) {
    try { $last = Get-Content -LiteralPath $settingsFile -Raw -Encoding UTF8 | ConvertFrom-Json } catch { }
}

function Stop-MotionTask {
    if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 3   # 실행기가 꺼지면 묶인 파이썬도 같이 꺼진다(run_motion_agent.ps1)
        return $true
    }
    return $false
}

if ($Uninstall) {
    if (Stop-MotionTask) {
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
        Write-Host "예약 작업을 해제했어요: $taskName"
    } else {
        Write-Host "등록된 예약 작업이 없어요: $taskName"
    }
    if ($last -and $last.exe -and (Test-Path -LiteralPath $gpuKey)) {
        if ((Get-Item -LiteralPath $gpuKey).GetValueNames() -contains $last.exe) {
            Remove-ItemProperty -LiteralPath $gpuKey -Name $last.exe
            Write-Host "그래픽 고정을 되돌렸어요: $($last.exe)"
        }
    }
    if ($last -and $last.root) {
        # 파일은 지우지 않는다(서버 노트북에서는 폴더 지우기를 스크립트에 맡기지 않는다)
        Write-Host "파일은 그대로 두었어요. 필요 없으면 이 폴더를 직접 지우세요: $($last.root)"
    }
    return
}

$repo = Split-Path -Parent $PSScriptRoot
$motion = Join-Path $PSScriptRoot "motion"
if (-not $Root) {
    if ($last -and $last.root) { $Root = $last.root } else { $Root = Join-Path $env:LOCALAPPDATA "blog-auto\motion-agent" }
}
$Root = [IO.Path]::GetFullPath($Root).TrimEnd('\', '/')   # 끝에 \가 남으면 예약 작업의 따옴표가 깨진다
if ($Root.Length -le 3) { throw "드라이브 맨 위에는 둘 수 없어요. 폴더를 정해 주세요(예: -Root D:\prod\motion-agent)." }
$mark = Join-Path $Root "motion-requirements.txt"   # 이 프로그램이 만든 폴더라는 표시이자, 깔아 둔 패키지 목록
$ours = (Test-Path -LiteralPath $mark) -or -not (Test-Path -LiteralPath (Join-Path $Root "venv"))   # venv를 비워도 되는 폴더인가
if ((Test-Path -LiteralPath $Root) -and @(Get-ChildItem -LiteralPath $Root -Force).Count -gt 0 -and
    -not (Test-Path -LiteralPath $mark) -and -not (Test-Path -LiteralPath (Join-Path $Root "venv\pyvenv.cfg"))) {
    throw "$Root 에 다른 파일이 있어요. 덮어쓰지 않게 멈췄어요. 빈 폴더나 새 폴더를 정해 주세요."
}
$venv = Join-Path $Root "venv"
$exe = Join-Path $venv "Scripts\$exeName"
$modelTarget = Join-Path $Root "model\depth.onnx"
$model = Get-Content -LiteralPath (Join-Path $motion "model.json") -Raw -Encoding UTF8 | ConvertFrom-Json

function Test-Venv {
    # 만들다 끊기면 pyvenv.cfg만 있고 pip이 없다. pip의 RECORD는 설치가 끝날 때 쓰여, 이것까지 있어야 다 된 것이다
    if (-not (Test-Path -LiteralPath (Join-Path $venv "pyvenv.cfg"))) { return $false }
    $site = Join-Path $venv "Lib\site-packages"
    if (-not (Test-Path -LiteralPath (Join-Path $site "pip"))) { return $false }
    $info = @(Get-ChildItem -LiteralPath $site -Filter "pip-*.dist-info" -ErrorAction SilentlyContinue)
    return ($info.Count -gt 0 -and (Test-Path -LiteralPath (Join-Path $info[0].FullName "RECORD")))
}

# ---- 파이썬 3.12 찾기
function Test-Python([string[]]$Command) {
    # 3.12 64비트면 그 파이썬의 (원본 폴더)를 돌려준다
    $code = "import sys,struct;print('%d.%d|%d|%s'%(sys.version_info[0],sys.version_info[1],struct.calcsize('P')*8,sys.base_prefix))"
    $rest = @($Command | Select-Object -Skip 1)
    try { $answer = & $Command[0] @rest -c $code } catch { return "" }
    if ($LASTEXITCODE -ne 0 -or -not $answer) { return "" }
    $parts = "$answer".Split("|")
    if ($parts[0] -eq "3.12" -and $parts[1] -eq "64") { return $parts[2] }
    return ""
}
$found = $null
$base = ""
$choices = @()
if ($Python) { $choices += , @($Python) }
else {
    if (Get-Command py -ErrorAction SilentlyContinue) { $choices += , @("py", "-3.12") }
    if (Get-Command python -ErrorAction SilentlyContinue) { $choices += , @("python") }
}
foreach ($choice in $choices) {
    $base = Test-Python $choice
    if ($base) { $found = $choice; break }
}
if (-not $found) { throw "Python 3.12(64비트)를 찾지 못했어요. python.org에서 3.12를 설치하거나 -Python 경로를 넘겨 주세요." }

# ---- 무엇을 할지 보여 주고 묻기
$sizeText = if ($model.size) { "{0:N0} 바이트" -f [long]$model.size } else { "약 100MB(정해 둔 값 없음)" }
$hashText = if ($model.sha256) { $model.sha256 } else { "정해 둔 값 없음 · 받은 뒤 값을 보여 드리고 여쭤봐요" }
Write-Host ""
Write-Host "써봄 숏폼 움직임 프로그램을 설치해요."
Write-Host "  둘 곳:        $Root  (파이썬 환경·모델·임시 파일, 약 700MB)"
Write-Host "  파이썬:       $base"
Write-Host "  받을 패키지:  scripts\motion\requirements.txt (PyPI, 버전·해시 고정)"
Write-Host "  깊이 모델:    $($model.name), $($model.license)"
if ($ModelFile) { Write-Host "    가져올 파일: $ModelFile" } else { Write-Host "    출처:       $($model.url)" }
Write-Host "    크기:       $sizeText"
Write-Host "    sha256:     $hashText"
Write-Host "  그래픽:       $exeName 하나만 '고성능'으로(사용자 설정, 다른 프로그램은 그대로)"
Write-Host "  예약 작업:    $taskName (로그인 때 창 없이)"
Write-Host ""
if (-not $Yes) {
    if ((Read-Host "진행할까요? (y/N)") -notmatch '^[yY]') { Write-Host "그만뒀어요. 바뀐 것은 없어요."; return }
}

$drive = New-Object IO.DriveInfo ([IO.Path]::GetPathRoot($Root))
if ($drive.AvailableFreeSpace -lt 2GB) { throw "$($drive.Name) 드라이브 여유가 2GB보다 적어요. -Root로 다른 드라이브를 골라 주세요." }
Write-Host "끝날 때까지 이 창을 닫지 마세요(5~10분). 닫으면 쓰던 프로그램이 꺼진 채 남아요."
Write-Host "실수로 닫았으면 이 파일을 다시 실행하면 이어서 해요."
$wasOn = Stop-MotionTask
try {
    New-Item -ItemType Directory -Force -Path $Root, (Join-Path $Root "model") | Out-Null
    if (-not (Test-Path -LiteralPath $mark)) { New-Item -ItemType File -Path $mark | Out-Null }

    # ---- 전용 환경
    if (-not (Test-Venv)) {
        $rest = @($found | Select-Object -Skip 1)
        if (Test-Path -LiteralPath $venv) {
            if ((Get-Item -LiteralPath $venv -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "$venv 가 다른 폴더로 이어져 있어요. 그쪽을 건드리지 않게 멈췄어요."
            }
            Write-Host "만들다 만 파이썬 환경이 있어 이어서 만드는 중..."
        } else {
            Write-Host "전용 파이썬 환경을 만드는 중..."
        }
        & $found[0] @rest -m venv $venv
        if ($LASTEXITCODE -ne 0 -or -not (Test-Venv)) {
            if (-not $ours) { throw "$venv 를 이 프로그램이 만들었는지 알 수 없어 비우지 않고 멈췄어요. -Root로 새 폴더를 정해 주세요." }
            # 이어서 안 되면 비우고 새로. 비우는 곳은 이 설치가 만든 -Root 아래 venv 폴더 하나뿐이다
            Write-Host "이어서 만들지 못해 이 폴더만 비우고 새로 만드는 중: $venv"
            & $found[0] @rest -m venv --clear $venv
            if ($LASTEXITCODE -ne 0 -or -not (Test-Venv)) { throw "파이썬 환경을 만들지 못했어요(코드 $LASTEXITCODE). 백신이 막는지 확인하고 다시 실행해 주세요." }
        }
    }
    # venv의 python.exe는 원본 파이썬을 다시 띄우는 실행기라, 거기에 그래픽 설정을 해도 원본(PC의 모든 파이썬)이 그린다.
    # 원본 실행 파일과 DLL을 이름을 바꿔 복사하면 그 파일이 직접 돌아, 이 프로그램만 고성능 그래픽으로 정할 수 있다.
    Copy-Item -LiteralPath (Join-Path $base "python.exe") -Destination $exe -Force
    foreach ($dll in @("python3.dll", "python312.dll", "vcruntime140.dll", "vcruntime140_1.dll")) {
        $from = Join-Path $base $dll
        if (Test-Path -LiteralPath $from) { Copy-Item -LiteralPath $from -Destination (Join-Path $venv "Scripts\$dll") -Force }
    }
    $real = & $exe -c "import ctypes;b=ctypes.create_unicode_buffer(32768);ctypes.windll.kernel32.GetModuleFileNameW(None,b,32768);print(b.value)"
    if ($LASTEXITCODE -ne 0 -or -not $real) { throw "전용 실행 파일이 돌지 않아요: $exe" }
    if ($real -ne $exe) { throw "전용 실행 파일이 다른 파이썬을 띄워요($real). 메인에게 이 문구를 알려 주세요." }

    Write-Host "패키지를 받는 중..."
    & $exe -m pip install --disable-pip-version-check --quiet --no-cache-dir --only-binary=:all: --require-hashes -r (Join-Path $motion "requirements.txt")
    if ($LASTEXITCODE -ne 0) { throw "패키지 설치 실패(코드 $LASTEXITCODE). 인터넷 연결을 확인하고 다시 실행해 주세요." }

    # 무엇을 깔았는지 남긴다: 나중에 목록이 바뀌면 프로그램이 로그로 알려 준다
    Copy-Item -LiteralPath (Join-Path $motion "requirements.txt") -Destination $mark -Force

    # ---- 모델: 크기와 sha256이 맞을 때만 제자리에 둔다
    function Test-Model([string]$Path) {
        $size = (Get-Item -LiteralPath $Path).Length
        $hash = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLower()
        Write-Host ("  받은 모델: {0:N0} 바이트, sha256 {1}" -f $size, $hash)
        if ($model.sha256) {
            if ($hash -ne $model.sha256.ToLower() -or ($model.size -and $size -ne [long]$model.size)) {
                Write-Host "  정해 둔 값과 달라요. 쓰지 않아요."
                return $false
            }
            Write-Host "  정해 둔 값과 같아요."
            return $true
        }
        return ((Read-Host "  정해 둔 값이 없어요. 메인이 알려 준 sha256과 같나요? (y/N)") -match '^[yY]')
    }
    $haveModel = $false
    if ((Test-Path -LiteralPath $modelTarget) -and -not $ModelFile) {
        Write-Host "모델이 이미 있어요."
        $haveModel = if ($model.sha256) { Test-Model $modelTarget } else { $true }
    }
    if (-not $haveModel) {
        $part = "$modelTarget.part"
        if ($ModelFile) { Copy-Item -LiteralPath $ModelFile -Destination $part -Force }
        else {
            Write-Host "모델을 받는 중..."
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            $ProgressPreference = "SilentlyContinue"   # 진행 막대를 그리면 몇 배 느려진다
            Invoke-WebRequest -Uri $model.url -OutFile $part -UseBasicParsing
        }
        if (-not (Test-Model $part)) {
            Remove-Item -LiteralPath $part -Force
            throw "모델을 확인하지 못해 멈췄어요."
        }
        Move-Item -LiteralPath $part -Destination $modelTarget -Force
    }
} catch {
    if ($wasOn) {
        Start-ScheduledTask -TaskName $taskName
        Write-Host "설치를 마치지 못해, 쓰던 것을 다시 켰어요."
    }
    throw
}

# ---- 이 실행 파일만 고성능 그래픽으로
if (-not (Test-Path -LiteralPath $gpuKey)) { New-Item -Path $gpuKey -Force | Out-Null }
New-ItemProperty -LiteralPath $gpuKey -Name $exe -Value "GpuPreference=2;" -PropertyType String -Force | Out-Null
if ($last -and $last.exe -and $last.exe -ne $exe) {   # 폴더를 옮겨 다시 설치했으면 예전 값은 지운다
    Remove-ItemProperty -LiteralPath $gpuKey -Name $last.exe -ErrorAction SilentlyContinue
}
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $settingsFile) | Out-Null
@{ root = $Root; exe = $exe } | ConvertTo-Json | Set-Content -LiteralPath $settingsFile -Encoding UTF8

# ---- 되는지 시험
Write-Host ""
Write-Host "이 PC에서 되는지 시험하는 중(1~4분)..."
$env:PYTHONDONTWRITEBYTECODE = "1"
& $exe (Join-Path $PSScriptRoot "motion_agent.py") --selftest --state-dir $Root
$test = $LASTEXITCODE
if ($test -notin 0, 3) {
    Write-Host ""
    Write-Host "안 되는 것이 있어 프로그램을 켜지 않았어요. 위 내용을 메인에게 알려 주세요. 고친 뒤 이 파일을 다시 실행하면 돼요."
    exit 1
}

# ---- 예약 작업
$runner = Join-Path $PSScriptRoot "run_motion_agent.ps1"
$taskArgs = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$runner`" -Root `"$Root`""
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $taskArgs -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -StartWhenAvailable
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description "써봄 숏폼: 앱이 맡긴 장면을 이 PC의 그래픽카드로 그리는 프로그램(scripts/motion_agent.py)" -Force | Out-Null

Write-Host ""
$envFile = Join-Path $repo ".env"
if (-not ((Test-Path -LiteralPath $envFile) -and (Select-String -LiteralPath $envFile -Pattern '^TRIAL_AGENT_TOKEN=\s*[^\s"'']{8}' -Quiet))) {
    Write-Host "주의: $envFile 에 TRIAL_AGENT_TOKEN이 없어요(체험단 연결기와 같은 값). 넣으면 5분 안에 저절로 이어져요."
}
Start-ScheduledTask -TaskName $taskName
Write-Host "켰어요."
Write-Host "등록했어요: $taskName (Windows 로그인 때 자동으로 켜져요)"
Write-Host "로그: $(Join-Path $Root 'agent.log') (지금 도는 것은 agent.log.<시각>.tmp)"
if ($test -eq 3) { Write-Host "주의: NVIDIA 그래픽으로 돌지 않아 느려요. 위 안내를 봐 주세요." }
