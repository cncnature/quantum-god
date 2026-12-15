# 퀀텀의 신 — '그 당시' 유니버스(생존편향 제거)로 12년 조건 대탐색 (수동 실행, 한 번이면 됨)
#   pc\run_mine_pit.ps1            # 패널 새로 만들기 + 4가문 탐색 + 심사
#   pc\run_mine_pit.ps1 -SkipPrep  # 패널이 이미 있으면 탐색·심사만
param([switch]$SkipPrep)
Set-Location -Path (Split-Path -Parent $PSScriptRoot)
New-Item -ItemType Directory -Force -Path logs | Out-Null
$env:PYTHONUTF8 = "1"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$log = "logs\mine_pit.log"
$args2 = @("tools\mine_conditions.py", "all", "--universe", "pit")
if ($SkipPrep) { $args2 += "--skip-prep" }
$ErrorActionPreference = "Continue"
python @args2 2>&1 | ForEach-Object { "$_" } | Tee-Object -FilePath $log
if (-not (Test-Path docs\data\mining_pit.json)) { "실패 — 결과 파일이 없습니다. 기록: $log"; exit 1 }
cmd /c "git add docs/data/mining_pit.json 2>&1"
cmd /c "git commit -q -m ""mining pit $(Get-Date -Format 'yyyy-MM-dd HH:mm')"" 2>&1"
cmd /c "git pull --rebase --autostash -X theirs 2>&1"
cmd /c "git push 2>&1"
"끝 — 결과: docs\data\mining_pit.json · 기록: $log"
