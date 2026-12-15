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
