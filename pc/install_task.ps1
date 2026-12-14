# 퀀텀의 신 — Windows 작업 스케줄러 등록 (PowerShell 에서 한 번 실행)
#   평일 16:45  pc\run_daily.ps1  (장 마감 후 운용 + 결과 push)
$repo = Split-Path -Parent $PSScriptRoot
$act  = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$repo\pc\run_daily.ps1`"" -WorkingDirectory $repo
$trg  = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At 16:45
$set  = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -ExecutionTimeLimit (New-TimeSpan -Hours 1)
Register-ScheduledTask -TaskName "QuantumGod-Daily" -Action $act -Trigger $trg -Settings $set -Force | Out-Null
Write-Host "등록 완료: 평일 16:45 QuantumGod-Daily. 지금 시험하려면:  Start-ScheduledTask -TaskName QuantumGod-Daily"
