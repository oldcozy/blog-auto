# 체험단 연결기 실행기: trial_agent.py serve를 띄우고, 비정상 종료면 잠시 뒤 다시 켠다.
# 종료 코드 0(정상)·2(토큰·설정 오류)·130(Ctrl+C)이면 다시 켜지 않는다(docs/tasks/trials-agent.md).
# 작업 스케줄러(install_trial_agent_task.ps1)가 로그인할 때 이 파일을 숨김 창으로 실행한다.
param(
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$script = Join-Path $repo "scripts\trial_agent.py"
$logDir = Join-Path $env:LOCALAPPDATA "blog-auto\trial-agent"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir "connector.log"
$errLog = Join-Path $logDir "connector.err.log"

if (-not $Python) {
    $venv = Join-Path $repo "backend\.venv\Scripts\python.exe"
    if (Test-Path $venv) { $Python = $venv }
    elseif (Get-Command py -ErrorAction SilentlyContinue) { $Python = (Get-Command py).Source }
    elseif (Get-Command python -ErrorAction SilentlyContinue) { $Python = (Get-Command python).Source }
    else { throw "Python을 찾지 못했어요. Python 3.12를 설치하거나 -Python 경로를 넘겨 주세요." }
}

$delay = 10
while ($true) {
    $started = Get-Date
    Add-Content -Path $log -Encoding UTF8 -Value ("{0} 실행기: 연결기 시작 ({1})" -f $started.ToString("s"), $Python)
    $proc = Start-Process -FilePath $Python -ArgumentList "`"$script`"", "serve" -WorkingDirectory $repo `
        -WindowStyle Hidden -RedirectStandardOutput "$log.tmp" -RedirectStandardError "$errLog.tmp" -PassThru -Wait
    # 이번 실행의 출력을 누적 로그에 붙인다(Start-Process는 덮어쓰기만 지원).
    foreach ($pair in @(@("$log.tmp", $log), @("$errLog.tmp", $errLog))) {
        if (Test-Path $pair[0]) { Get-Content $pair[0] -Encoding UTF8 | Add-Content -Path $pair[1] -Encoding UTF8; Remove-Item $pair[0] -Force }
    }
    $code = $proc.ExitCode
    Add-Content -Path $log -Encoding UTF8 -Value ("{0} 실행기: 연결기 종료(코드 {1})" -f (Get-Date).ToString("s"), $code)
    if ($code -in 0, 2, 130) { break }
    # 오래 잘 돌다 꺼졌으면 바로, 곧바로 다시 꺼지면 간격을 늘린다(최대 5분).
    if (((Get-Date) - $started).TotalMinutes -gt 10) { $delay = 10 } else { $delay = [Math]::Min($delay * 2, 300) }
    Start-Sleep -Seconds $delay
}
