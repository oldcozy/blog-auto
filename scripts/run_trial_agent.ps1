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

function Write-RunnerLog([string]$Message) {
    # 기록을 못 써도(디스크 가득 등) 실행기는 계속 돈다. $ErrorActionPreference가 Stop이라 그냥 두면 여기서 실행기가 끝나
    # 연결기를 다시 켜 줄 것이 없어진다(2026-12-02 서버: C 드라이브 0바이트).
    try {
        Add-Content -Path $log -Encoding UTF8 -ErrorAction Stop -Value ("{0} 실행기: {1}" -f (Get-Date).ToString("s"), $Message)
    } catch { }
}

if (-not $Python) {
    $venv = Join-Path $repo "backend\.venv\Scripts\python.exe"
    if (Test-Path $venv) { $Python = $venv }
    elseif (Get-Command py -ErrorAction SilentlyContinue) { $Python = (Get-Command py).Source }
    elseif (Get-Command python -ErrorAction SilentlyContinue) { $Python = (Get-Command python).Source }
    else { throw "Python을 찾지 못했어요. Python 3.12를 설치하거나 -Python 경로를 넘겨 주세요." }
}

# 실행기가 꺼지면 연결기(python)도 같이 꺼지게 한다. Stop-ScheduledTask는 이 PowerShell만 끄고 자식 python은 남겨,
# 다시 켜면 줄 잠금(lane-*.db) 때문에 새 연결기가 '이미 실행 중'(코드 1)으로 끝났다(2026-11-19 서버 노트북).
# Job Object(KILL_ON_JOB_CLOSE): 이 PowerShell이 어떻게 끝나든 핸들이 닫히면 Windows가 묶인 python을 끈다
# (venv·py 실행기는 진짜 python을 자기 Job으로 묶어 두므로 실행기가 꺼지면 같이 꺼진다).
# SILENT_BREAKAWAY_OK: python이 띄우는 aside exec·Aside 데스크톱 앱은 묶지 않는다(Aside 앱까지 꺼지면 안 됨).
$jobSource = @"
using System;
using System.Runtime.InteropServices;
public static class BlogAutoAgentJob {
    [StructLayout(LayoutKind.Sequential)]
    struct BASIC { public long PerProcessUserTimeLimit; public long PerJobUserTimeLimit; public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize; public UIntPtr MaximumWorkingSetSize; public uint ActiveProcessLimit;
        public UIntPtr Affinity; public uint PriorityClass; public uint SchedulingClass; }
    [StructLayout(LayoutKind.Sequential)]
    struct IO { public ulong a; public ulong b; public ulong c; public ulong d; public ulong e; public ulong f; }
    [StructLayout(LayoutKind.Sequential)]
    struct EXTENDED { public BASIC Basic; public IO Io; public UIntPtr ProcessMemoryLimit; public UIntPtr JobMemoryLimit;
        public UIntPtr PeakProcessMemoryUsed; public UIntPtr PeakJobMemoryUsed; }
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr CreateJobObject(IntPtr attributes, string name);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool SetInformationJobObject(IntPtr job, int infoClass, ref EXTENDED info, uint length);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    const uint KILL_ON_JOB_CLOSE = 0x2000, SILENT_BREAKAWAY_OK = 0x1000;
    static IntPtr job = IntPtr.Zero;
    // 프로세스를 실행기 수명에 묶는다. 0이면 성공, 아니면 Win32 오류 번호
    public static int Bind(IntPtr process) {
        if (job == IntPtr.Zero) {
            IntPtr created = CreateJobObject(IntPtr.Zero, null);
            if (created == IntPtr.Zero) return Marshal.GetLastWin32Error();
            EXTENDED info = new EXTENDED();
            info.Basic.LimitFlags = KILL_ON_JOB_CLOSE | SILENT_BREAKAWAY_OK;
            if (!SetInformationJobObject(created, 9, ref info, (uint)Marshal.SizeOf(typeof(EXTENDED))))
                return Marshal.GetLastWin32Error();
            job = created;  // 실행기가 끝날 때까지 닫지 않는다(닫히면 묶인 연결기가 꺼짐)
        }
        return AssignProcessToJobObject(job, process) ? 0 : Marshal.GetLastWin32Error();
    }
}
"@
$canBind = $true
try { Add-Type -TypeDefinition $jobSource -ErrorAction Stop } catch {
    $canBind = $false
    Write-RunnerLog ("연결기 묶기 준비 실패(멈출 때 python이 남을 수 있음): {0}" -f $_)
}

function Stop-OrphanConnector {
    # 지난 실행기가 강제로 꺼져 남은 연결기만 끈다: 명령줄에 trial_agent.py와 serve가 있는 python 중
    # 부모 프로세스가 이미 없는 것. 터미널에서 직접 띄운 연결기(부모가 살아 있음)는 건드리지 않는다.
    $all = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)
    $byId = @{}
    foreach ($p in $all) { $byId[[int]$p.ProcessId] = $p }
    foreach ($p in $all) {
        if ($p.Name -notin @("python.exe", "pythonw.exe", "py.exe")) { continue }
        $cmd = "$($p.CommandLine)"
        if ($cmd -notlike "*trial_agent.py*" -or $cmd -notmatch '(^|\s)serve(\s|$)') { continue }
        $parent = $byId[[int]$p.ParentProcessId]
        # 부모 번호가 다른 프로세스에 다시 쓰였으면 그 프로세스는 python보다 늦게 시작했다
        $orphan = (-not $parent) -or ($parent.CreationDate -gt $p.CreationDate)
        if (-not $orphan) { continue }
        try {
            Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop
            Write-RunnerLog ("남아 있던 연결기 python(PID {0})을 껐어요" -f $p.ProcessId)
        } catch { }
    }
}

try { Stop-OrphanConnector } catch { }

$delay = 10
while ($true) {
    $started = Get-Date
    Write-RunnerLog ("연결기 시작 ({0})" -f $Python)
    # 실행마다 다른 임시 출력 파일: 연결기가 띄운 자손(Aside 앱 등)이 예전 파일을 잡고 있어도 다음 실행이 막히지 않게
    $stamp = $started.ToString("yyyyMMddHHmmss")
    $outTmp = "$log.$stamp.tmp"
    $errTmp = "$errLog.$stamp.tmp"
    # -Wait는 연결기의 자손까지 기다린다. aside exec가 Aside 데스크톱 앱을 띄우면 그 앱이 자손이 되어, 연결기가 꺼져도
    # 실행기가 앱이 꺼질 때까지 멈춰 있었다(2026-11-19 08:37 회사 PC). -PassThru로 받아 연결기 프로세스만 기다린다.
    try {
        $proc = Start-Process -FilePath $Python -ArgumentList "`"$script`"", "serve" -WorkingDirectory $repo -WindowStyle Hidden -RedirectStandardOutput $outTmp -RedirectStandardError $errTmp -PassThru
    } catch {
        # 띄우지 못함(출력 파일을 못 만듦 등): 실행기를 끝내지 않고 잠시 뒤 다시 해 본다
        Write-RunnerLog ("연결기를 띄우지 못함: {0}" -f $_)
        $delay = [Math]::Min($delay * 2, 300)
        Start-Sleep -Seconds $delay
        continue
    }
    $null = $proc.Handle  # Windows PowerShell 5.1: 핸들을 먼저 잡아 두어야 끝난 뒤 ExitCode가 비지 않는다
    if ($canBind) {
        $bindError = [BlogAutoAgentJob]::Bind($proc.Handle)
        if ($bindError -ne 0) {
            Write-RunnerLog ("연결기 묶기 실패(Win32 오류 {0}, 멈출 때 python이 남을 수 있음)" -f $bindError)
        }
    }
    $proc.WaitForExit()
    # 이번 실행의 출력을 누적 로그에 붙인다(Start-Process는 덮어쓰기만 지원). 지우지 못한 예전 임시 파일도 다음에 다시 붙인다.
    foreach ($pair in @(@("$log.*.tmp", $log), @("$errLog.*.tmp", $errLog))) {
        foreach ($tmp in @(Get-ChildItem -Path $pair[0] -ErrorAction SilentlyContinue | Sort-Object Name)) {
            try {
                $lines = Get-Content $tmp.FullName -Encoding UTF8 -ErrorAction Stop
                Remove-Item $tmp.FullName -Force -ErrorAction Stop
                if ($lines) { $lines | Add-Content -Path $pair[1] -Encoding UTF8 }
            } catch { }
        }
    }
    $code = $proc.ExitCode
    Write-RunnerLog ("연결기 종료(코드 {0})" -f $code)
    if ($code -in 0, 2, 130) { break }
    # 오래 잘 돌다 꺼졌으면 바로, 곧바로 다시 꺼지면 간격을 늘린다(최대 5분).
    if (((Get-Date) - $started).TotalMinutes -gt 10) { $delay = 10 } else { $delay = [Math]::Min($delay * 2, 300) }
    Start-Sleep -Seconds $delay
}
