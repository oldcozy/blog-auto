# 운영 서버(서버 노트북)에 main을 반영한다(docs/SERVER_SETUP.md 10절).
#   반영:      powershell -ExecutionPolicy Bypass -File scripts\server\deploy.ps1
#   작업 안 기다림: ... -NoWait   (진행 중인 Aside 작업이 있어도 바로 반영. 신청이 중간에 끊길 수 있음)
#   새 커밋 없이 다시 띄우기: ... -Force
# 순서: 새 커밋 확인 → 진행 중 작업(체험단 신청·고르기·결과 확인, 쿠팡 가져오기·등록, 초안 작성)이 끝나길 기다림
#       → git pull --ff-only → 바뀐 곳만 다시 빌드·실행 → Windows 쪽 포트 확인(virtioproxy가 옛 컨테이너를 붙잡으면 재시작)
#       → 연결기 코드가 바뀌었으면 연결기 다시 켜기 → 결과 요약.
# 서버 노트북 전용(WSL Ubuntu + Docker Engine, 작업 스케줄러 연결기). 개발 PC에서는 쓰지 않는다.
param(
    [switch]$NoWait,
    [switch]$Force,
    [int]$MaxWaitMinutes = 60
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$taskName = "blog-auto 체험단 연결기"
Set-Location $repo

function Say($msg) { Write-Host ("[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $msg) }

function Invoke-Wsl([string]$cmd) {
    # 저장소 루트에서 sh로 실행하고 출력 줄을 돌려준다.
    # Windows PowerShell 5.1은 네이티브 인자 안의 큰따옴표를 지우므로 명령을 LF 임시 파일로 넘긴다.
    $tmp = Join-Path $env:TEMP ("blog-auto-deploy-" + [guid]::NewGuid().ToString("N") + ".sh")
    [IO.File]::WriteAllText($tmp, ($cmd -replace "`r", "") + "`n", (New-Object Text.UTF8Encoding $false))
    $full = (Resolve-Path $tmp).Path
    $wslPath = "/mnt/" + $full.Substring(0, 1).ToLower() + ($full.Substring(2) -replace '\\', '/')
    try {
        $prev = $ErrorActionPreference; $ErrorActionPreference = "Continue"
        $out = & wsl.exe -d Ubuntu -u root --cd $repo -- sh $wslPath 2>&1
        $ErrorActionPreference = $prev
    } finally {
        [IO.File]::Delete($tmp)
    }
    return ($out | ForEach-Object { "$_" })
}

function Get-BusyJobs {
    # 지금 Aside·워커가 하고 있는 일의 수. DB를 못 읽으면 -1
    $sql = "select (select count(*) from trial_executions where status in ('running','applying'))" +
           " + (select count(*) from trial_picks where status='running')" +
           " + (select count(*) from trial_checks where status='running')" +
           " + (select count(*) from review_syncs where status='running')" +
           " + (select count(*) from product_reviews where status='posting' and claim_token<>'')" +
           " + (select count(*) from posts where status='generating')"
    $cmd = "docker compose exec -T postgres sh -c 'psql -U `"`$POSTGRES_USER`" -d `"`$POSTGRES_DB`" -tA' <<'SQL'`n$sql;`nSQL"
    $res = Invoke-Wsl $cmd | Where-Object { $_ -match '^\s*\d+\s*$' } | Select-Object -First 1
    if ($null -eq $res) { return -1 }
    return [int]$res.Trim()
}

function Test-Port([int]$port, [string]$path) {
    try {
        $code = & curl.exe -s -o NUL -m 5 -w "%{http_code}" "http://127.0.0.1:$port$path"
        return ($code -match '^[23]\d\d$')
    } catch { return $false }
}

function Wait-Port([int]$port, [string]$path, [string]$service) {
    # 60초 안에 Windows 쪽에서 응답이 없으면 그 컨테이너를 재시작하고 다시 60초 본다
    for ($round = 1; $round -le 2; $round++) {
        for ($i = 0; $i -lt 30; $i++) {
            if (Test-Port $port $path) { return $true }
            Start-Sleep -Seconds 2
        }
        if ($round -eq 1) {
            Say "Windows에서 ${port}번이 응답하지 않아요 → $service 재시작(virtioproxy 포트 다시 잡기)"
            Invoke-Wsl "docker compose restart $service" | Out-Null
        }
    }
    return $false
}

function Restart-Connector {
    $task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if (-not $task) { Say "연결기 작업이 등록돼 있지 않아요(건너뜀)"; return }
    if ($task.State -eq "Disabled") { Say "연결기 작업이 '사용 안 함'이라 다시 켜지 않아요"; return }
    Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    # Stop-ScheduledTask는 python 연결기를 끄지 못한다(남으면 단일 실행 잠금 때문에 새 연결기가 바로 끝남)
    Get-CimInstance Win32_Process -Filter "Name='python.exe' or Name='py.exe'" |
        Where-Object { $_.CommandLine -like "*trial_agent.py*serve*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 3
    Start-ScheduledTask -TaskName $taskName
    Start-Sleep -Seconds 10
    $alive = Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like "*trial_agent.py*serve*" }
    if ($alive) { Say "연결기 다시 켬" } else { Say "⚠ 연결기가 떠 있지 않아요: %LOCALAPPDATA%\blog-auto\trial-agent\connector.log 확인" }
}

# 1. 새 커밋 확인
$dirty = git status --porcelain --untracked-files=no
if ($dirty) { throw "서버 저장소에 커밋 안 된 변경이 있어요. 서버에서는 고치지 않는다(개발 PC에서 고쳐 push): `n$dirty" }
git fetch -q origin
$old = (git rev-parse HEAD).Trim()
$new = (git rev-parse origin/main).Trim()
if ($old -eq $new -and -not $Force) { Say "이미 최신이에요 ($($old.Substring(0,7)))"; exit 0 }
if ($old -ne $new) {
    Say "받을 커밋:"
    git log --oneline "$old..$new" | ForEach-Object { Write-Host "   $_" }
}

# 2. 진행 중 작업 기다리기
if (-not $NoWait) {
    $deadline = (Get-Date).AddMinutes($MaxWaitMinutes)
    while ($true) {
        $busy = Get-BusyJobs
        if ($busy -eq 0) { break }
        if ($busy -lt 0) { Say "DB에서 진행 중 작업 수를 못 읽었어요(앱이 꺼져 있으면 그대로 진행)"; break }
        if ((Get-Date) -gt $deadline) { throw "진행 중 작업 $busy개가 ${MaxWaitMinutes}분 안에 끝나지 않았어요. 나중에 다시 하거나 -NoWait" }
        Say "진행 중 작업 ${busy}개 → 끝나길 기다려요(30초마다 확인)"
        Start-Sleep -Seconds 30
    }
}

# 3. 받기
if ($old -ne $new) { git pull -q --ff-only origin main }
$changed = @()
if ($old -ne $new) { $changed = git diff --name-only $old $new }
$appChanged = $Force -or [bool]($changed | Where-Object { $_ -match '^(backend/|frontend/|docker-compose[^/]*\.yml$|\.dockerignore$)' })
$agentChanged = [bool]($changed | Where-Object { $_ -match '^scripts/[^/]+\.(py|ps1)$' -and $_ -notmatch '^scripts/server/' })

# 4. 앱 다시 빌드·실행
if ($appChanged) {
    Say "앱 다시 빌드·실행(docker compose up -d --build)"
    $out = Invoke-Wsl "docker compose up -d --build 2>&1 | tail -15"
    $out | ForEach-Object { Write-Host "   $_" }
} else {
    Say "앱 코드 변경 없음(빌드 건너뜀)"
}

# 5. 확인: Windows 쪽 포트(연결기 8000, Tailscale·터널 3000)
$okBackend = Wait-Port 8000 "/health" "backend"
$okFrontend = Wait-Port 3000 "/" "frontend"
$ps = Invoke-Wsl "docker compose ps --format '{{.Name}} {{.Status}}'"
$ps | ForEach-Object { Write-Host "   $_" }

# 6. 연결기
if ($agentChanged -or $Force) { Restart-Connector } else { Say "연결기 코드 변경 없음" }

# 7. 요약
$head = (git rev-parse --short HEAD).Trim()
if ($okBackend -and $okFrontend) {
    Say "반영 끝: $head · 백엔드·프런트 응답 OK"
} else {
    Say "⚠ 반영은 했지만 응답 확인 실패: 백엔드=$okBackend 프런트=$okFrontend (docker compose logs 확인)"
    exit 1
}
