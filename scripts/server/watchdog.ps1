# 써봄 서버 감시(작업 스케줄러 "WSL 시작"이 5분마다 실행). 2026-11-24 인계 기록 17-5.
# 1) WSL이 응답하지 않으면(메모리 부족 뒤 0x80072745처럼 굳은 상태) wsl --shutdown 후 다시 켠다.
# 2) 백엔드 /health가 3분 넘게 응답하지 않으면 같은 방법으로 다시 켠다.
# 3) 체험단 연결기 작업이 꺼져 있으면 켠다.
# 파일을 지우거나 옮기지 않는다. 기록은 %LOCALAPPDATA%\blog-auto\watchdog.log 에 덧붙인다(1MB 넘으면 새로 시작).
$ErrorActionPreference = 'Continue'
$logDir = Join-Path $env:LOCALAPPDATA 'blog-auto'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir 'watchdog.log'
$state = Join-Path $logDir 'watchdog.state'
function Say($m) {
    if ((Test-Path $log) -and (Get-Item $log).Length -gt 1MB) { Set-Content -Path $log -Value '' -Encoding utf8 }
    Add-Content -Path $log -Value ("{0} {1}" -f (Get-Date -Format 's'), $m) -Encoding utf8
}
$health = 'http://100.118.184.104:8000/health'

function Test-Wsl {
    $job = Start-Job { wsl.exe -d Ubuntu --exec /bin/true; $LASTEXITCODE }
    if (Wait-Job $job -Timeout 60) { $code = Receive-Job $job; Remove-Job $job -Force; return ($code -eq 0) }
    Stop-Job $job; Remove-Job $job -Force; return $false
}
function Test-Health {
    try { (Invoke-WebRequest -UseBasicParsing -TimeoutSec 10 $health).StatusCode -eq 200 } catch { $false }
}
function Restart-Wsl($why) {
    Say "WSL 다시 켬: $why"
    wsl.exe --shutdown
    Start-Sleep 10
    wsl.exe -d Ubuntu --exec /bin/true
    Set-Content -Path $state -Value '' -Encoding utf8
}

if (-not (Test-Wsl)) {
    Restart-Wsl 'WSL 응답 없음'
} elseif (Test-Health) {
    Set-Content -Path $state -Value '' -Encoding utf8
} else {
    $since = (Get-Content $state -ErrorAction SilentlyContinue | Select-Object -First 1)
    if (-not $since) { Set-Content -Path $state -Value (Get-Date -Format 's') -Encoding utf8; Say '백엔드 응답 없음(지켜봄)' }
    elseif ((Get-Date) - [datetime]$since -gt (New-TimeSpan -Minutes 3)) {
        # 컨테이너만 다시 띄워 보고, 그래도 안 되면 다음 회차에 WSL을 다시 켠다
        if ((Get-Date) - [datetime]$since -gt (New-TimeSpan -Minutes 12)) { Restart-Wsl '백엔드 12분 넘게 응답 없음' }
        else { Say '백엔드 3분 넘게 응답 없음 → 컨테이너 다시 띄움'; wsl.exe -d Ubuntu -u root --cd /mnt/d/prod/app -- docker compose up -d | Out-Null; wsl.exe -d Ubuntu -u root --cd /mnt/d/prod/app -- docker compose restart backend | Out-Null }
    }
}

$agent = Get-ScheduledTask -TaskName 'blog-auto 체험단 연결기' -ErrorAction SilentlyContinue
if ($agent -and $agent.State -ne 'Running') { Say '연결기 꺼져 있음 → 켬'; Start-ScheduledTask -TaskName 'blog-auto 체험단 연결기' }
