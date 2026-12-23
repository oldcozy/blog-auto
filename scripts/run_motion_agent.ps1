# 움직임 프로그램 실행기: motion_agent.py를 띄우고, 꺼지면 잠시 뒤 다시 켠다.
# 종료 코드 0(정상)·130(Ctrl+C)이면 다시 켜지 않는다. 75(배포로 코드가 바뀜)면 바로 다시 켠다.
# 2(토큰·주소 설정 오류)거나 motion_agent.py가 없으면(되돌리는 배포) 끝내지 않고 5분마다 다시 본다. 고치면 저절로 이어진다.
# 작업 스케줄러(install_motion_agent.ps1)가 로그인할 때 이 파일을 숨김 창으로 실행한다.
param(
    [Parameter(Mandatory = $true)][string]$Root
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$script = Join-Path $PSScriptRoot "motion_agent.py"
$exe = Join-Path $Root "venv\Scripts\sseobom-motion.exe"
$log = Join-Path $Root "agent.log"
$errLog = Join-Path $Root "agent.err.log"

function Write-RunnerLog([string]$Message) {
    # 기록을 못 써도(디스크 가득 등) 실행기는 계속 돈다
    try {
        Add-Content -LiteralPath $log -Encoding UTF8 -ErrorAction Stop -Value ("{0} 실행기: {1}" -f (Get-Date).ToString("s"), $Message)
    } catch { }
}

if (-not (Test-Path -LiteralPath $exe)) {
    Write-RunnerLog "전용 실행 파일이 없어요: $exe (install_motion_agent.ps1을 다시 실행해 주세요)"
    exit 2
}

# 실행기가 어떻게 꺼지든 프로그램과 그리는 프로세스·ffmpeg까지 같이 꺼지게 Job Object로 묶는다(KILL_ON_JOB_CLOSE).
# 예약 작업 멈춤은 이 PowerShell만 끄므로, 묶지 않으면 남은 프로그램이 잠금을 쥐어 새로 켠 것이 바로 끝난다.
$jobSource = @"
using System;
using System.Runtime.InteropServices;
public static class BlogAutoMotionJob {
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
    static IntPtr job = IntPtr.Zero;
    public static int Bind(IntPtr process) {
        if (job == IntPtr.Zero) {
            IntPtr created = CreateJobObject(IntPtr.Zero, null);
            if (created == IntPtr.Zero) return Marshal.GetLastWin32Error();
            EXTENDED info = new EXTENDED();
            info.Basic.LimitFlags = 0x2000;
            if (!SetInformationJobObject(created, 9, ref info, (uint)Marshal.SizeOf(typeof(EXTENDED))))
                return Marshal.GetLastWin32Error();
            job = created;
        }
        return AssignProcessToJobObject(job, process) ? 0 : Marshal.GetLastWin32Error();
    }
}
"@
$canBind = $true
try { Add-Type -TypeDefinition $jobSource -ErrorAction Stop } catch {
    $canBind = $false
    Write-RunnerLog ("묶기 준비 실패(멈출 때 프로그램이 남을 수 있음): {0}" -f $_)
}

$env:PYTHONDONTWRITEBYTECODE = "1"
$delay = 10
$missing = $false
while ($true) {
    if (-not (Test-Path -LiteralPath $script)) {
        if (-not $missing) { Write-RunnerLog "프로그램 파일이 없음(예전 판으로 되돌린 듯): $script · 5분마다 다시 봄" }
        $missing = $true
        Start-Sleep -Seconds 300
        continue
    }
    $missing = $false
    # 누적 로그가 커지면 한 벌만 남기고 새로 쓴다
    foreach ($file in @($log, $errLog)) {
        try { if ((Test-Path -LiteralPath $file) -and (Get-Item -LiteralPath $file).Length -gt 5MB) { Move-Item -LiteralPath $file -Destination "$file.old" -Force } } catch { }
    }
    $started = Get-Date
    Write-RunnerLog "프로그램 시작"
    $stamp = $started.ToString("yyyyMMddHHmmss")
    try {
        $proc = Start-Process -FilePath $exe -ArgumentList "`"$script`"", "--state-dir", "`"$Root`"" -WorkingDirectory $repo -WindowStyle Hidden -RedirectStandardOutput "$log.$stamp.tmp" -RedirectStandardError "$errLog.$stamp.tmp" -PassThru
    } catch {
        Write-RunnerLog ("프로그램을 띄우지 못함: {0}" -f $_)
        $delay = [Math]::Min($delay * 2, 300)
        Start-Sleep -Seconds $delay
        continue
    }
    $null = $proc.Handle  # Windows PowerShell 5.1: 핸들을 먼저 잡아 두어야 끝난 뒤 ExitCode가 비지 않는다
    if ($canBind) {
        $bindError = [BlogAutoMotionJob]::Bind($proc.Handle)
        if ($bindError -ne 0) { Write-RunnerLog ("묶기 실패(Win32 오류 {0})" -f $bindError) }
    }
    $proc.WaitForExit()
    foreach ($pair in @(@("$log.*.tmp", $log), @("$errLog.*.tmp", $errLog))) {
        foreach ($tmp in @(Get-ChildItem -Path $pair[0] -ErrorAction SilentlyContinue | Sort-Object Name)) {
            try {
                $lines = Get-Content -LiteralPath $tmp.FullName -Encoding UTF8 -ErrorAction Stop
                Remove-Item -LiteralPath $tmp.FullName -Force -ErrorAction Stop
                if ($lines) { $lines | Add-Content -LiteralPath $pair[1] -Encoding UTF8 }
            } catch { }
        }
    }
    $code = $proc.ExitCode
    Write-RunnerLog ("프로그램 종료(코드 {0})" -f $code)
    if ($code -in 0, 130) { break }
    if ($code -eq 2) {
        # 시작한 뒤에 파일이 사라져도 파이썬은 2로 끝난다. 어느 쪽이든 기다렸다 다시 본다
        Write-RunnerLog "설정(.env의 TRIAL_AGENT_TOKEN·주소)을 고치면 저절로 이어짐 · 5분마다 다시 봄"
        Start-Sleep -Seconds 300
        continue
    }
    if ($code -eq 75) { $delay = 10; Start-Sleep -Seconds 2; continue }
    if (((Get-Date) - $started).TotalMinutes -gt 10) { $delay = 10 } else { $delay = [Math]::Min($delay * 2, 300) }
    Start-Sleep -Seconds $delay
}
