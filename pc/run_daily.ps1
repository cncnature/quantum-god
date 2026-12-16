# 퀀텀의 신 — 서버 PC 매일 운용 (작업 스케줄러가 평일 16:45 에 실행)
# 순서: 남은 변경 정리 → 최신 코드 받기 → run_daily → 결과 올리기
# 충돌이 나면 이 PC 의 결과(state, docs/data)를 우선한다.
Set-Location -Path (Split-Path -Parent $PSScriptRoot)
New-Item -ItemType Directory -Force -Path logs | Out-Null
$log = "logs\pc_daily.log"                             # 기록은 저장소 밖(.gitignore)에 — 쓰는 도중 Git 이 막히지 않게
$env:PYTHONUTF8 = "1"                                   # 파이썬 출력도 UTF-8 (한글·기호 저장 오류 방지)
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Run($cmd) {                 # PowerShell 이 Git 의 안내 메시지를 빨간 오류로 표시하지 않도록 cmd 로 실행
    "> $cmd" | Out-File -Append -Encoding utf8 $log
    cmd /c "$cmd 2>&1" | Out-File -Append -Encoding utf8 $log
}

"==== $(Get-Date -Format 'yyyy-MM-dd HH:mm') ====" | Out-File -Append -Encoding utf8 $log
Run "git rm -r -q --cached --ignore-unmatch state/pc_daily.log"
Run "git add -A state docs/data data/short"
Run "git commit -q -m ""pc-local $(Get-Date -Format 'yyyy-MM-dd HH:mm')"""
Run "git pull --rebase --autostash -X theirs"
Run "python tools\import_history.py"      # 신 시리즈 서버 DB 기록을 먼저 반영 (원본)
if (Test-Path "data\short\short.csv.gz") { Run "python tools\backfill_short.py --update" }   # 공매도 잔고 이어 받기 (KRX 로그인 필요)
Run "python run_daily.py"
Run "git add -A state docs/data data/short"
Run "git commit -q -m ""pc-daily $(Get-Date -Format 'yyyy-MM-dd')"""
Run "git pull --rebase --autostash -X theirs"
Run "git push"
"==== 끝 ====" | Out-File -Append -Encoding utf8 $log
