# 운영 서버(서버 노트북)에 main을 반영한다(docs/SERVER_SETUP.md 10절).
#   반영:      powershell -ExecutionPolicy Bypass -File scripts\server\deploy.ps1
#   작업 안 기다림: ... -NoWait   (진행 중인 Aside 작업이 있어도 바로 반영. 신청이 중간에 끊길 수 있음)
#   새 커밋 없이 다시 띄우기: ... -Force
#   DB 덤프 건너뛰기: ... -NoBackup   (DB 변경이 들어올 때 빌드 전에 남기는 덤프를 건너뜀)
# 순서: 새 커밋 확인 → 진행 중 작업(Aside 작업, 워커의 글·카드뉴스·검토·첨삭)이 끝나길 기다림
#       → DB 변경이 들어오면 DB 덤프 → 받기(ff만) → 바뀐 곳만 다시 빌드·실행 → 응답 확인
#       → 연결기 코드가 바뀌었으면 연결기 다시 켜기 → 결과 요약.
# 서버 노트북 전용(WSL Ubuntu + Docker Engine, 작업 스케줄러 연결기). 개발 PC에서는 쓰지 않는다.
# 2026-12-02(리팩토링 점검 1절 2·3·7번):
#   - 단계마다 시간 제한을 둔다. 넘기면 어느 단계인지 알리고 멈춘다(11-29 WMI 멈춤 때 10분 넘게 말없이 멈췄다).
#   - 응답 확인은 연결기가 실제로 쓰는 주소(.env의 TRIAL_AGENT_API_BASE)를 먼저 본다. 127.0.0.1은 Aside가 도는 동안
#     거부되는 일이 있어(인계 기록 15-4) 그것만 보던 때 '백엔드=False' 오탐과 불필요한 재시작이 났다.
#   - 진행 중 작업 수는 백엔드 명령(python -m app.ops busy)이 센다(작업 종류는 거기서 관리).
#   - 작업 스케줄러는 COM(Schedule.Service)으로 다룬다(Get-ScheduledTask는 WMI를 거친다).
#   - DB 변경이 들어오면 받기 전에 저장소 옆 backups 폴더에 덤프를 남긴다(새 파일만 만들고 지우지 않는다).
param(
    [switch]$NoWait,
    [switch]$Force,
    [switch]$NoBackup,
    [int]$MaxWaitMinutes = 60
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$taskName = "blog-auto 체험단 연결기"
$lastCode = 0
Set-Location $repo

function Say($msg) { Write-Host ("[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $msg) }

function Format-Arg([string]$value) {
    # Start-Process는 인자를 빈칸으로 이어 붙인다. 빈칸이 든 경로는 따옴표로 감싼다
    if ($value -match '\s') { return '"' + $value + '"' }
    return $value
}

function ConvertTo-WslPath([string]$path) {
    return "/mnt/" + $path.Substring(0, 1).ToLower() + ($path.Substring(2) -replace '\\', '/')
}

function Invoke-Timed([string]$file, [string[]]$arguments, [int]$seconds, [string]$step) {
    # 바깥 프로그램을 시간 제한을 두고 실행하고 출력 줄을 돌려준다(종료 코드는 $script:lastCode).
    # 시간을 넘기면 끝내고 어느 단계인지 알리며 멈춘다.
    $out = Join-Path $env:TEMP ("blog-auto-deploy-" + [guid]::NewGuid().ToString("N") + ".out")
    $err = "$out.err"
    try {
        $p = Start-Process -FilePath $file -ArgumentList $arguments -PassThru -WindowStyle Hidden `
            -RedirectStandardOutput $out -RedirectStandardError $err
        $null = $p.Handle  # 이것을 읽어 둬야 끝난 뒤 ExitCode가 채워진다(Windows PowerShell 5.1)
        if (-not $p.WaitForExit($seconds * 1000)) {
            try { $p.Kill() } catch {}
            throw "'$step' 단계가 ${seconds}초 안에 끝나지 않아 멈췄어요"
        }
        $script:lastCode = $p.ExitCode
        $lines = @()
        foreach ($f in @($out, $err)) {
            if (Test-Path $f) { $lines += @(Get-Content $f -Encoding utf8 | ForEach-Object { "$_" }) }
        }
        return $lines
    } finally {
        foreach ($f in @($out, $err)) { if (Test-Path $f) { [IO.File]::Delete($f) } }
    }
}

function Invoke-Wsl([string]$cmd, [int]$seconds = 120, [string]$step = "WSL 명령") {
    # 저장소 루트에서 sh로 실행하고 출력 줄을 돌려준다.
    # Windows PowerShell 5.1은 네이티브 인자 안의 큰따옴표를 지우므로 명령을 LF 임시 파일로 넘긴다.
    $tmp = Join-Path $env:TEMP ("blog-auto-deploy-" + [guid]::NewGuid().ToString("N") + ".sh")
    [IO.File]::WriteAllText($tmp, ($cmd -replace "`r", "") + "`n", (New-Object Text.UTF8Encoding $false))
    try {
        $wslPath = ConvertTo-WslPath (Resolve-Path $tmp).Path
        return Invoke-Timed "wsl.exe" @("-d", "Ubuntu", "-u", "root", "--cd", (Format-Arg $repo), "--", "sh", (Format-Arg $wslPath)) $seconds $step
    } finally {
        [IO.File]::Delete($tmp)
    }
}

function Get-BusyJobs {
    # 지금 Aside·워커가 하고 있는 일의 수(백엔드 명령 app.ops busy). 못 읽으면 -1
    $cmd = "docker compose exec -T backend python -m app.ops busy 2>/dev/null || docker compose exec -T worker python -m app.ops busy 2>/dev/null"
    $res = Invoke-Wsl $cmd 90 "진행 중 작업 확인" | Where-Object { $_ -match '^\s*\d+\s*$' } | Select-Object -First 1
    if ($null -eq $res) { return -1 }
    return [int]$res.Trim()
}

function Get-AppHosts {
    # Windows에서 앱에 닿는 주소. 연결기가 실제로 쓰는 주소(.env의 TRIAL_AGENT_API_BASE)가 먼저, 그다음 127.0.0.1
    $hosts = @()
    $envFile = Join-Path $repo ".env"
    if (Test-Path $envFile) {
        foreach ($line in (Get-Content $envFile -Encoding utf8)) {
            if ($line -match '^\s*TRIAL_AGENT_API_BASE\s*=\s*["'']?https?://([^/:"''\s]+)') { $hosts += $Matches[1]; break }
        }
    }
    if ($hosts -notcontains "127.0.0.1") { $hosts += "127.0.0.1" }
    return $hosts
}

function Test-App([int]$port, [string]$path) {
    # 응답한 주소를 돌려준다. 어느 주소도 응답하지 않으면 $null
    foreach ($h in $appHosts) {
        try {
            $code = & curl.exe -s -o NUL -m 5 -w "%{http_code}" "http://${h}:$port$path"
            if ($code -match '^[23]\d\d$') { return $h }
        } catch {}
    }
    return $null
}

function Get-ContainerState([string]$service) {
    # 컨테이너 안에서 본 상태. healthcheck가 있으면 healthy·unhealthy·starting, 없으면 running·exited 등. 못 읽으면 ''
    $cmd = ('id=$(docker compose ps -aq SERVICE 2>/dev/null | head -1); [ -n "$id" ] && docker inspect --format ' +
            '''{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}'' "$id"').Replace('SERVICE', $service)
    $res = Invoke-Wsl $cmd 60 "컨테이너 상태 확인" | Where-Object { $_ -match '^\s*[a-z]+\s*$' } | Select-Object -First 1
    if ($null -eq $res) { return "" }
    return $res.Trim()
}

function Wait-App([int]$port, [string]$path, [string]$service) {
    # Windows 쪽에서 앱이 응답하는지 본다(주소 중 하나라도 응답하면 통과, 그 주소를 돌려준다).
    # 60초 동안 어느 주소도 응답하지 않으면 컨테이너 상태를 본다. 컨테이너는 정상인데 밖에서 안 닿을 때만
    # 그 컨테이너를 재시작한다(virtioproxy가 옛 컨테이너 포트를 붙잡은 경우). 그러고 60초 더 본다.
    for ($round = 1; $round -le 2; $round++) {
        for ($i = 0; $i -lt 30; $i++) {
            $via = Test-App $port $path
            if ($via) { return $via }
            Start-Sleep -Seconds 2
        }
        if ($round -eq 1) {
            $state = Get-ContainerState $service
            if ($state -eq "healthy" -or $state -eq "running") {
                Say "$service 컨테이너는 정상($state)인데 Windows에서 ${port}번이 응답하지 않아요 → $service 재시작(virtioproxy 포트 다시 잡기)"
                Invoke-Wsl "docker compose restart $service" 120 "$service 재시작" | Out-Null
            } else {
                Say "$service 컨테이너 상태가 '$state'예요. 재시작하지 않고 60초 더 기다려요(docker compose logs $service 확인)"
            }
        }
    }
    return $null
}

function Backup-Database([string]$label) {
    # DB 변경(마이그레이션)은 백엔드가 시작하면서 자동으로 적용한다. 그 전에 되돌릴 곳을 남긴다.
    # 저장소 옆 backups 폴더(서버는 D:\prod\backups)에 새 파일만 만든다. 자동으로 지우지 않는다.
    $dir = Join-Path (Split-Path -Parent $repo) "backups"
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $file = Join-Path $dir ("before-{0}-{1}.dump" -f $label, (Get-Date -Format "yyyyMMdd-HHmmss"))
    $cmd = ('docker compose exec -T postgres sh -c ''pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc'' > "FILE"').Replace('FILE', (ConvertTo-WslPath $file))
    Invoke-Wsl $cmd 600 "DB 덤프" | Out-Null
    if ($lastCode -ne 0 -or -not (Test-Path $file) -or (Get-Item $file).Length -lt 1024) {
        throw "DB 덤프에 실패했어요($file). 아무것도 받지 않고 멈춰요. 덤프 없이 반영하려면 -NoBackup"
    }
    Say ("DB 덤프를 남겼어요: {0} ({1:N1}MB)" -f $file, ((Get-Item $file).Length / 1MB))
}

function Get-ConnectorTask {
    # 작업 스케줄러 COM. 상태: 1 사용 안 함, 2 대기, 3 준비(꺼져 있음), 4 실행 중. 작업이 없으면 $null
    try {
        $service = New-Object -ComObject Schedule.Service
        $service.Connect()
        return $service.GetFolder('\').GetTask($taskName)
    } catch { return $null }
}

function Invoke-ProcessQuery([string]$script, [string]$step) {
    # 프로세스 명령줄은 WMI로만 볼 수 있다. 따로 띄워 30초를 넘기면 건너뛴다(출력 줄, 못 했으면 $null)
    # 진행 표시(CLIXML)가 출력에 섞이지 않게 끈다
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes("`$ProgressPreference = 'SilentlyContinue'; " + $script))
    try { return ,@(Invoke-Timed "powershell.exe" @("-NoProfile", "-EncodedCommand", $encoded) 30 $step) }
    catch { Say "⚠ $($_.Exception.Message) (WMI 응답 없음으로 보임, 건너뜀)"; return $null }
}

function Restart-Connector {
    $task = Get-ConnectorTask
    if (-not $task) { Say "연결기 작업이 등록돼 있지 않아요(건너뜀)"; return }
    if ($task.State -eq 1) { Say "연결기 작업이 '사용 안 함'이라 다시 켜지 않아요"; return }
    try { $task.Stop(0) } catch {}
    # 작업을 멈춰도 python 연결기가 남으면 단일 실행 잠금 때문에 새 연결기가 바로 끝난다 → 남은 것을 끈다
    $find = "Get-CimInstance Win32_Process -Filter `"Name='python.exe' or Name='py.exe'`" | Where-Object { `$_.CommandLine -like '*trial_agent.py*serve*' }"
    Invoke-ProcessQuery "$find | ForEach-Object { Stop-Process -Id `$_.ProcessId -Force -ErrorAction SilentlyContinue }" "남은 연결기 끄기" | Out-Null
    Start-Sleep -Seconds 3
    $null = $task.Run($null)
    Start-Sleep -Seconds 10
    $alive = Invoke-ProcessQuery "@($find).Count" "연결기 확인"
    if ($null -eq $alive) {
        $state = (Get-ConnectorTask).State
        if ($state -eq 4) { Say "연결기 작업을 다시 켰어요(프로세스는 확인 못 함)" }
        else { Say "⚠ 연결기 작업이 실행 중이 아니에요: %LOCALAPPDATA%\blog-auto\trial-agent\connector.log 확인" }
    } elseif (($alive | Where-Object { $_ -match '^\s*[1-9]\d*\s*$' })) { Say "연결기 다시 켬" }
    else { Say "⚠ 연결기가 떠 있지 않아요: %LOCALAPPDATA%\blog-auto\trial-agent\connector.log 확인" }
}

# 1. 새 커밋 확인
$dirty = git status --porcelain --untracked-files=no
if ($dirty) { throw "서버 저장소에 커밋 안 된 변경이 있어요. 서버에서는 고치지 않는다(개발 PC에서 고쳐 push): `n$dirty" }
# 네트워크가 30초 넘게 멈추면 git이 스스로 그만둔다
git -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=30 fetch -q origin
if ($LASTEXITCODE -ne 0) { throw "git fetch에 실패했어요(네트워크 확인)" }
$old = (git rev-parse HEAD).Trim()
$new = (git rev-parse origin/main).Trim()
if ($old -eq $new -and -not $Force) { Say "이미 최신이에요 ($($old.Substring(0,7)))"; exit 0 }
$changed = @()
if ($old -ne $new) {
    Say "받을 커밋:"
    git log --oneline "$old..$new" | ForEach-Object { Write-Host "   $_" }
    $changed = @(git diff --name-only $old $new)
}

# 2. 진행 중 작업 기다리기
if (-not $NoWait) {
    $deadline = (Get-Date).AddMinutes($MaxWaitMinutes)
    while ($true) {
        $busy = Get-BusyJobs
        if ($busy -eq 0) { break }
        if ($busy -lt 0) { Say "진행 중 작업 수를 못 읽었어요(앱이 꺼져 있거나 예전 버전이면 그대로 진행)"; break }
        if ((Get-Date) -gt $deadline) { throw "진행 중 작업 $busy개가 ${MaxWaitMinutes}분 안에 끝나지 않았어요. 나중에 다시 하거나 -NoWait" }
        Say "진행 중 작업 ${busy}개 → 끝나길 기다려요(30초마다 확인)"
        Start-Sleep -Seconds 30
    }
}

# 3. DB 변경이 들어오면 받기 전에 덤프(실패하면 아무것도 받지 않고 멈춘다)
if ($changed | Where-Object { $_ -match '^backend/alembic/versions/' }) {
    if ($NoBackup) { Say "DB 변경이 있지만 -NoBackup이라 덤프를 건너뛰어요" }
    else { Backup-Database $new.Substring(0, 7) }
}

# 4. 받기(이미 fetch했으므로 네트워크 없이 ff만)
if ($old -ne $new) {
    git merge -q --ff-only origin/main
    if ($LASTEXITCODE -ne 0) { throw "받지 못했어요(ff가 아님). 서버 저장소 상태를 확인해 주세요" }
}
$appChanged = $Force -or [bool]($changed | Where-Object { $_ -match '^(backend/|frontend/|docker-compose[^/]*\.yml$|\.dockerignore$)' })
$agentChanged = [bool]($changed | Where-Object { $_ -match '^scripts/[^/]+\.(py|ps1)$' -and $_ -notmatch '^scripts/server/' })

# 5. 앱 다시 빌드·실행
if ($appChanged) {
    Say "앱 다시 빌드·실행(docker compose up -d --build)"
    $out = Invoke-Wsl "docker compose up -d --build 2>&1 | tail -15" 1800 "앱 빌드·실행"
    $out | ForEach-Object { Write-Host "   $_" }
} else {
    Say "앱 코드 변경 없음(빌드 건너뜀)"
}

# 6. 확인: Windows 쪽에서 응답하는지(연결기 8000, Tailscale·터널 3000)
$appHosts = @(Get-AppHosts)
$viaBackend = Wait-App 8000 "/health" "backend"
$viaFrontend = Wait-App 3000 "/" "frontend"
$ps = Invoke-Wsl "docker compose ps --format '{{.Name}} {{.Status}}'" 60 "컨테이너 목록"
$ps | ForEach-Object { Write-Host "   $_" }

# 7. 연결기
if ($agentChanged -or $Force) { Restart-Connector } else { Say "연결기 코드 변경 없음" }

# 8. 요약
$head = (git rev-parse --short HEAD).Trim()
if ($viaBackend -and $viaFrontend) {
    Say "반영 끝: $head · 백엔드 응답 OK($viaBackend) · 프런트 응답 OK($viaFrontend)"
} else {
    $b = if ($viaBackend) { "OK($viaBackend)" } else { "응답 없음" }
    $f = if ($viaFrontend) { "OK($viaFrontend)" } else { "응답 없음" }
    Say "⚠ 반영은 했지만 응답 확인 실패: 백엔드=$b 프런트=$f · 본 주소: $($appHosts -join ', ') (docker compose logs 확인)"
    exit 1
}
