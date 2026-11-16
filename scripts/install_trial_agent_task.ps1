# 체험단 연결기를 Windows 로그인 때 자동 실행하도록 작업 스케줄러에 등록한다(현재 사용자, 관리자 권한 불필요).
#   등록:   powershell -ExecutionPolicy Bypass -File scripts\install_trial_agent_task.ps1
#   해제:   powershell -ExecutionPolicy Bypass -File scripts\install_trial_agent_task.ps1 -Uninstall
#   바로 시작: Start-ScheduledTask -TaskName "blog-auto 체험단 연결기"
# Python 경로를 직접 정하려면 -Python "C:\...\python.exe".
param(
    [switch]$Uninstall,
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"
$taskName = "blog-auto 체험단 연결기"

if ($Uninstall) {
    if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
        Write-Host "등록을 해제했어요: $taskName"
    } else {
        Write-Host "등록된 작업이 없어요: $taskName"
    }
    return
}

$runner = Join-Path $PSScriptRoot "run_trial_agent.ps1"
$taskArgs = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$runner`""
if ($Python) { $taskArgs += " -Python `"$Python`"" }

$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $taskArgs -WorkingDirectory (Split-Path -Parent $PSScriptRoot)
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
# 노트북 배터리에서도 돌고, 시간 제한 없이, 이미 돌고 있으면 새로 띄우지 않는다.
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -StartWhenAvailable
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal `
    -Description "blog-auto 체험단: 앱의 AI 고르기·실제 신청 작업을 Aside로 처리하는 연결기(scripts/trial_agent.py serve)" -Force | Out-Null

Write-Host "등록했어요: $taskName (Windows 로그인 때 자동 실행)"
Write-Host "지금 바로 켜려면: Start-ScheduledTask -TaskName `"$taskName`""
Write-Host "로그: $env:LOCALAPPDATA\blog-auto\trial-agent\connector.log"
Write-Host "주의: 이미 다른 방법으로 연결기가 떠 있으면 단일 실행 잠금 때문에 새 연결기는 바로 끝나요. 하나만 쓰세요."
