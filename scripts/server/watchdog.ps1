# 써봄 서버 감시(작업 스케줄러 "WSL 시작"이 5분마다 실행). 2026-11-24 인계 기록 17-5.
# 1) WSL이 응답하지 않으면(메모리 부족 뒤 0x80072745처럼 굳은 상태) wsl --shutdown 후 다시 켠다.
# 2) 백엔드 /health가 3분 넘게 응답하지 않으면 같은 방법으로 다시 켠다.
# 3) 체험단 연결기 작업이 꺼져 있으면 켠다.
# 4) 회차마다 메모리 한 줄을 memory.log에 남긴다(2026-11-26: 11-21 메모리 부족 때 무엇이 다 썼는지 기록이 없었음).
#    커밋이 한도의 90%를 넘으면 watchdog.log에도 남긴다(1시간에 한 번).
# 이 스크립트의 기록 파일(%LOCALAPPDATA%\blog-auto 아래) 말고는 파일을 지우거나 옮기지 않는다.
# watchdog.log는 덧붙이고 1MB 넘으면 새로 시작, memory.log는 1MB 넘으면 memory.prev.log로 바꿔 둔다(약 2주치씩).
# 2026-12-02: 11-29 서버에서 WMI(Get-CimInstance)가 끝나지 않아 맨 먼저 하던 메모리 기록에서 감시 전체가 멈췄다
# (인계 기록 18-9). 그래서 어느 단계도 끝없이 기다리지 않게 했다.
#   - 메모리 기록은 따로 띄운 PowerShell(-MemoryOnly)이 한다. 시작할 때 띄워 두고(굳은 순간의 메모리를 남기려고)
#     감시가 끝난 뒤 30초 안에 안 끝나면 끝낸다. 감시는 그것을 기다리지 않는다.
#   - wsl.exe·docker 호출은 시간 제한을 두고 실행한다(Invoke-Limited).
#   - 연결기 작업은 WMI를 거치는 Get-ScheduledTask 대신 작업 스케줄러 COM(Schedule.Service)으로 본다.
#   - 한 회차는 가장 길어도 4분 안에 끝난다. 작업 "WSL 시작"의 실행 시간 제한은 5분으로 둔다(굳은 회차가 다음 회차를 막지 않게).
param([switch]$MemoryOnly)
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
$memLog = Join-Path $logDir 'memory.log'
$memWarn = Join-Path $logDir 'memory.warn'

function Format-GB($bytes) { '{0:N1}GB' -f ($bytes / 1GB) }

# 예: 2026-11-26T12:00:00 램 여유 3.2GB/11.9GB · 커밋 14.1GB/26.0GB(54%) · WSL 3.8GB · 프로세스 밖 2.1GB(커널 풀 1.5GB) · 커밋 상위: Aside 1.8GBx23, chrome 0.9GBx15, …(x 뒤는 프로세스 수) · 핸들 상위: System 250000, Aside 41000, …
# 프로세스 밖 = 커밋 사용 − 모든 프로세스 개인 메모리 − 커널 풀(공유 메모리 영역 등, 어느 프로세스에도 안 잡히는 커밋)
# 커밋(PrivateMemorySize)은 '가상 메모리 부족'의 기준이고, WSL(vmmemWSL)은 커밋에 안 잡혀 작업 집합으로 따로 적는다.
function Write-MemoryLine {
    $os = Get-CimInstance Win32_OperatingSystem
    $free = [double]$os.FreePhysicalMemory * 1KB
    $total = [double]$os.TotalVisibleMemorySize * 1KB
    $limit = [double]$os.TotalVirtualMemorySize * 1KB
    $used = $limit - [double]$os.FreeVirtualMemory * 1KB
    $pct = [int](100 * $used / $limit)
    $procs = Get-Process
    $wsl = ($procs | Where-Object { $_.ProcessName -like 'vmmem*' } | Measure-Object WorkingSet64 -Sum).Sum
    $top = $procs | Where-Object { $_.ProcessName -notlike 'vmmem*' } | Group-Object ProcessName | ForEach-Object {
        [pscustomobject]@{ Name = $_.Name; Count = $_.Count; Bytes = ($_.Group | Measure-Object PrivateMemorySize64 -Sum).Sum }
    } | Sort-Object Bytes -Descending | Select-Object -First 8
    $names = ($top | ForEach-Object { '{0} {1}x{2}' -f $_.Name, (Format-GB $_.Bytes), $_.Count }) -join ', '
    # 2026-11-27 서버: 커밋 38GB 중 프로세스 개인 메모리 합 9.5GB + 커널 풀 1.5GB뿐, 약 27GB가 어느 프로세스에도 안 잡힘
    # (공유 메모리 영역·예약만 된 커밋으로 보임, 인계 기록 18-6). 그 크기와 핸들 많은 프로그램을 남겨 언제 늘어나는지 본다
    $private = ($procs | Measure-Object PrivateMemorySize64 -Sum).Sum
    $perf = Get-CimInstance Win32_PerfRawData_PerfOS_Memory  # Raw: 바이트 값 그대로, Formatted보다 훨씬 빠름
    $pool = [double]$perf.PoolPagedBytes + [double]$perf.PoolNonpagedBytes
    $outside = $used - $private - $pool
    $handles = ($procs | Group-Object ProcessName | ForEach-Object {
        [pscustomobject]@{ Name = $_.Name; Handles = ($_.Group | Measure-Object HandleCount -Sum).Sum }
    } | Sort-Object Handles -Descending | Select-Object -First 3 | ForEach-Object { '{0} {1}' -f $_.Name, $_.Handles }) -join ', '
    $line = '{0} 램 여유 {1}/{2} · 커밋 {3}/{4}({5}%) · WSL {6} · 프로세스 밖 {7}(커널 풀 {8}) · 커밋 상위: {9} · 핸들 상위: {10}' -f (Get-Date -Format 's'),
        (Format-GB $free), (Format-GB $total), (Format-GB $used), (Format-GB $limit), $pct, (Format-GB $wsl),
        (Format-GB $outside), (Format-GB $pool), $names, $handles
    if ((Test-Path $memLog) -and (Get-Item $memLog).Length -gt 1MB) {
        Move-Item -Force -Path $memLog -Destination (Join-Path $logDir 'memory.prev.log')
    }
    Add-Content -Path $memLog -Value $line -Encoding utf8
    if ($pct -ge 90) {
        $last = Get-Content $memWarn -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $last -or ((Get-Date) - [datetime]$last -gt (New-TimeSpan -Hours 1))) {
            Set-Content -Path $memWarn -Value (Get-Date -Format 's') -Encoding utf8
            Say ("메모리 경고: 커밋 {0}% · 커밋 상위: {1}" -f $pct, $names)
        }
    }
}

if ($MemoryOnly) {
    # 따로 띄운 회차: 메모리 한 줄만 남기고 끝낸다(WMI가 굳으면 띄운 쪽이 30초 뒤 끝낸다)
    try { Write-MemoryLine } catch { Say ("메모리 기록 실패: {0}" -f $_.Exception.Message) }
    exit 0
}

function Invoke-Limited([string]$file, [string[]]$arguments, [int]$seconds) {
    # 바깥 프로그램을 시간 제한을 두고 실행한다. 종료 코드를 돌려주고, 시간을 넘기면 끝낸 뒤 $null
    try {
        $p = Start-Process -FilePath $file -ArgumentList $arguments -PassThru -WindowStyle Hidden
        $null = $p.Handle  # 이것을 읽어 둬야 끝난 뒤 ExitCode가 채워진다(Windows PowerShell 5.1)
    } catch { Say ("실행 실패: {0} · {1}" -f $file, $_.Exception.Message); return $null }
    if ($p.WaitForExit($seconds * 1000)) { return $p.ExitCode }
    try { $p.Kill() } catch {}
    Say ("{0}초 넘겨 끝냄: {1} {2}" -f $seconds, $file, ($arguments -join ' '))
    return $null
}

function Test-Wsl { (Invoke-Limited 'wsl.exe' @('-d', 'Ubuntu', '--exec', '/bin/true') 60) -eq 0 }
function Test-Health {
    try { (Invoke-WebRequest -UseBasicParsing -TimeoutSec 10 $health).StatusCode -eq 200 } catch { $false }
}
function Restart-Wsl($why) {
    Say "WSL 다시 켬: $why"
    $null = Invoke-Limited 'wsl.exe' @('--shutdown') 45
    Start-Sleep 10
    $null = Invoke-Limited 'wsl.exe' @('-d', 'Ubuntu', '--exec', '/bin/true') 60
    Set-Content -Path $state -Value '' -Encoding utf8
}
function Invoke-Compose([string[]]$arguments, [int]$seconds) {
    $null = Invoke-Limited 'wsl.exe' (@('-d', 'Ubuntu', '-u', 'root', '--cd', '/mnt/d/prod/app', '--', 'docker', 'compose') + $arguments) $seconds
}
function Start-ConnectorIfStopped {
    # 작업 상태: 1 사용 안 함, 2 대기, 3 준비(꺼져 있음), 4 실행 중. '사용 안 함'은 사람이 꺼 둔 것이라 켜지 않는다
    try {
        $service = New-Object -ComObject Schedule.Service
        $service.Connect()
        $task = $service.GetFolder('\').GetTask('blog-auto 체험단 연결기')
    } catch { return }  # 작업이 없으면 건너뜀
    if ($task.State -eq 3) { Say '연결기 꺼져 있음 → 켬'; $null = $task.Run($null) }
}

# 메모리 기록을 먼저 띄워 둔다(WSL이 굳어 있어도 그 순간의 메모리를 남긴다). 기다리지 않고 감시를 이어 간다
$memory = $null
try {
    $memory = Start-Process -FilePath 'powershell.exe' -PassThru -WindowStyle Hidden -ArgumentList @(
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ('"{0}"' -f $PSCommandPath), '-MemoryOnly')
} catch { Say ("메모리 기록을 띄우지 못함: {0}" -f $_.Exception.Message) }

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
        else { Say '백엔드 3분 넘게 응답 없음 → 컨테이너 다시 띄움'; Invoke-Compose @('up', '-d') 60; Invoke-Compose @('restart', 'backend') 60 }
    }
}

Start-ConnectorIfStopped

# 메모리 기록이 30초 안에 안 끝나면(WMI 응답 없음으로 보임) 끝낸다. 같은 말은 1시간에 한 번만 남긴다
if ($memory -and -not $memory.WaitForExit(30000)) {
    try { $memory.Kill() } catch {}
    $skip = Join-Path $logDir 'memory.skip'
    $last = Get-Content $skip -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $last -or ((Get-Date) - [datetime]$last -gt (New-TimeSpan -Hours 1))) {
        Set-Content -Path $skip -Value (Get-Date -Format 's') -Encoding utf8
        Say '메모리 기록이 30초 안에 끝나지 않아 건너뜀(WMI 응답 없음으로 보임)'
    }
}
