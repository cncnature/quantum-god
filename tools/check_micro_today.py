"""오늘 장중 DB 점검 — 거래량 이상치(vol_z) 저장 여부 + 혜안 카드 종목 수집 여부.

  python tools\\check_micro_today.py
"""
import json
import os
import sqlite3
from datetime import datetime

DB = os.environ.get("QG_MICRO_DB", r"C:\kr-stock-server\micro_features.db")
HY = os.environ.get("QG_HYEAN_JSON", r"C:\quantum-god\docs\data\hyean.json")
today = datetime.now().strftime("%Y-%m-%d")
c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)

n, null, big, mx, last = c.execute(
    "select count(*), sum(vol_z is null), sum(abs(vol_z) >= 1), max(vol_z), max(obs_time) from features where obs_date = ?",
    (today,)).fetchone()
print(f"[{today}] 장중 DB 오늘 {n:,}행 · 마지막 저장 {datetime.fromtimestamp(last).strftime('%H:%M') if last else '-'}")
print(f"① 거래량 이상치: 빈 값 {null or 0:,} · |값|≥1 {big or 0:,} · 최대 {round(mx, 2) if mx is not None else '-'}")
print("   → " + ("정상 (실제 값 저장 중)" if (big or 0) > 0 else
               "아직 1 이상 값 없음 — 09:10 이후에도 이러면 서버 로그의 '[pfs] vol_z' 줄 확인"))

try:
    cards = json.load(open(HY, encoding="utf-8"))["cards"]
except Exception as e:
    cards = []
    print(f"② 혜안 파일 읽기 실패: {e}")
if cards:
    print("② 혜안 카드 종목 수집:")
    zero = 0
    for x in cards:
        k = x["code"]
        cnt, t1 = c.execute("select count(*), max(obs_time) from features where obs_date = ? and code = ?",
                            (today, k)).fetchone()
        zero += cnt == 0
        print(f"   {x.get('name', ''):<10} {k}  {cnt}건" + (f" (마지막 {datetime.fromtimestamp(t1).strftime('%H:%M')})" if t1 else ""))
    print("   → " + ("정상" if zero == 0 else f"{zero}종목 0건 — 서버 로그에서 '[qg-hyean]' 줄 확인"))

# ③ 서버 로그에서 패치 흔적 찾기 (오늘 수정된 .log / .txt 파일, 파일당 끝 3MB)
import glob
import time as _t

roots = [r"C:\kr-stock-server"]
marks = ("[qg-hyean]", "[pfs] vol_z", "qg_hyean_watch")
files = []
for r in roots:
    for pat in ("*.log", "logs\\*.log", "logs\\*.txt", "log\\*.log", "*.out", "*.txt"):
        files += glob.glob(os.path.join(r, pat))
files = [f for f in set(files) if _t.time() - os.path.getmtime(f) < 86400]
hits = []
for f in sorted(files, key=os.path.getmtime, reverse=True)[:15]:
    try:
        with open(f, "rb") as fh:
            fh.seek(max(0, os.path.getsize(f) - 3_000_000))
            for line in fh.read().decode("utf-8", "replace").splitlines():
                if any(m in line for m in marks) and "Running job" not in line and "executed successfully" not in line:
                    hits.append((os.path.basename(f), line.strip()[:220]))
    except Exception:
        pass
print(f"③ 서버 로그 점검 ({len(files)}개 파일):")
for fn, line in hits[-8:]:
    print(f"   {fn}: {line}")
if not hits:
    print("   패치 흔적 없음 — 로그가 다른 폴더에 있거나, 서버가 패치 전 상태로 돌고 있을 수 있음")
