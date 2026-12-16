# 퀀텀의 신 — 혜안 차트 판정 (작업 스케줄러가 평일 20:05 저녁 판정, 07:30 아침 확인으로 실행)
#   pc\run_hyean.ps1 evening   또는   pc\run_hyean.ps1 morning
param([string]$Mode = "evening")
# 충돌이 나면 이 PC 의 결과(state, docs/data)를 우선한다.
Set-Location -Path (Split-Path -Parent $PSScriptRoot)
New-Item -ItemType Directory -Force -Path logs | Out-Null
$log = "logs\pc_hyean.log"                             # 기록은 저장소 밖(.gitignore)에 — 쓰는 도중 Git 이 막히지 않게
$env:PYTHONUTF8 = "1"                                   # 파이썬 출력도 UTF-8 (한글·기호 저장 오류 방지)
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Run($cmd) {                 # PowerShell 이 Git 의 안내 메시지를 빨간 오류로 표시하지 않도록 cmd 로 실행
    "> $cmd" | Out-File -Append -Encoding utf8 $log
    cmd /c "$cmd 2>&1" | Out-File -Append -Encoding utf8 $log
}

"==== 혜안 $Mode $(Get-Date -Format 'yyyy-MM-dd HH:mm') ====" | Out-File -Append -Encoding utf8 $log
Run "git rm -r -q --cached --ignore-unmatch state/pc_daily.log"
Run "git add -A state docs/data"
Run "git commit -q -m ""pc-local $(Get-Date -Format 'yyyy-MM-dd HH:mm')"""
Run "git pull --rebase --autostash -X theirs"
Run "python run_hyean.py --mode $Mode"
if ($Mode -eq "evening" -and (Get-Date).DayOfWeek -eq "Friday") {   # 매주 금요일 저녁: 장중 진입 규칙 재검증 (데이터가 쌓일수록 결론이 단단해짐)
    Run "python tools\intraday_flow_test.py"
}
Run "git add -A docs/data state"            # 없는 파일을 지정하면 git add 전체가 실패함 (2026-12-14~17 결과가 한 번씩 늦게 올라간 원인)
Run "git commit -q -m ""pc-hyean-$Mode $(Get-Date -Format 'yyyy-MM-dd')"""
Run "git pull --rebase --autostash -X theirs"
Run "git push"
"==== 끝 ====" | Out-File -Append -Encoding utf8 $log
