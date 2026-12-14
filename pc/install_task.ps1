# 퀀텀의 신 — Windows 작업 스케줄러 등록 (PowerShell 에서 한 번 실행)
#   평일 16:45  pc\run_daily.ps1          (장 마감 후 운용 + 결과 push)
#   평일 20:05  pc\run_hyean.ps1 evening  (혜안 저녁 판정 — 넥스트 애프터마켓 20:00 종료 직후)
#   평일 07:30  pc\run_hyean.ps1 morning  (혜안 아침 확인 — 밤사이 바뀐 점만 알림)
$repo = Split-Path -Parent $PSScriptRoot
$act  = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$repo\pc\run_daily.ps1`"" -WorkingDirectory $repo
$trg  = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At 16:45
$set  = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -ExecutionTimeLimit (New-TimeSpan -Hours 3)
Register-ScheduledTask -TaskName "QuantumGod-Daily" -Action $act -Trigger $trg -Settings $set -Force | Out-Null
$days = "Monday","Tuesday","Wednesday","Thursday","Friday"
$set2 = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -ExecutionTimeLimit (New-TimeSpan -Hours 1)
foreach ($m in @(@{n="QuantumGod-Hyean-Evening"; mode="evening"; at="20:05"}, @{n="QuantumGod-Hyean-Morning"; mode="morning"; at="07:30"})) {
    $a = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$repo\pc\run_hyean.ps1`" -Mode $($m.mode)" -WorkingDirectory $repo
    $tr = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $days -At $m.at
    Register-ScheduledTask -TaskName $m.n -Action $a -Trigger $tr -Settings $set2 -Force | Out-Null
}
Write-Host "등록 완료: 평일 16:45 QuantumGod-Daily / 20:05 QuantumGod-Hyean-Evening / 07:30 QuantumGod-Hyean-Morning"
Write-Host "지금 시험하려면:  Start-ScheduledTask -TaskName QuantumGod-Hyean-Evening"
