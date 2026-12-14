# 퀀텀의 신 — Windows 작업 스케줄러 등록 (관리자 PowerShell)
#  ① 평일 16:45  run_daily  (신 시리즈 로컬 서버 신호까지 수집 → 결과 push)
#  ② 평일 09:01  run_live   (QG_MODE 에 따라 KIS 모의/실전 주문. 기본은 --dry 계획만)
$repo = "C:\quantum-god"
$py   = (Get-Command python).Source
$a1 = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -Command `"cd $repo; git pull --rebase; & '$py' run_daily.py; git add state docs/data; git commit -m pc-daily; git push`""
$a2 = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -Command `"cd $repo; git pull --rebase; & '$py' run_live.py --dry`""
$t1 = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At 16:45
$t2 = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At 09:01
Register-ScheduledTask -TaskName "QuantumGod-Daily" -Action $a1 -Trigger $t1 -Force
Register-ScheduledTask -TaskName "QuantumGod-Live"  -Action $a2 -Trigger $t2 -Force
Write-Host "등록 완료. 실제 주문을 하려면 QuantumGod-Live 작업에서 --dry 를 지우고 .env 의 QG_MODE 를 바꾸세요."
