# 퀀텀의 신 — 서버 PC 매일 운용 (작업 스케줄러가 평일 16:45 에 실행)
# 1) 최신 코드·상태 받기  2) run_daily (로컬 신 시리즈 신호 포함)  3) 결과 올리기
$ErrorActionPreference = "Continue"
Set-Location -Path $PSScriptRoot\..
$log = "state\pc_daily.log"
"==== $(Get-Date -Format 'yyyy-MM-dd HH:mm') ====" | Out-File -Append -Encoding utf8 $log
git pull --rebase -X theirs 2>&1 | Out-File -Append -Encoding utf8 $log
python run_daily.py 2>&1 | Out-File -Append -Encoding utf8 $log
git add state docs/data
git commit -m "pc-daily $(Get-Date -Format 'yyyy-MM-dd')" 2>&1 | Out-File -Append -Encoding utf8 $log
git pull --rebase -X ours 2>&1 | Out-File -Append -Encoding utf8 $log
git push 2>&1 | Out-File -Append -Encoding utf8 $log
